from __future__ import annotations

import io
import ipaddress
import posixpath
import re
import socket
import subprocess
import threading
import time
from collections import OrderedDict
from datetime import datetime, timezone
from dataclasses import dataclass, replace
from email.utils import parsedate_to_datetime
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import SplitResult, parse_qsl, unquote, urlencode, urlsplit, urlunsplit
from urllib.request import HTTPHandler, HTTPRedirectHandler, HTTPSHandler, Request, build_opener

from .fc2_images import fc2_image_path_pattern, fc2_image_referer
from .preview_frame import preview_jpeg
from ..net.http_client import DEFAULT_HEADERS
from ..net.network_guard import PublicHostResolver, proxy_env_configured
from ..net.pinned_http import PinnedHTTPHandler, PinnedHTTPSHandler
from ..config.settings import load_settings, site_use_proxy
from ..config.source_catalog import (
    DEFAULT_IMAGE_CDN_HOSTS,
    MANJU_METADATA_IDS,
    METADATA_CATALOG,
    METADATA_PROFILES,
)
from ..indexers.manju_cover_crypto import (
    is_manju_cdn_host,
    looks_like_image,
    maybe_decrypt_manju_cover,
)
from ..indexers.metadata_catalog import image_url_allowed
from ..net.proxy_policy import urllib_proxy_handler


def _site_image_cdn_hosts(site: dict[str, Any], profile: str) -> list[str]:
    defaults = list(DEFAULT_IMAGE_CDN_HOSTS.get(profile, ()))
    raw = site.get("image_cdn_hosts")
    if isinstance(raw, list):
        configured = [
            str(item).strip().lower().rstrip(".")
            for item in raw
            if str(item).strip()
        ]
        # Union with built-in defaults so rotating pic.* CDNs keep working
        # even when saved settings still list only older hosts.
        return list(dict.fromkeys([*configured, *defaults]))
    return defaults


def _configured_image_cdn_hosts(settings: dict[str, Any]) -> list[str]:
    """Union of manju site cover CDN hosts (ranking covers have no single site)."""
    sites = settings.get("sites", []) if isinstance(settings, dict) else []
    if not isinstance(sites, list):
        return list(DEFAULT_IMAGE_CDN_HOSTS.get("huangguoai", ()))
    hosts: list[str] = []
    for site in sites:
        if not isinstance(site, dict):
            continue
        profile = str(site.get("parser_profile") or site.get("id") or "")
        if profile not in MANJU_METADATA_IDS:
            continue
        hosts.extend(_site_image_cdn_hosts(site, profile))
    return list(dict.fromkeys(hosts)) or list(
        DEFAULT_IMAGE_CDN_HOSTS.get("huangguoai", ())
    )

_SECRET_QUERY_KEYS = frozenset(
    {
        "apikey",
        "api_key",
        "jackett_apikey",
        "token",
        "password",
        "passkey",
        "auth",
        "authorization",
        "secret",
    }
)


MAX_COVER_BYTES = 5 * 1024 * 1024
DEFAULT_COVER_TIMEOUT_SECONDS = 10.0
MAX_COVER_ATTEMPTS = 2
COVER_RETRY_DELAY_SECONDS = 0.1
# Listing pages open many thumbs; keep concurrency modest so manju decrypt
# misses do not stampede the CDN or the worker CPU.
COVER_ORIGIN_CONCURRENCY = 2
COVER_ORIGIN_QUEUE_TIMEOUT_SECONDS = 10.0
_sleep = time.sleep

_MAX_ORIGIN_LIMITERS = 128
_ORIGIN_LIMITERS: OrderedDict[tuple[str, str, int], threading.BoundedSemaphore] = (
    OrderedDict()
)
_ORIGIN_LIMITERS_LOCK = threading.Lock()

# Decrypted manju covers by URL. Hit this before upstream fetch when possible.
_MAX_DECRYPT_CACHE_ENTRIES = 512
_MAX_DECRYPT_CACHE_BYTES = 96 * 1024 * 1024
_DECRYPT_CACHE: OrderedDict[str, tuple[bytes, str]] = OrderedDict()
_DECRYPT_CACHE_BYTES = 0
_DECRYPT_CACHE_LOCK = threading.Lock()

_RASTER_IMAGE_TYPES = frozenset(
    {
        "image/apng",
        "image/avif",
        "image/gif",
        "image/jpeg",
        "image/jpg",
        "image/png",
        "image/webp",
    }
)
_IMAGE_ACCEPT = (
    "image/avif,image/webp,image/apng,image/png,image/jpeg,image/gif;q=0.9,*/*;q=0.1"
)
_PERCENT_ESCAPE = re.compile(r"%[0-9a-fA-F]{2}")
_AV123_COVER_PATH = re.compile(r"/img2/(?:s\d+/)?(?P<work>[a-f0-9]{2}/[a-z0-9_-]+)/cover(?:-t)?\.(?:jpg|webp|png)")
_AV123_PREVIEW_PATH = re.compile(r"/preview/[a-f0-9]{2}/[a-z0-9_-]+/preview\.png")
_JAVBUS_DMM_PATH_PREFIXES = {
    "awsimgsrc.dmm.co.jp": ("/pics_dig/",),
    "pics.dmm.co.jp": ("/pics_dig/", "/digital/video/"),
}
_JAVBUS_CDN_PATH_PREFIXES = (
    "/pics/",
    "/cover/",
    "/covers/",
    "/sample/",
    "/samples/",
    "/thumb/",
    "/thumbs/",
)


class CoverProxyError(RuntimeError):
    category = "upstream"


class CoverRequestError(CoverProxyError):
    category = "request"


class CoverUpstreamError(CoverProxyError):
    category = "upstream"


class _CoverNotFound(CoverUpstreamError):
    pass


@dataclass(frozen=True)
class CoverImage:
    body: bytes
    content_type: str
    source_url: str


@dataclass
class CoverStream:
    response: Any
    content_type: str
    source_url: str
    content_length: int | None
    max_bytes: int
    release_slot: Callable[[], None] | None = None
    _closed: bool = False

    def iter_chunks(self, *, chunk_size: int = 64 * 1024):
        if chunk_size <= 0:
            raise ValueError("chunk_size must be positive")
        total = 0
        while True:
            remaining = self.max_bytes - total
            read_size = min(chunk_size, remaining + 1)
            if self.content_length is not None:
                declared_remaining = self.content_length - total
                read_size = min(read_size, declared_remaining + 1)
            try:
                chunk = self.response.read(read_size)
            except (TimeoutError, URLError, HTTPException, OSError) as exc:
                raise CoverUpstreamError("cover upstream stream failed") from exc
            if not chunk:
                if self.content_length is not None and total != self.content_length:
                    raise CoverUpstreamError(
                        "cover response did not match Content-Length"
                    )
                break
            total += len(chunk)
            if total > self.max_bytes:
                raise CoverUpstreamError(
                    f"cover response exceeded {self.max_bytes} bytes"
                )
            if self.content_length is not None and total > self.content_length:
                raise CoverUpstreamError("cover response did not match Content-Length")
            yield chunk

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.response.close()
        finally:
            if self.release_slot is not None:
                self.release_slot()
                self.release_slot = None

    def __enter__(self) -> "CoverStream":
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()


@dataclass(frozen=True)
class _CoverPolicy:
    origin: tuple[str, str, int]
    referer: str
    path_prefixes: tuple[str, ...] = ()
    path_pattern: re.Pattern[str] | None = None
    # pic.qnlycc.cn / pic.elcvgx.com / pic.adjykj.com serve AES-CBC ciphertext as octet-stream.
    decrypt_cdn: bool = False
    use_proxy: bool = True


class _RestrictedRedirectHandler(HTTPRedirectHandler):
    def __init__(self, policy: _CoverPolicy) -> None:
        super().__init__()
        self._policy = policy

    def redirect_request(
        self,
        req: Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> Request | None:
        try:
            _validate_cover_url(newurl, self._policy)
        except CoverRequestError as exc:
            raise CoverUpstreamError("cover upstream redirect was rejected") from exc
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_cover(
    source: str,
    url: str,
    *,
    settings: dict[str, Any] | None = None,
    timeout: float = DEFAULT_COVER_TIMEOUT_SECONDS,
    max_bytes: int = MAX_COVER_BYTES,
) -> CoverImage:
    with open_cover(
        source,
        url,
        settings=settings,
        timeout=timeout,
        max_bytes=max_bytes,
    ) as stream:
        body = b"".join(stream.iter_chunks())
        return CoverImage(
            body=body, content_type=stream.content_type, source_url=stream.source_url
        )


def open_cover(
    source: str,
    url: str,
    *,
    settings: dict[str, Any] | None = None,
    timeout: float = DEFAULT_COVER_TIMEOUT_SECONDS,
    max_bytes: int = MAX_COVER_BYTES,
) -> CoverStream:
    if timeout <= 0:
        raise ValueError("timeout must be positive")
    if max_bytes <= 0:
        raise ValueError("max_bytes must be positive")

    active_settings = settings if settings is not None else load_settings()
    private_site = _torznab_private_site(source, active_settings)
    if private_site is not None:
        return _open_torznab_private_cover(
            private_site,
            url,
            timeout=timeout,
            max_bytes=max_bytes,
        )
    policy = _policy_for_source(source, url, active_settings)
    _validate_cover_url(url, policy)
    if policy.decrypt_cdn:
        cached = _peek_decrypted_cover(url)
        if cached is not None:
            plain, content_type = cached
            return CoverStream(
                response=io.BytesIO(plain),
                content_type=content_type,
                source_url=url,
                content_length=len(plain),
                max_bytes=max_bytes,
            )
    origin_slot = _origin_limiter(policy.origin)
    if not origin_slot.acquire(timeout=COVER_ORIGIN_QUEUE_TIMEOUT_SECONDS):
        raise CoverUpstreamError("cover upstream is busy; retry later")
    try:
        try:
            stream = _open_cover_stream(url, policy, timeout=timeout, max_bytes=max_bytes)
        except _CoverNotFound:
            # Recommendations can advertise a static cover before the CDN has it.
            match = _AV123_COVER_PATH.fullmatch(urlsplit(url).path)
            if source != "av123" or not match:
                raise
            preview = f"https://icdn.123av.me/preview/{match['work']}/preview.png"
            stream = _open_cover_stream(
                preview, replace(policy, path_pattern=_AV123_PREVIEW_PATH),
                timeout=timeout, max_bytes=max_bytes,
            )
        if policy.decrypt_cdn:
            stream = _decrypt_manju_cover_stream(stream)
    except BaseException:
        origin_slot.release()
        raise
    # The stream owns the slot from here and releases it when closed.
    stream.release_slot = origin_slot.release
    return stream


def _peek_decrypted_cover(url: str) -> tuple[bytes, str] | None:
    with _DECRYPT_CACHE_LOCK:
        cached = _DECRYPT_CACHE.get(url)
        if cached is None:
            return None
        _DECRYPT_CACHE.move_to_end(url)
        return cached


def _decrypt_manju_cover_stream(stream: CoverStream) -> CoverStream:
    """Read CDN ciphertext (or plain image) and return a BytesIO image stream."""
    cache_key = stream.source_url
    cached = _peek_decrypted_cover(cache_key)
    if cached is not None:
        stream.close()
        plain, content_type = cached
        return CoverStream(
            response=io.BytesIO(plain),
            content_type=content_type,
            source_url=stream.source_url,
            content_length=len(plain),
            max_bytes=stream.max_bytes,
        )
    try:
        body = b"".join(stream.iter_chunks())
    finally:
        stream.close()
    # Host already gated by _CoverPolicy.decrypt_cdn / image_cdn_hosts.
    decrypted = maybe_decrypt_manju_cover(body)
    if decrypted is not None:
        plain, content_type = decrypted
        _remember_decrypted_cover(cache_key, plain, content_type)
        return CoverStream(
            response=io.BytesIO(plain),
            content_type=content_type,
            source_url=stream.source_url,
            content_length=len(plain),
            max_bytes=stream.max_bytes,
        )
    if looks_like_image(body) and stream.content_type in _RASTER_IMAGE_TYPES:
        return CoverStream(
            response=io.BytesIO(body),
            content_type=stream.content_type,
            source_url=stream.source_url,
            content_length=len(body),
            max_bytes=stream.max_bytes,
        )
    raise CoverUpstreamError("cover upstream did not return a supported raster image")


def _remember_decrypted_cover(url: str, body: bytes, content_type: str) -> None:
    global _DECRYPT_CACHE_BYTES
    size = len(body)
    if size <= 0 or size > _MAX_DECRYPT_CACHE_BYTES:
        return
    with _DECRYPT_CACHE_LOCK:
        existing = _DECRYPT_CACHE.pop(url, None)
        if existing is not None:
            _DECRYPT_CACHE_BYTES -= len(existing[0])
        while (
            _DECRYPT_CACHE
            and (
                len(_DECRYPT_CACHE) >= _MAX_DECRYPT_CACHE_ENTRIES
                or _DECRYPT_CACHE_BYTES + size > _MAX_DECRYPT_CACHE_BYTES
            )
        ):
            _old_url, old = _DECRYPT_CACHE.popitem(last=False)
            _DECRYPT_CACHE_BYTES -= len(old[0])
        _DECRYPT_CACHE[url] = (body, content_type)
        _DECRYPT_CACHE_BYTES += size


def _torznab_private_site(source: str, settings: dict[str, Any]) -> dict[str, Any] | None:
    sites = settings.get("sites", []) if isinstance(settings, dict) else []
    if not isinstance(sites, list):
        return None
    for site in sites:
        if not isinstance(site, dict):
            continue
        if site.get("id") != source:
            continue
        if not site.get("enabled") or site.get("parser_profile") != "torznab-private":
            return None
        return site
    return None


def _open_torznab_private_cover(
    site: dict[str, Any],
    url: str,
    *,
    timeout: float,
    max_bytes: int,
) -> CoverStream:
    """Fetch Jackett /img covers for private PT (LAN allowed; apikey server-side)."""
    torznab = site.get("torznab")
    if not isinstance(torznab, dict):
        raise CoverRequestError("cover source is unavailable")
    endpoint = str(torznab.get("endpoint") or "").strip()
    api_key = str(torznab.get("api_key") or "").strip()
    if not endpoint or not api_key:
        raise CoverRequestError("cover source is unavailable")
    try:
        endpoint_parts = _split_http_url(endpoint)
        target = _split_http_url(url)
    except CoverRequestError as exc:
        raise CoverRequestError("cover URL is outside the configured source") from exc
    endpoint_host = str(endpoint_parts.hostname or "").rstrip(".").lower()
    target_host = str(target.hostname or "").rstrip(".").lower()
    if (
        not endpoint_host
        or target_host != endpoint_host
        or target.scheme.lower() not in {"http", "https"}
        or not (target.path or "").startswith("/img/")
    ):
        raise CoverRequestError("cover URL is outside the configured source")
    try:
        pairs = [
            (key, value)
            for key, value in parse_qsl(
                target.query, keep_blank_values=True, max_num_fields=64
            )
            if key.lower() not in _SECRET_QUERY_KEYS
        ]
    except ValueError as exc:
        raise CoverRequestError("cover URL is outside the configured source") from exc
    pairs.append(("jackett_apikey", api_key))
    fetch_url = urlunsplit(
        (target.scheme, target.netloc, target.path, urlencode(pairs), "")
    )
    origin = _origin(target)
    origin_slot = _origin_limiter(origin)
    if not origin_slot.acquire(timeout=COVER_ORIGIN_QUEUE_TIMEOUT_SECONDS):
        raise CoverUpstreamError("cover upstream is busy; retry later")
    try:
        stream = _fetch_service_cover(
            fetch_url,
            host=target_host,
            port=target.port or (443 if target.scheme == "https" else 80),
            tls=target.scheme == "https",
            timeout=timeout,
            max_bytes=max_bytes,
            pinned=tuple(
                str(value)
                for value in (torznab.get("pinned_addresses") or ())
                if isinstance(value, str) and value.strip()
            ),
        )
    except BaseException:
        origin_slot.release()
        raise
    stream.release_slot = origin_slot.release
    return stream


def _fetch_service_cover(
    url: str,
    *,
    host: str,
    port: int,
    tls: bool,
    timeout: float,
    max_bytes: int,
    pinned: tuple[str, ...] = (),
) -> CoverStream:
    addresses = pinned or _service_cover_addresses(host, port)
    if not addresses:
        raise CoverUpstreamError("cover upstream request failed")
    parsed = urlsplit(url)
    request_path = parsed.path or "/"
    if parsed.query:
        request_path = f"{request_path}?{parsed.query}"
    deadline = time.monotonic() + timeout
    last_error: BaseException | None = None
    for address in addresses[:8]:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        connection: HTTPConnection | HTTPSConnection | None = None
        response = None
        try:
            sock = socket.create_connection((address, port), remaining)
            if tls:
                import ssl as _ssl

                context = _ssl.create_default_context()
                sock = context.wrap_socket(sock, server_hostname=host)
                connection = HTTPSConnection(host, port, timeout=remaining)
            else:
                connection = HTTPConnection(host, port, timeout=remaining)
            connection.sock = sock
            connection.request(
                "GET",
                request_path,
                headers={
                    **DEFAULT_HEADERS,
                    "Accept": _IMAGE_ACCEPT,
                    "Accept-Encoding": "identity",
                },
            )
            response = connection.getresponse()
            if response.status != 200:
                raise CoverUpstreamError(
                    f"cover upstream returned HTTP {response.status}"
                )
            content_type = _response_content_type(response.headers)
            if content_type not in _RASTER_IMAGE_TYPES:
                raise CoverUpstreamError(
                    "cover upstream did not return a supported raster image"
                )
            content_length = _content_length(response.headers)
            if content_length is not None and content_length > max_bytes:
                raise CoverUpstreamError(
                    f"cover response exceeded {max_bytes} bytes"
                )
            body = response.read(max_bytes + 1)
            if not body or len(body) > max_bytes:
                raise CoverUpstreamError(
                    f"cover response exceeded {max_bytes} bytes"
                )
            return CoverStream(
                response=io.BytesIO(body),
                content_type=content_type,
                source_url=urlunsplit(
                    (parsed.scheme, parsed.netloc, parsed.path, "", "")
                ),
                content_length=len(body),
                max_bytes=max_bytes,
            )
        except CoverProxyError as exc:
            last_error = exc
        except (TimeoutError, OSError, HTTPException, ValueError) as exc:
            last_error = CoverUpstreamError("cover upstream request failed")
            last_error.__cause__ = exc
        finally:
            if response is not None:
                try:
                    response.close()
                except Exception:
                    pass
            if connection is not None:
                try:
                    connection.close()
                except Exception:
                    pass
    if isinstance(last_error, CoverProxyError):
        raise last_error
    raise CoverUpstreamError("cover upstream request failed") from last_error


def _service_cover_addresses(hostname: str, port: int) -> tuple[str, ...]:
    try:
        address = ipaddress.ip_address(hostname)
        return (address.compressed,) if _service_cover_address_allowed(address) else ()
    except ValueError:
        pass
    try:
        resolved = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except OSError:
        return ()
    if not resolved or len(resolved) > 32:
        return ()
    try:
        addresses = {
            ipaddress.ip_address(str(item[4][0]).split("%", 1)[0]) for item in resolved
        }
    except ValueError:
        return ()
    if not addresses or not all(
        _service_cover_address_allowed(address) for address in addresses
    ):
        return ()
    return tuple(
        address.compressed
        for address in sorted(addresses, key=lambda item: (item.version, int(item)))
    )


def _service_cover_address_allowed(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> bool:
    return address.is_loopback or not (
        address.is_unspecified
        or address.is_multicast
        or address.is_link_local
        or address.is_reserved
    )


def _preview_image(stream: CoverStream) -> CoverStream:
    with stream:
        data = b"".join(stream.iter_chunks())
    # 123AV also serves MP4 clips under the .png suffix and image/png MIME type.
    content_type = "image/png"
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        try:
            data = preview_jpeg(data)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            raise CoverUpstreamError("cover preview frame is unavailable") from exc
        content_type = "image/jpeg"
    if not data or len(data) > stream.max_bytes:
        raise CoverUpstreamError("cover preview frame size is invalid")
    return CoverStream(io.BytesIO(data), content_type, stream.source_url, len(data), stream.max_bytes)


def _open_cover_stream(
    url: str,
    policy: _CoverPolicy,
    *,
    timeout: float,
    max_bytes: int,
) -> CoverStream:
    request_headers = dict(DEFAULT_HEADERS)
    request_headers.update(
        {
            "Accept": _IMAGE_ACCEPT,
            "Referer": policy.referer,
        }
    )
    request = Request(url, headers=request_headers)
    # With an HTTP proxy, let the proxy resolve DNS (no local pin). Otherwise
    # pinned handlers keep SSRF checks on direct egress.
    if policy.use_proxy and proxy_env_configured():
        opener = build_opener(
            urllib_proxy_handler(use_proxy=True),
            HTTPHandler(),
            HTTPSHandler(),
            _RestrictedRedirectHandler(policy),
        )
    else:
        allow_fake_ip = True if policy.use_proxy else None
        opener = build_opener(
            urllib_proxy_handler(use_proxy=policy.use_proxy),
            PinnedHTTPHandler(allow_fake_ip=allow_fake_ip),
            PinnedHTTPSHandler(allow_fake_ip=allow_fake_ip),
            _RestrictedRedirectHandler(policy),
        )
    deadline = time.monotonic() + timeout

    for attempt in range(MAX_COVER_ATTEMPTS):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise CoverUpstreamError("cover upstream request timed out")
        response = None
        try:
            response = opener.open(request, timeout=max(0.001, remaining))
            final_url = response.geturl() or url
            try:
                _validate_cover_url(final_url, policy)
            except CoverRequestError as exc:
                raise CoverUpstreamError(
                    "cover upstream redirect was rejected"
                ) from exc

            content_type = _response_content_type(response.headers)
            is_preview = policy.path_pattern is _AV123_PREVIEW_PATH
            # Manju CDN ciphertext is often mislabeled (octet-stream, empty, or fake jpeg).
            # Accept the body and let decrypt_cdn decide whether it is a real image.
            if (
                not policy.decrypt_cdn
                and content_type not in _RASTER_IMAGE_TYPES
                and not (is_preview and content_type == "video/mp4")
            ):
                raise CoverUpstreamError(
                    "cover upstream did not return a supported raster image"
                )

            content_length = _content_length(response.headers)
            if content_length is not None and content_length > max_bytes:
                raise CoverUpstreamError(f"cover response exceeded {max_bytes} bytes")
            stream = CoverStream(
                response=response,
                content_type=content_type,
                source_url=final_url,
                content_length=content_length,
                max_bytes=max_bytes,
            )
            return _preview_image(stream) if is_preview else stream
        except CoverProxyError:
            if response is not None:
                response.close()
            raise
        except HTTPError as exc:
            exc.close()
            if exc.code == 404:
                raise _CoverNotFound("cover upstream returned HTTP 404") from exc
            error = CoverUpstreamError(f"cover upstream returned HTTP {exc.code}")
            retryable = exc.code == 429 or 500 <= exc.code <= 599
            cause: BaseException = exc
            retry_delay = _retry_after_seconds(exc)
        except (TimeoutError, URLError, HTTPException, OSError) as exc:
            if response is not None:
                response.close()
            error = CoverUpstreamError(
                "cover upstream request timed out"
                if isinstance(exc, TimeoutError)
                else "cover upstream request failed"
            )
            retryable = True
            cause = exc
            retry_delay = None
        except ValueError as exc:
            if response is not None:
                response.close()
            raise CoverUpstreamError("cover upstream request failed") from exc

        remaining = deadline - time.monotonic()
        if not retryable or attempt + 1 >= MAX_COVER_ATTEMPTS or remaining <= 0:
            raise error from cause
        delay = retry_delay if retry_delay is not None else COVER_RETRY_DELAY_SECONDS
        _sleep(min(delay, remaining / 2))

    raise CoverUpstreamError("cover upstream request failed")


def _policy_for_source(
    source: str,
    url: str,
    settings: dict[str, Any],
) -> _CoverPolicy:
    if source == "98tang":
        from ..manju_collect.forum98 import IMAGE_HOST, ORIGIN

        target = _split_http_url(url)
        if _origin(target) != ("https", IMAGE_HOST, 443):
            raise CoverRequestError("cover URL is outside the configured source")
        return _CoverPolicy(
            origin=_origin(target), referer=ORIGIN + "/",
            path_pattern=re.compile(r"/[a-zA-Z0-9_./-]+[.](?:png|jpe?g|webp|gif)", re.I),
            use_proxy=True,
        )
    if source.startswith("ranking:"):
        from .rankings import ranking_cover_referer
        target = _split_http_url(url)
        referer = ranking_cover_referer(source.removeprefix("ranking:"), url)
        ranking_hosts = _configured_image_cdn_hosts(settings)
        # Ranking thumbs often hit manju pic.* under Clash fake-IP; accept when
        # the host is a known cover CDN even without HTTP_PROXY env.
        allow_fake = is_manju_cdn_host(target.hostname, ranking_hosts)
        host_ok = PublicHostResolver(
            max_hosts=1, allow_fake_ip=True if allow_fake else None
        ).is_public(str(target.hostname))
        if (not referer or target.scheme != "https" or (target.port or 443) != 443
                or not host_ok):
            raise CoverRequestError("ranking cover is unavailable")
        page = _split_http_url(referer)
        return _CoverPolicy(
            origin=_origin(target),
            referer=f"{page.scheme}://{page.netloc}/",
            path_pattern=re.compile(re.escape(target.path)),
            # Manju boards reuse encrypted pic CDN ciphertext; decrypt like watch cards.
            decrypt_cdn=is_manju_cdn_host(target.hostname, ranking_hosts),
        )
    sites = settings.get("sites", []) if isinstance(settings, dict) else []
    if not isinstance(sites, list):
        raise CoverUpstreamError("cover source configuration is invalid")

    selected: dict[str, Any] | None = None
    for site in sites:
        if not isinstance(site, dict):
            continue
        if site.get("id") != source:
            continue
        if not site.get("enabled") or (site.get("parser_profile") not in METADATA_PROFILES and source not in {"av123", "jable", "missav", "javday"}):
            break
        selected = site
        break
    if selected is None:
        raise CoverRequestError("cover source is unavailable")

    use_proxy = site_use_proxy(source, settings)
    proxy_ready = use_proxy and proxy_env_configured()
    # Site "走进程代理" often runs under Clash TUN without HTTP_PROXY in the
    # container env; still accept fake-IP DNS for the SSRF gate.
    # Cap at 2+: base_url and cover CDN are checked on the same resolver.
    host_resolver = PublicHostResolver(
        max_hosts=4, allow_fake_ip=True if use_proxy else None
    )

    base_url = str(selected.get("base_url") or "").strip().rstrip("/")
    try:
        parsed = _split_http_url(base_url)
    except CoverRequestError as exc:
        raise CoverUpstreamError("cover source configuration is invalid") from exc
    if parsed.query or parsed.fragment:
        raise CoverUpstreamError("cover source configuration is invalid")
    # Proxy egress: skip local public-DNS gate (proxy resolves the name).
    if not proxy_ready and not host_resolver.is_public(str(parsed.hostname or "")):
        raise CoverUpstreamError("cover source must resolve to a public address")

    profile = str(selected.get("parser_profile") or "")
    target = _split_http_url(url)

    def _require_public_host(hostname: object) -> None:
        if proxy_ready:
            return
        if not host_resolver.is_public(str(hostname or "")):
            raise CoverRequestError("cover URL host must resolve to a public address")

    if source == "missav":
        if _origin(target) not in {("https", "fourhoi.com", 443), ("https", "d.surrit.com", 443)}:
            raise CoverRequestError("cover URL is outside the configured source")
        return _CoverPolicy(origin=_origin(target), referer=base_url + "/",
                            path_pattern=re.compile(r"/[a-zA-Z0-9._-]+/cover(?:-[nt])?\.jpg"),
                            use_proxy=use_proxy)
    if source == "jable":
        if _origin(target) != ("https", "assets.fs1.app", 443):
            raise CoverRequestError("cover URL is outside the configured source")
        _require_public_host("assets.fs1.app")
        return _CoverPolicy(origin=_origin(target), referer=base_url + "/",
                            path_pattern=re.compile(r"/contents/videos_screenshots/\d+/\d+/(?:\d+x\d+/\d+|preview)\.jpg"),
                            use_proxy=use_proxy)
    if source == "av123":
        if target.scheme != "https" or target.hostname != "icdn.123av.me" or (target.port or 443) != 443:
            raise CoverRequestError("cover URL is outside the configured source")
        _require_public_host(target.hostname)
        return _CoverPolicy(origin=_origin(target), referer="https://123av.com/",
                            path_pattern=_AV123_PREVIEW_PATH if _AV123_PREVIEW_PATH.fullmatch(target.path) else _AV123_COVER_PATH,
                            use_proxy=use_proxy)
    if source == "javday":
        if target.scheme != "https" or target.hostname != "img.javday.app" or (target.port or 443) != 443:
            raise CoverRequestError("cover URL is outside the configured source")
        _require_public_host(target.hostname)
        return _CoverPolicy(
            origin=_origin(target),
            referer=base_url + "/",
            path_pattern=re.compile(r"/upload/vod/\d{8}-\d+/[A-Za-z0-9._-]+\.(?:jpg|jpeg|png|webp)"),
            use_proxy=use_proxy,
        )
    if profile == "javbus":
        return _javbus_cover_policy(parsed, target, referer=base_url + "/")
    if profile == "fc2":
        return _fc2_cover_policy(target, default_referer=base_url + "/")
    if profile in METADATA_CATALOG:
        cdn_hosts = _site_image_cdn_hosts(selected, profile)
        if not image_url_allowed(profile, url, base_url, image_cdn_hosts=cdn_hosts):
            raise CoverRequestError("cover URL is outside the configured source")
        _require_public_host(target.hostname)
        return _CoverPolicy(
            origin=_origin(target),
            referer=base_url + "/",
            path_pattern=re.compile(re.escape(target.path)),
            decrypt_cdn=is_manju_cdn_host(target.hostname, cdn_hosts),
            use_proxy=use_proxy,
        )

    target_host = str(target.hostname or "").rstrip(".").lower()
    if (
        target.scheme.lower() != "https"
        or (target.port or 443) != 443
        or not _is_javdb_cdn_host(target_host)
    ):
        raise CoverRequestError("cover URL is outside the configured source")
    if not PublicHostResolver(max_hosts=1).is_public(target_host):
        raise CoverRequestError("cover URL host must resolve to a public address")
    return _CoverPolicy(
        origin=_origin(target),
        referer=base_url + "/",
        path_prefixes=("/covers/", "/samples/"),
    )


def _validate_cover_url(url: str, policy: _CoverPolicy) -> None:
    parsed = _split_http_url(url)
    if _origin(parsed) != policy.origin:
        raise CoverRequestError("cover URL is outside the configured source")

    decoded_path = parsed.path
    for _ in range(6):
        next_path = unquote(decoded_path)
        if next_path == decoded_path:
            break
        decoded_path = next_path
    if (
        _PERCENT_ESCAPE.search(decoded_path)
        or "\\" in decoded_path
        or "\x00" in decoded_path
    ):
        raise CoverRequestError("cover URL path is invalid")
    if any(segment in {".", ".."} for segment in decoded_path.split("/")):
        raise CoverRequestError("cover URL path is invalid")
    normalized_path = posixpath.normpath(decoded_path)
    prefix_allowed = any(
        normalized_path.startswith(prefix) for prefix in policy.path_prefixes
    )
    pattern_allowed = bool(
        policy.path_pattern and policy.path_pattern.fullmatch(normalized_path)
    )
    if not prefix_allowed and not pattern_allowed:
        raise CoverRequestError("cover URL path is not allowed")


def _is_javdb_cdn_host(hostname: str) -> bool:
    return hostname == "jdbstatic.com" or hostname.endswith(".jdbstatic.com")


def _fc2_cover_policy(
    target: SplitResult,
    *,
    default_referer: str,
) -> _CoverPolicy:
    target_host = str(target.hostname or "").rstrip(".").lower()
    if (
        target.scheme.lower() != "https"
        or (target.port or 443) != 443
        or bool(target.query)
    ):
        raise CoverRequestError("cover URL is outside the configured source")
    pattern = fc2_image_path_pattern(target_host)
    referer = fc2_image_referer(target_host, avsox_referer=default_referer)
    if pattern is None or referer is None:
        raise CoverRequestError("cover URL is outside the configured source")
    if not PublicHostResolver(max_hosts=1).is_public(target_host):
        raise CoverRequestError("cover URL host must resolve to a public address")
    return _CoverPolicy(
        origin=_origin(target),
        referer=referer,
        path_pattern=pattern,
    )


def _javbus_cover_policy(
    base: SplitResult,
    target: SplitResult,
    *,
    referer: str,
) -> _CoverPolicy:
    base_origin = _origin(base)
    target_origin = _origin(target)
    if target_origin == base_origin:
        return _CoverPolicy(
            origin=base_origin,
            referer=referer,
            path_prefixes=("/pics/",),
        )

    base_host = str(base.hostname or "").rstrip(".").lower()
    target_host = str(target.hostname or "").rstrip(".").lower()
    site_domain = base_host.removeprefix("www.")
    is_site_cdn = bool(site_domain) and target_host == f"pics.{site_domain}"
    dmm_path_prefixes = _JAVBUS_DMM_PATH_PREFIXES.get(target_host)
    is_dmm_cdn = dmm_path_prefixes is not None
    if (
        target.scheme.lower() != "https"
        or (target.port or 443) != 443
        or not (is_site_cdn or is_dmm_cdn)
    ):
        raise CoverRequestError("cover URL is outside the configured source")
    if not PublicHostResolver(max_hosts=1).is_public(target_host):
        raise CoverRequestError("cover URL host must resolve to a public address")
    return _CoverPolicy(
        origin=target_origin,
        referer=referer,
        path_prefixes=(
            dmm_path_prefixes
            if dmm_path_prefixes is not None
            else _JAVBUS_CDN_PATH_PREFIXES
        ),
    )


def _split_http_url(url: str) -> SplitResult:
    if not isinstance(url, str) or not url or url != url.strip() or len(url) > 4096:
        raise CoverRequestError("cover URL is invalid")
    if "#" in url:
        raise CoverRequestError("cover URL fragments are not allowed")
    if any(ord(character) < 0x20 or ord(character) == 0x7F for character in url):
        raise CoverRequestError("cover URL is invalid")
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as exc:
        raise CoverRequestError("cover URL is invalid") from exc
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise CoverRequestError("cover URL must use HTTP or HTTPS")
    if parsed.username is not None or parsed.password is not None:
        raise CoverRequestError("cover URL credentials are not allowed")
    if port is not None and not 1 <= port <= 65535:
        raise CoverRequestError("cover URL is invalid")
    return parsed


def _origin(parsed: SplitResult) -> tuple[str, str, int]:
    scheme = parsed.scheme.lower()
    default_port = 443 if scheme == "https" else 80
    return scheme, str(parsed.hostname).lower(), parsed.port or default_port


def _origin_limiter(origin: tuple[str, str, int]) -> threading.BoundedSemaphore:
    with _ORIGIN_LIMITERS_LOCK:
        limiter = _ORIGIN_LIMITERS.get(origin)
        if limiter is None:
            limiter = threading.BoundedSemaphore(COVER_ORIGIN_CONCURRENCY)
            _ORIGIN_LIMITERS[origin] = limiter
            _prune_origin_limiters_locked(protected=origin)
        else:
            _ORIGIN_LIMITERS.move_to_end(origin)
        return limiter


def _prune_origin_limiters_locked(*, protected: tuple[str, str, int]) -> None:
    for key, candidate in tuple(_ORIGIN_LIMITERS.items()):
        if len(_ORIGIN_LIMITERS) <= _MAX_ORIGIN_LIMITERS:
            return
        if key == protected:
            continue
        acquired = 0
        for _index in range(COVER_ORIGIN_CONCURRENCY):
            if not candidate.acquire(blocking=False):
                break
            acquired += 1
        for _index in range(acquired):
            candidate.release()
        if acquired == COVER_ORIGIN_CONCURRENCY:
            _ORIGIN_LIMITERS.pop(key, None)


def _retry_after_seconds(error: HTTPError) -> float | None:
    """Return a bounded Retry-After delay for rate-limited image origins."""

    raw = str(error.headers.get("Retry-After") or "").strip()
    if not raw:
        return None
    try:
        seconds = float(raw)
    except ValueError:
        try:
            retry_at = parsedate_to_datetime(raw)
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=timezone.utc)
            seconds = (retry_at - datetime.now(timezone.utc)).total_seconds()
        except (TypeError, ValueError, OverflowError):
            return None
    if seconds <= 0:
        return 0.0
    return min(seconds, 5.0)


def _response_content_type(headers: Any) -> str:
    raw = str(headers.get("Content-Type") or "")
    return raw.split(";", 1)[0].strip().lower()


def _content_length(headers: Any) -> int | None:
    raw = headers.get("Content-Length")
    if raw is None:
        return None
    try:
        parsed = int(raw)
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None
