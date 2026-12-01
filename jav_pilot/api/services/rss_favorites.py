"""List configured private-PT RSS feeds for the favorites page."""

from __future__ import annotations

import hashlib
import html
import ipaddress
import re
import socket
import time
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from ...config.settings import load_settings
from ...config.source_catalog import is_torznab_profile
from ...core.catalog_code import normalize_catalog_code
from ...downloads.history import code_identities_in_name
from ...indexers.torznab_private import TorznabError, parse_torznab_feed
from .download_history import history_library_entries, history_torrent_tasks

_ATTR_NAMESPACE = "{http://torznab.com/schemas/2015/feed}attr"
_SECRET_KEYS = frozenset(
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
_MAX_FEED_BYTES = 2 * 1024 * 1024
_MAX_ITEMS_PER_FEED = 80
_MAX_SITES = 12
_FEED_TIMEOUT_SECONDS = 20.0
_CODE_RE = re.compile(r"(?<![A-Z0-9])([A-Z]{2,12}[-_. ]?\d{2,8})(?![A-Z0-9])", re.I)
_FC2_RE = re.compile(
    r"(?<![A-Z0-9])FC2[-_. ]*(?:PPV[-_. ]*)?(\d{2,9})(?![A-Z0-9])", re.I
)
_URL_IN_TEXT_RE = re.compile(r"(?:https?|wss?|ftp)://\S+", re.IGNORECASE)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


def list_rss_favorites() -> dict[str, object]:
    """Return RSS rows from enabled Torznab sites that have rss_url configured."""
    settings = load_settings()
    sites = [
        site
        for site in settings.get("sites", [])
        if isinstance(site, dict)
        and site.get("enabled")
        and is_torznab_profile(site.get("parser_profile"))
        and isinstance(site.get("torznab"), dict)
        and str(site["torznab"].get("rss_url") or "").strip()
    ][:_MAX_SITES]

    torrent_index = _torrent_index()
    library_reader = history_library_entries()
    library_cache: dict[str, bool] = {}

    items: list[dict[str, object]] = []
    errors: list[dict[str, str]] = []
    for site in sites:
        site_id = str(site.get("id") or "").strip()
        site_name = str(site.get("name") or site_id).strip() or site_id
        torznab = site["torznab"]
        rss_url = str(torznab.get("rss_url") or "").strip()
        api_key = str(torznab.get("api_key") or "")
        try:
            body = _fetch_rss_bytes(
                rss_url,
                api_key=api_key,
                deadline=time.monotonic() + _FEED_TIMEOUT_SECONDS,
            )
            feed_items = parse_torznab_feed(body, max_bytes=_MAX_FEED_BYTES)
        except (TorznabError, OSError, ValueError, TimeoutError) as exc:
            errors.append(
                {
                    "source": site_id,
                    "source_name": site_name,
                    "error": _safe_error(exc),
                }
            )
            continue
        for entry in feed_items[:_MAX_ITEMS_PER_FEED]:
            row = _item_row(
                entry,
                source=site_id,
                source_name=site_name,
                api_key=api_key,
                torrent_index=torrent_index,
                library_reader=library_reader,
                library_cache=library_cache,
            )
            if row is not None:
                items.append(row)

    items.sort(
        key=lambda row: (
            -int(row.get("published_at") or 0),
            str(row.get("title") or ""),
        )
    )
    return {
        "items": items,
        "errors": errors,
        "site_count": len(sites),
        "count": len(items),
    }


def _torrent_index() -> dict[str, Any]:
    reader = history_torrent_tasks()
    by_hash: dict[str, dict[str, object]] = {}
    by_identity: dict[tuple[str, int], dict[str, object]] = {}
    if reader is None:
        return {"by_hash": by_hash, "by_identity": by_identity}
    try:
        tasks = reader()
    except Exception:
        return {"by_hash": by_hash, "by_identity": by_identity}
    for task in tasks:
        if not isinstance(task, dict):
            continue
        info_hash = str(task.get("hash") or "").strip().lower()
        snapshot = {
            "hash": info_hash,
            "name": str(task.get("name") or ""),
            "stage": str(task.get("stage") or ""),
            "state": str(task.get("state") or ""),
            "progress": _bounded_progress(task.get("progress")),
            "dlspeed": _nonnegative_int(task.get("dlspeed")),
            "eta": _eta_value(task.get("eta")),
            "complete": bool(task.get("complete"))
            or str(task.get("stage") or "") == "completed"
            or _bounded_progress(task.get("progress")) >= 1.0,
        }
        if info_hash:
            by_hash[info_hash] = snapshot
        for identity in code_identities_in_name(task.get("name")):
            previous = by_identity.get(identity)
            if previous is None or _stage_rank(snapshot["stage"]) >= _stage_rank(
                str(previous.get("stage") or "")
            ):
                by_identity[identity] = snapshot
    return {"by_hash": by_hash, "by_identity": by_identity}


def _item_row(
    entry: Any,
    *,
    source: str,
    source_name: str,
    api_key: str,
    torrent_index: dict[str, Any],
    library_reader,
    library_cache: dict[str, bool],
) -> dict[str, object] | None:
    title = _clean_text(entry.findtext("title"), 1000)
    if not title or _contains_secret(title, api_key):
        return None
    attributes = {
        str(node.get("name") or "").lower(): str(node.get("value") or "")
        for node in entry.findall(_ATTR_NAMESPACE)
    }
    info_hash = _normalize_infohash(attributes.get("infohash", ""))
    if not info_hash:
        for candidate in (
            attributes.get("magneturl", ""),
            entry.findtext("link", ""),
            *(node.get("url", "") for node in entry.findall("enclosure")),
        ):
            info_hash = _infohash_from_magnet(html.unescape(str(candidate or "")))
            if info_hash:
                break
    code = _title_code(title)
    size = _positive_int(
        attributes.get("size") or entry.findtext("size"), maximum=10**16
    )
    published = _clean_text(entry.findtext("pubDate"), 100)
    published_at = _pubdate_epoch(published)
    seeders = _positive_int(attributes.get("seeders"), maximum=10**9)
    download = None
    if info_hash:
        download = torrent_index["by_hash"].get(info_hash)
    if download is None and code:
        identity = next(iter(code_identities_in_name(code)), None)
        if identity is not None:
            download = torrent_index["by_identity"].get(identity)
    in_library = False
    if code:
        cached = library_cache.get(code)
        if cached is None:
            cached = _library_has_code(library_reader, code)
            library_cache[code] = cached
        in_library = cached
    guid = _clean_text(entry.findtext("guid"), 500) or title
    item_id = hashlib.sha1(
        f"{source}\0{guid}\0{info_hash or ''}".encode("utf-8"),
        usedforsecurity=False,
    ).hexdigest()[:24]
    return {
        "id": item_id,
        "source": source,
        "source_name": source_name,
        "title": title,
        "code": code or "",
        "info_hash": info_hash or "",
        "size": size,
        "seeders": seeders,
        "published_at": published_at,
        "published": published or "",
        "in_library": in_library,
        "download": download,
    }


def _library_has_code(reader, code: str) -> bool:
    if reader is None or not code:
        return False
    try:
        for row in reader(code):
            if str(row.get("presence") or "present") != "missing":
                return True
    except Exception:
        return False
    return False


def _fetch_rss_bytes(url: str, *, api_key: str, deadline: float) -> bytes:
    current = _with_api_key(url, api_key)
    headers = {
        "Accept": "application/rss+xml,application/xml,text/xml,*/*",
        "Accept-Encoding": "identity",
        "User-Agent": "JAV-Pilot/RSSFavorites",
    }
    redirects = 0
    while redirects < 3:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("RSS request timed out")
        parsed = urlsplit(current)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("RSS URL is invalid")
        if parsed.username or parsed.password:
            raise ValueError("RSS URL must not embed credentials")
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if not _rss_host_allowed(parsed.hostname, port):
            raise ValueError("RSS host is not allowed")
        direct = _host_is_direct(parsed.hostname, port)
        # LAN Jackett stays direct; public tracker RSS follows container HTTP(S)_PROXY.
        proxy = ProxyHandler({}) if direct else ProxyHandler()
        request_opener = build_opener(proxy, _NoRedirect())
        request = Request(current, headers=headers)
        response = None
        try:
            try:
                response = request_opener.open(request, timeout=remaining)
            except HTTPError as exc:
                if exc.code in {301, 302, 303, 307, 308}:
                    location = exc.headers.get("Location") or ""
                    try:
                        exc.close()
                    except Exception:
                        pass
                    if not location:
                        raise ValueError("RSS redirect was rejected") from None
                    current = urljoin(current, location)
                    redirects += 1
                    continue
                try:
                    exc.close()
                except Exception:
                    pass
                raise ValueError(f"RSS HTTP {exc.code}") from None
            except URLError as exc:
                reason = exc.reason if isinstance(exc.reason, BaseException) else exc
                raise OSError(f"RSS request failed ({type(reason).__name__})") from None
            encoding = str(response.headers.get("Content-Encoding") or "identity").lower()
            if encoding not in {"", "identity"}:
                raise ValueError("RSS response encoding is unsupported")
            declared = response.headers.get("Content-Length")
            if declared is not None:
                size = _positive_int(declared, maximum=10**20)
                if size is not None and size > _MAX_FEED_BYTES:
                    raise ValueError("RSS response exceeds the byte limit")
            chunks: list[bytes] = []
            total = 0
            while total <= _MAX_FEED_BYTES:
                if deadline - time.monotonic() <= 0:
                    raise TimeoutError("RSS request timed out")
                chunk = response.read(min(64 * 1024, _MAX_FEED_BYTES + 1 - total))
                if not chunk:
                    return b"".join(chunks)
                chunks.append(chunk)
                total += len(chunk)
            raise ValueError("RSS response exceeds the byte limit")
        finally:
            if response is not None:
                try:
                    response.close()
                except Exception:
                    pass
    raise ValueError("RSS redirect limit exceeded")


def _with_api_key(url: str, api_key: str) -> str:
    parsed = urlsplit(url)
    pairs = parse_qsl(parsed.query, keep_blank_values=True)
    keys = {key.casefold() for key, _ in pairs}
    if api_key and "apikey" not in keys and "jackett_apikey" not in keys:
        pairs.append(("apikey", api_key))
    return urlunsplit(
        (parsed.scheme, parsed.netloc, parsed.path or "/", urlencode(pairs), "")
    )


def _rss_host_allowed(hostname: str, port: int) -> bool:
    if not 1 <= port <= 65535:
        return False
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        try:
            infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        except OSError:
            return False
        addresses = []
        for info in infos:
            try:
                addresses.append(ipaddress.ip_address(info[4][0]))
            except (ValueError, IndexError, TypeError):
                continue
        if not addresses:
            return False
        # Admin-configured feed: allow unicast LAN or public, reject weird scopes.
        return all(
            not (
                address.is_multicast
                or address.is_unspecified
                or address.is_link_local
                or address.is_loopback
            )
            for address in addresses
        )
    return not (
        address.is_multicast
        or address.is_unspecified
        or address.is_link_local
        or address.is_loopback
    )


def _host_is_direct(hostname: str, port: int) -> bool:
    try:
        address = ipaddress.ip_address(hostname)
        return not address.is_global
    except ValueError:
        try:
            infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        except OSError:
            return False
        addresses = []
        for info in infos:
            try:
                addresses.append(ipaddress.ip_address(info[4][0]))
            except (ValueError, IndexError, TypeError):
                continue
        return bool(addresses) and all(not address.is_global for address in addresses)


def _title_code(title: str) -> str | None:
    clean = title.upper()
    fc2 = set(_FC2_RE.findall(clean))
    if fc2:
        return "FC2-PPV-" + next(iter(fc2)) if len(fc2) == 1 else None
    codes = {
        normalized[0]
        for match in _CODE_RE.finditer(clean)
        if (normalized := normalize_catalog_code(match.group(1).replace(" ", "-")))
        is not None
    }
    return next(iter(codes)) if len(codes) == 1 else None


def _normalize_infohash(value: str) -> str:
    text = str(value or "").strip().lower()
    if re.fullmatch(r"[a-f0-9]{40}", text):
        return text
    if re.fullmatch(r"[a-z2-7]{32}", text):
        return text
    return ""


def _infohash_from_magnet(value: str) -> str:
    text = str(value or "").strip()
    if not text.lower().startswith("magnet:?"):
        return ""
    match = re.search(r"xt=urn:btih:([a-z0-9]+)", text, flags=re.I)
    if not match:
        return ""
    return _normalize_infohash(match.group(1))


def _pubdate_epoch(value: str) -> int:
    if not value:
        return 0
    try:
        return int(parsedate_to_datetime(value).timestamp())
    except (TypeError, ValueError, OverflowError, OSError):
        return 0


def _positive_int(value: object, *, maximum: int) -> int | None:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    if number < 0 or number > maximum:
        return None
    return number


def _bounded_progress(value: object) -> float:
    try:
        progress = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0
    if progress != progress:  # NaN
        return 0.0
    return max(0.0, min(progress, 1.0))


def _nonnegative_int(value: object) -> int:
    try:
        number = int(float(value))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0
    return max(0, number)


def _eta_value(value: object) -> int:
    try:
        number = int(float(value))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return -1
    return number if number >= 0 else -1


def _stage_rank(stage: str) -> int:
    return {
        "completed": 5,
        "checking": 4,
        "downloading": 3,
        "paused": 2,
        "queued": 1,
        "error": 0,
    }.get(stage, 0)


def _clean_text(value: object, limit: int) -> str:
    text = " ".join(str(value or "").replace("\r", " ").replace("\n", " ").split())
    if len(text) > limit:
        return text[: limit - 3] + "..."
    return text


def _contains_secret(text: str, secret: str) -> bool:
    if secret and secret in text:
        return True
    lowered = text.casefold()
    return any(key in lowered for key in _SECRET_KEYS)


def _safe_error(exc: BaseException) -> str:
    text = str(exc).strip() or type(exc).__name__
    text = " ".join(text.replace("\r", " ").replace("\n", " ").split())
    text = _URL_IN_TEXT_RE.sub("[redacted-url]", text)
    for key in _SECRET_KEYS:
        text = re.sub(rf"{key}=[^&\s]+", f"{key}=[redacted]", text, flags=re.I)
    if len(text) > 160:
        text = text[:157] + "..."
    return text
