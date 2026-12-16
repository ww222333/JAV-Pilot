"""Bounded download of a publicly routed resource in an existing app session."""
from __future__ import annotations

import ipaddress
import re
import time
from contextlib import ExitStack
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urldefrag, urljoin, urlsplit

from .http_client import FetchError, _url_origin
from .network_guard import resolve_public_addresses

_REDIRECT_CODES = {301, 302, 303, 307, 308}
_COOKIE_NAME = re.compile(r"[!#$%&'*+\-.^_\x60|~0-9A-Za-z]+")


class AttachmentTransportError(FetchError):
    """Do not include request URLs, proxy URLs or session credentials."""

    def __init__(
        self, kind: str, *, hostname: str | None = None, changed: str | None = None,
        scheme: str | None = None,
    ) -> None:
        self.kind = kind
        self.hostname = hostname
        self.changed = changed
        self.scheme = scheme
        super().__init__(kind)


def _redirect_hostname(url: str) -> str | None:
    """Only return a normalized DNS hostname, never URL text or credentials."""
    try:
        parts = urlsplit(url)
        if parts.scheme not in {"https", "http"} or not parts.hostname:
            return None
        if parts.username is not None or parts.password is not None:
            return None
        host = parts.hostname.rstrip(".").encode("idna").decode("ascii").lower()
    except (ValueError, UnicodeError):
        return None
    if len(host) > 253 or "." not in host:
        return None
    if not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in host.split(".")):
        return None
    return host


def _attachment_origin(url: str) -> tuple[str, str, int]:
    origin = _url_origin(url)
    if urlsplit(url).port == 0 or any(char.isspace() for char in origin[1]):
        raise FetchError("invalid attachment origin")
    return origin


def _redirect_origin_error(
    url: str, target: tuple[str, str, int], expected: tuple[str, str, int],
) -> AttachmentTransportError:
    changed = "hostname" if target[1] != expected[1] else "scheme" if target[0] != expected[0] else "port"
    return AttachmentTransportError(
        "cross_origin", hostname=_redirect_hostname(url), changed=changed, scheme=target[0],
    )


@dataclass(frozen=True)
class AttachmentResponse:
    body: bytes
    status: int
    url: str
    challenge_header: bool = False


def _cookie_jar(requests, browser_cookies: list[dict], hostname: str):
    jar = requests.Cookies()
    for cookie in browser_cookies:
        if cookie.get("partitionKey"):
            continue
        name, value = cookie.get("name"), cookie.get("value")
        if not isinstance(name, str) or not _COOKIE_NAME.fullmatch(name) or not isinstance(value, str):
            continue
        if any(ord(char) < 32 or ord(char) >= 127 or char == ";" for char in value):
            continue
        # Browser has already selected the cookies for the two same-origin URLs.
        # Scope this short-lived copy even more tightly to the one allowed host.
        path = str(cookie.get("path") or "/")
        if path.startswith("/") and not any(ord(char) < 32 for char in path):
            jar.set(name, value, domain=hostname, path=path, secure=bool(cookie.get("secure")))
    return jar


def _request_failure(exc: Exception, deadline: float) -> AttachmentTransportError:
    try:
        code = int(getattr(exc, "code", 0))
    except (TypeError, ValueError):
        code = 0
    if code == 28 or isinstance(exc, TimeoutError) or time.monotonic() >= deadline:
        return AttachmentTransportError("timeout")
    if code in {5, 97}:
        return AttachmentTransportError("proxy")
    if code == 6:
        return AttachmentTransportError("dns")
    if code in {35, 51, 58, 60, 77, 83, 90, 91}:
        return AttachmentTransportError("tls")
    return AttachmentTransportError("network")


def _public_cdn_origin(url: str | None) -> tuple[str, str, int] | None:
    if not url:
        return None
    cdn = _attachment_origin(url)
    if cdn[0] != "https" or cdn[2] != 443 or not _redirect_hostname(url):
        raise AttachmentTransportError("cross_origin")
    try:
        ipaddress.ip_address(cdn[1])
    except ValueError:
        return cdn
    raise AttachmentTransportError("cross_origin")


def fetch_attachment(
    url: str,
    *,
    origin: str,
    referer: str,
    deadline: float,
    max_bytes: int,
    browser_cookies: list[dict],
    user_agent: str,
    proxy: str | None,
    check_gate: Callable[[str], None],
    public_download_origin: str | None = None,
) -> AttachmentResponse:
    """Use one normal GET per allowed hop, no automatic retries or added auth."""
    from curl_cffi import CurlOpt, ffi, lib, requests

    expected = _attachment_origin(origin)
    if _attachment_origin(url) != expected or _attachment_origin(referer) != expected:
        raise AttachmentTransportError("cross_origin")
    cdn = _public_cdn_origin(public_download_origin)
    check_gate(url)
    addresses = resolve_public_addresses(expected[1], expected[2])
    if not addresses:
        raise AttachmentTransportError("dns")
    address = addresses[0]
    pinned = f"[{address}]" if ":" in address else address
    public_headers = {"Accept": "application/x-bittorrent, application/octet-stream, */*"}
    site_headers = {**public_headers, "Referer": referer}
    if re.fullmatch(r"[\x20-\x7e]{1,512}", user_agent):
        site_headers["User-Agent"] = user_agent

    visited = set()
    redirected_from = None
    with ExitStack() as sessions:
        site_session = sessions.enter_context(requests.Session(
            cookies=_cookie_jar(requests, browser_cookies, expected[1]),
            curl_options={CurlOpt.RESOLVE: [f"{expected[1]}:{expected[2]}:{pinned}"]},
            trust_env=False,
        ))
        for _ in range(4):
            url = urldefrag(url)[0]
            try:
                target_origin = _attachment_origin(url)
            except FetchError:
                raise AttachmentTransportError("malformed_redirect") from None
            # A single final CDN hop is permitted only after a real Location
            # from the original site. The CDN can't send us back or on elsewhere.
            is_cdn = cdn is not None and target_origin == cdn and redirected_from == expected
            if not is_cdn and (target_origin != expected or (cdn is not None and redirected_from == cdn)):
                raise _redirect_origin_error(url, target_origin, cdn if redirected_from == cdn and cdn else expected)
            if url in visited:
                raise AttachmentTransportError("redirect")
            visited.add(url)
            check_gate(url)  # Don't navigate to login or credit/payment confirmations.
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AttachmentTransportError("timeout")
            if is_cdn:
                public = resolve_public_addresses(target_origin[1], target_origin[2], allow_fake_ip=False)
                if not public:
                    raise AttachmentTransportError("dns")
                destination = f"[{public[0]}]" if ":" in public[0] else public[0]
                host_port = f"{target_origin[1]}:{target_origin[2]}"
                # Pin the connection destination (including a configured CONNECT proxy)
                # while TLS still verifies the named CDN host. No cookie jar, auth,
                # Referer or other original request headers cross the origin boundary.
                # curl_cffi 0.15 accepts lists for RESOLVE, but passes CONNECT_TO
                # through to libcurl as a raw curl_slist pointer. The ExitStack
                # closes the streaming session before freeing its options.
                connect_to = lib.curl_slist_append(
                    ffi.NULL, f"{host_port}:{destination}:{target_origin[2]}".encode("ascii"),
                )
                if connect_to == ffi.NULL:
                    raise AttachmentTransportError("network")
                sessions.callback(lib.curl_slist_free_all, connect_to)
                session = sessions.enter_context(requests.Session(
                    curl_options={
                        CurlOpt.RESOLVE: [f"{host_port}:{destination}"],
                        CurlOpt.CONNECT_TO: connect_to,
                    },
                    trust_env=False,
                ))
                headers = public_headers
            else:
                session, headers = site_session, site_headers
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AttachmentTransportError("timeout")
            try:
                response = session.request(
                    "GET", url, headers=headers, proxy=proxy,
                    timeout=remaining, allow_redirects=False, stream=True,
                )
            except Exception as exc:
                raise _request_failure(exc, deadline) from None
            try:
                status = response.status_code
                if status in _REDIRECT_CODES:
                    location = (response.headers.get("location") or "").strip()
                    if not location or re.search(r"[\r\n\x00\\]", location):
                        raise AttachmentTransportError("malformed_redirect")
                    # The next iteration validates the target before making any request.
                    try:
                        url = urljoin(url, location)
                    except ValueError:
                        raise AttachmentTransportError("malformed_redirect") from None
                    redirected_from = target_origin
                    continue
                limit = max_bytes if status == 200 else 64 * 1024
                length = response.headers.get("content-length", "")
                if status == 200 and re.fullmatch("[0-9]{1,20}", length) and int(length) > limit:
                    raise AttachmentTransportError("size")
                body = bytearray()
                try:
                    for data in response.iter_content(chunk_size=16 * 1024):
                        if time.monotonic() >= deadline:
                            raise AttachmentTransportError("timeout")
                        if len(body) + len(data) > limit:
                            if status == 200:
                                raise AttachmentTransportError("size")
                            body.extend(data[:limit - len(body)])
                            break
                        body.extend(data)
                except AttachmentTransportError:
                    raise
                except Exception as exc:
                    raise _request_failure(exc, deadline) from None
                return AttachmentResponse(
                    bytes(body), status, url,
                    challenge_header=response.headers.get("cf-mitigated", "").strip().lower() == "challenge",
                )
            finally:
                response.close()
    raise AttachmentTransportError("redirect")
