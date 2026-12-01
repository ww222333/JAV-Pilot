"""Private Torznab indexer (9th parser). Official public Torznab stays in torznab.py."""

from __future__ import annotations

import hashlib
import html
import http.client
import ipaddress
import re
import socket
import ssl
import threading
import time
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, quote, unquote, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from jav_pilot.core.catalog_code import canonical_catalog_code, normalize_catalog_code
from jav_pilot.core.guards import looks_like_catalog_query, normalize_query
from jav_pilot.net.http_client import FetchError
from jav_pilot.torrent.magnet import MagnetError, parse_magnet
from jav_pilot.core.models import MagnetInfo, SearchBounds, SearchResult, SourceDetails
from jav_pilot.net.network_guard import resolve_public_addresses

from .base import Indexer


_ATTR_NAMESPACE = "{http://torznab.com/schemas/2015/feed}attr"
_MAX_TORRENT_BYTES = 4 * 1024 * 1024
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
_FC2_RE = re.compile(
    r"(?<![A-Z0-9])FC2[-_. ]*(?:PPV[-_. ]*)?(\d{2,9})(?![A-Z0-9])", re.I
)
_CODE_RE = re.compile(r"(?<![A-Z0-9])([A-Z]{2,12}[-_. ]?\d{2,8})(?![A-Z0-9])", re.I)
_PLACEHOLDER_ACTIVITY_SOURCES = frozenset(
    {"onejav", "freejavtorrent", "freejav", "fjt"}
)
_URL_IN_TEXT_RE = re.compile(r"(?:https?|wss?|ftp)://\S+", re.IGNORECASE)
_TRANSIENT_TRANSPORT = (
    TimeoutError,
    ConnectionError,
    ConnectionResetError,
    BrokenPipeError,
    socket.timeout,
    http.client.IncompleteRead,
    http.client.RemoteDisconnected,
)


class TorznabError(FetchError):
    """A deliberately credential-free upstream or validation error."""


@dataclass(frozen=True, slots=True)
class TorznabConfig:
    endpoint: str
    api_key: str = field(repr=False)
    source_id: str = "sukebei"
    display_name: str = ""
    pinned_addresses: tuple[str, ...] = ()
    categories: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        parsed = _checked_url(self.endpoint)
        if parsed.query or parsed.fragment or not parsed.path or "%" in parsed.netloc:
            raise TorznabError(
                "Torznab endpoint must be an API URL without query or credentials"
            )
        if re.search(r"/indexers/all(?:/|$)", parsed.path, flags=re.I):
            raise TorznabError("Torznab requires one upstream per configured source")
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", self.source_id):
            raise TorznabError("Torznab source identifier is invalid")
        if (
            not isinstance(self.api_key, str)
            or not 1 <= len(self.api_key) <= 512
            or _controls(self.api_key)
        ):
            raise TorznabError("Torznab API key is invalid")
        if len(self.display_name) > 100 or _controls(self.display_name):
            raise TorznabError("Torznab display name is invalid")
        if (
            not isinstance(self.pinned_addresses, tuple)
            or len(self.pinned_addresses) > 8
        ):
            raise TorznabError("Torznab address pins are invalid")
        for value in self.pinned_addresses:
            try:
                address = ipaddress.ip_address(value)
            except ValueError:
                raise TorznabError("Torznab address pins must be IP literals") from None
            if not _service_address_allowed(address):
                raise TorznabError(
                    "Torznab address pin is not an allowed unicast address"
                )
        if (
            not isinstance(self.categories, tuple)
            or len(self.categories) > 32
            or any(
                isinstance(value, bool)
                or not isinstance(value, int)
                or not 1 <= value <= 1_000_000
                for value in self.categories
            )
        ):
            raise TorznabError("Torznab categories are invalid")
        try:
            literal = ipaddress.ip_address(parsed.hostname or "")
        except ValueError:
            literal = None
        # LAN Jackett is often typed as http://192.168.x.x/... while "固定 IP"
        # points at another machine (proxy/NAS). Endpoint IP is authoritative;
        # mismatched pins used to hard-fail and wipe every PT search.
        if (
            literal is not None
            and self.pinned_addresses
            and literal.compressed
            not in {
                ipaddress.ip_address(value).compressed
                for value in self.pinned_addresses
            }
        ):
            object.__setattr__(self, "pinned_addresses", (literal.compressed,))


@dataclass(frozen=True, slots=True)
class _Response:
    body: bytes = b""
    magnet: str | None = None


class PrivateTorznabIndexer(Indexer):
    """One configured upstream, preserving the source used by work aggregation.

    Use an indexer-specific Jackett/Prowlarr endpoint, not their all-indexers
    endpoint. API credentials never enter returned results or public errors.
    """

    name = "torznab-private"

    def __init__(self, config: TorznabConfig) -> None:
        self.config = config
        self.source_id = config.source_id
        self.base_url = config.endpoint

    def skip_reason(self, query: str, bounds: SearchBounds) -> str | None:
        if bounds.search_kind not in {"keyword", "code"}:
            return "仅支持番号和关键词搜索"
        return None

    def search(
        self,
        query: str,
        bounds: SearchBounds,
        *,
        only_listing_id: str | None = None,
    ) -> tuple[SearchResult, ...]:
        query = normalize_query(query)
        bounds = bounds.normalized()
        if bounds.search_kind not in {"keyword", "code"}:
            return ()
        preferred_listing = str(only_listing_id or "").strip() or None
        if preferred_listing and not re.fullmatch(
            r"[A-Za-z0-9._-]{1,64}", preferred_listing
        ):
            raise TorznabError("listing_id is invalid")
        deadline = time.monotonic() + bounds.timeout_seconds
        code_query = (
            normalize_catalog_code(query.replace(" ", "-"))
            if looks_like_catalog_query(query)
            else None
        )
        parameters = {
            "t": "search",
            "q": code_query[0] if code_query else query,
            "limit": str(bounds.limit),
            "offset": str((bounds.page - 1) * bounds.limit),
        }
        if self.config.categories:
            parameters["cat"] = ",".join(str(value) for value in self.config.categories)
        response = self._request(
            self.config.endpoint + "?" + urlencode(parameters),
            deadline,
            bounds.max_response_bytes,
        )
        if response.magnet:
            raise TorznabError("Torznab search returned an invalid response")
        items = parse_torznab_feed(response.body, max_bytes=bounds.max_response_bytes)
        output: list[SearchResult] = []
        seen: set[str] = set()
        # Private feeds usually lack magneturl/infohash; each listing needs a
        # .torrent fetch. The search stream lists with fetch_magnets=False and
        # detail_limit=0, then enriches later — that leaves the first search
        # without downloadable magnets. Always fetch a page-sized budget here
        # so the first result cards already carry seeds.
        if preferred_listing is not None:
            # Single-listing retry: spend the whole budget on that one .torrent.
            download_budget = 1
        elif bounds.fetch_magnets:
            download_budget = min(bounds.detail_limit, max(bounds.limit, 5), 20)
        else:
            download_budget = min(max(bounds.limit, 5), 10)
        for item in items[:200]:
            title = _text(item.findtext("title"), 1000)
            if (
                not title
                or _contains_secret(title, self.config.api_key)
                or not _matches_identity(query, title, bounds)
            ):
                continue
            listing_id_early = _listing_identity(item)
            if preferred_listing is not None and listing_id_early != preferred_listing:
                continue
            attributes = {
                entry.get("name", "").lower(): entry.get("value", "")
                for entry in item.findall(_ATTR_NAMESPACE)
            }
            code = _title_code(title)
            description = _text(item.findtext("description"), 2000)
            if description and _contains_secret(description, self.config.api_key):
                description = ""
            display_title = description or title
            metadata: dict[str, Any] = {
                "indexer": self.source_id,
                "indexer_name": self.config.display_name or self.source_id,
                "details_resolved": False,
                "release_name": title,
            }
            published = _text(item.findtext("pubDate"), 100)
            release_date = None
            if published and not _contains_secret(published, self.config.api_key):
                metadata["indexed_at"] = published
                release_date = _iso_date_from_pubdate(published)
            cover = _safe_cover_url(
                attributes.get("coverurl") or attributes.get("cover") or "",
                self.config,
            )
            if cover:
                # Cover from the feed is enough for the card; do NOT mark
                # images_resolved here — that would set parse_status=resolved
                # and skip torrent enrichment (private feeds have no magneturl).
                metadata["cover"] = cover
            magnet: MagnetInfo | None = None
            declared_hash = attributes.get("infohash", "")
            torrent_url: str | None = None
            candidates = [attributes.get("magneturl", ""), item.findtext("link", "")]
            candidates.extend(
                entry.get("url", "") for entry in item.findall("enclosure")
            )
            for candidate in candidates:
                clean_candidate = html.unescape(str(candidate or "")).strip()
                if clean_candidate.lower().startswith("magnet:?"):
                    try:
                        magnet = _safe_magnet(
                            clean_candidate, title, self.config.api_key
                        )
                    except MagnetError:
                        continue
                    break
                if clean_candidate and torrent_url is None:
                    torrent_url = clean_candidate
            if magnet is None and declared_hash:
                try:
                    magnet = _safe_magnet(
                        "magnet:?"
                        + urlencode({"xt": "urn:btih:" + declared_hash, "dn": title}),
                        title,
                        self.config.api_key,
                    )
                except MagnetError:
                    pass
            exclude_reason: str | None = None
            if magnet is not None and declared_hash:
                try:
                    declared = parse_magnet(
                        "magnet:?" + urlencode({"xt": "urn:btih:" + declared_hash})
                    ).info_hash
                except MagnetError:
                    exclude_reason = "索引声明的 infohash 无效"
                    magnet = None
                else:
                    if magnet.info_hash != declared:
                        exclude_reason = "种子 infohash 与索引声明不一致"
                        magnet = None
            if (
                magnet is None
                and torrent_url
                and download_budget
                and exclude_reason is None
            ):
                download_budget -= 1
                metadata["magnet_checked"] = True
                try:
                    # Jackett /dl waits on the tracker; keep a dedicated budget so
                    # the shared search deadline does not abort mid-download.
                    download_deadline = max(deadline, time.monotonic() + 40.0)
                    download = self._request(
                        urljoin(self.config.endpoint, torrent_url),
                        download_deadline,
                        _MAX_TORRENT_BYTES,
                        download=True,
                    )
                    magnet = (
                        _safe_magnet(download.magnet, title, self.config.api_key)
                        if download.magnet
                        else parse_torrent(
                            download.body,
                            secret=self.config.api_key,
                            listing_id=listing_id_early,
                        )
                    )
                except (TorznabError, MagnetError) as exc:
                    detail = str(exc).strip() or "unknown error"
                    if len(detail) > 180:
                        detail = detail[:177] + "..."
                    exclude_reason = f"索引种子文件解析失败：{detail}"
                    metadata["magnet_error"] = exclude_reason
            elif (
                magnet is None
                and torrent_url
                and not download_budget
                and exclude_reason is None
            ):
                exclude_reason = "本页种子解析名额已用尽，未拉取该私有种子"
                metadata["magnet_error"] = exclude_reason
            if magnet is not None and not _compatible_identity(
                title, magnet.display_name or ""
            ):
                exclude_reason = "种子文件名与条目标题番号不一致，已排除"
                magnet = None
            if magnet is not None and not _matches_identity(
                query, magnet.display_name or title, bounds
            ):
                exclude_reason = "种子文件名与搜索番号不完全匹配，已排除"
                magnet = None
            seeders = _integer(attributes.get("seeders"))
            leechers = _integer(attributes.get("leechers"))
            if leechers is None and seeders is not None:
                peers = _integer(attributes.get("peers"))
                if peers is not None and peers >= seeders:
                    leechers = peers - seeders
            activity_names = (
                self.source_id,
                self.config.display_name,
                *urlsplit(self.config.endpoint).path.split("/"),
            )
            placeholder = any(
                re.sub(r"[^a-z0-9]", "", name.lower()) in _PLACEHOLDER_ACTIVITY_SOURCES
                for name in activity_names
            )
            if placeholder:
                seeders = leechers = None
            observed = (
                datetime.now(timezone.utc).isoformat()
                if seeders is not None or leechers is not None
                else None
            )
            metadata["indexer_reported_activity"] = {
                "seeders": seeders,
                "leechers": leechers,
                "reported_at": observed,
                "verified_by_qb": False,
            }
            listing_id = listing_id_early or _listing_identity(item)
            item_type = _text(item.findtext("type"), 32).casefold()
            is_private_item = item_type == "private" or bool(listing_id)
            size = _integer(
                attributes.get("size") or item.findtext("size"), maximum=10**16
            )
            if size is None:
                size = next(
                    (
                        _integer(entry.get("length"), maximum=10**16)
                        for entry in item.findall("enclosure")
                        if entry.get("length")
                    ),
                    None,
                )
            publish_stamp = _display_pubdate(published)
            if magnet is not None:
                badge_parts: list[str] = []
                if publish_stamp:
                    badge_parts.append(f"发布 {publish_stamp}")
                if seeders is not None:
                    badge_parts.append(f"索引报告 {seeders} 做种 · 未实测")
                factor = attributes.get("downloadvolumefactor")
                if factor is not None and str(factor).strip() != "":
                    try:
                        factor_value = float(factor)
                    except ValueError:
                        factor_value = None
                    if factor_value == 0:
                        badge_parts.append("免费下载")
                    elif factor_value is not None and factor_value < 1:
                        badge_parts.append(f"{factor_value:g}x 下载")
                if listing_id:
                    badge_parts.append(f"种子 #{listing_id}")
                badges = tuple(badge_parts)
                if is_private_item and listing_id:
                    magnet = _with_private_listing(magnet, listing_id)
                magnet = replace(
                    magnet,
                    reported_size_bytes=size or magnet.reported_size_bytes,
                    badges=badges,
                    reported_seeders=seeders,
                    reported_leechers=leechers,
                    reported_at=observed,
                )
                # Private tracker listings with the same title/hash are still
                # distinct torrents (freeleech vs normal, different ids).
                identity = (
                    f"listing:{listing_id}"
                    if is_private_item and listing_id
                    else magnet.info_hash
                )
            else:
                identity = (
                    f"listing:{listing_id}"
                    if listing_id
                    else f"title:{title.casefold()}"
                )
            if identity in seen:
                continue
            seen.add(identity)
            detail_url = next(
                (
                    clean
                    for value in (
                        item.findtext("comments", ""),
                        item.findtext("guid", ""),
                    )
                    if (clean := _public_result_url(value, self.config)) is not None
                ),
                None,
            )
            if exclude_reason:
                metadata["excluded_torrent"] = {
                    "listing_id": listing_id,
                    "title": display_title,
                    "reason": exclude_reason,
                    "size_bytes": size,
                    "seeders": seeders,
                    "leechers": leechers,
                    "published_at": publish_stamp,
                    "detail_url": detail_url,
                }
                if "magnet_error" not in metadata:
                    metadata["magnet_error"] = exclude_reason
            # Private PT feeds expose .torrent enclosures, not magnet: links.
            # Treat a downloadable enclosure as "available" so the UI does not
            # say "未知" while enrichment / first-pass fetch is still running.
            if magnet is not None:
                magnet_hint = "available"
            elif metadata.get("magnet_error") or exclude_reason:
                magnet_hint = "unavailable"
            elif torrent_url and (is_private_item or metadata.get("magnet_checked")):
                magnet_hint = "available"
                if torrent_url and "torrent_url" not in metadata:
                    metadata["torrent_url"] = torrent_url
            else:
                magnet_hint = "unknown"
            output.append(
                SearchResult(
                    source=self.source_id,
                    title=display_title,
                    url=detail_url,
                    code=code,
                    date=release_date,
                    details=SourceDetails(
                        title=display_title,
                        original_title=description or None,
                        release_date=release_date,
                    ),
                    magnet_hint=magnet_hint,
                    magnets=(magnet,) if magnet else (),
                    metadata=metadata,
                )
            )
            if preferred_listing is not None:
                break
            if len(output) >= bounds.limit:
                break
        return tuple(output)

    def retry_listing(self, code: str, listing_id: str) -> SearchResult:
        """Re-fetch one private listing by id (dedicated /dl budget, no siblings)."""
        clean_listing = str(listing_id or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", clean_listing):
            raise TorznabError("listing_id is invalid")
        normalized = normalize_catalog_code(str(code or "").strip())
        if normalized is None:
            raise TorznabError("番号无效，无法重新解析该种子")
        bounds = SearchBounds(
            limit=50,
            page=1,
            max_pages=1,
            fetch_magnets=True,
            detail_limit=1,
            timeout_seconds=30.0,
            search_kind="code",
            match="exact",
            filters={},
            semantic_refs={},
        )
        matches = self.search(
            normalized[0], bounds, only_listing_id=clean_listing
        )
        if not matches:
            raise TorznabError("索引未返回该种子条目，请确认番号与种子编号")
        return matches[0]

    def diagnostic_detail_search(
        self, query: str, bounds: SearchBounds
    ) -> tuple[SearchResult, ...]:
        return self.search(query, replace(bounds, fetch_magnets=True))

    def detail_url_allowed(self, url: str) -> bool:
        """Validate a displayed source link; enrichment never fetches this URL."""
        return _public_result_url(url, self.config) is not None

    def enrich_results(
        self,
        results: tuple[SearchResult, ...],
        bounds: SearchBounds,
        *,
        include_images: bool = False,
        detail_limit: int | None = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> tuple[SearchResult, ...]:
        """Restore a compact work snapshot through its configured indexer API."""
        bounds = bounds.normalized()
        budget = bounds.detail_limit if detail_limit is None else max(0, detail_limit)
        query_bounds = replace(
            bounds,
            page=1,
            max_pages=1,
            fetch_magnets=True,
            detail_limit=max(1, bounds.detail_limit),
            search_kind="code",
            match="exact",
            filters={},
            semantic_refs={},
        )
        output: list[SearchResult] = []
        for result in results:
            if result.source != self.source_id or (cancelled and cancelled()):
                output.append(result)
                continue
            if result.magnets and not result.metadata.get("magnet_error"):
                output.append(
                    replace(
                        result,
                        metadata={
                            **result.metadata,
                            "magnet_checked": True,
                            "magnet_count": len(result.magnets),
                            "details_resolved": True,
                        },
                    )
                )
                continue
            if budget <= 0 or (
                result.metadata.get("magnet_checked")
                and not result.metadata.get("magnet_error")
            ):
                output.append(result)
                continue
            budget -= 1
            metadata = dict(result.metadata)
            magnets = {
                _private_magnet_key(magnet): magnet for magnet in result.magnets
            }
            code = normalize_catalog_code(result.code)
            error: str | None = None
            if code is None:
                error = "索引作品缺少有效番号，无法重新查询磁链"
            else:
                try:
                    matches = tuple(
                        candidate
                        for candidate in self.search(code[0], query_bounds)
                        if candidate.source == self.source_id
                        and canonical_catalog_code(candidate.code) == code[1]
                    )
                    if not matches:
                        error = "索引未返回同一番号的结果，未能恢复磁链"
                    else:
                        for candidate in matches:
                            for magnet in candidate.magnets:
                                # Keep each PT listing as its own download row.
                                magnets[_private_magnet_key(magnet)] = magnet
                        if not magnets:
                            if any(
                                candidate.metadata.get("magnet_error")
                                for candidate in matches
                            ):
                                error = "部分索引结果未能解析磁链，尚未验证可下载性"
                            else:
                                error = "索引未返回可下载磁链，尚未验证可下载性"
                        # Sibling listing 404 must not hide successfully parsed torrents.
                except Exception:
                    # Upstream failures may contain credential-bearing URLs.
                    error = "索引磁链查询失败，请稍后重试"
            if cancelled and cancelled():
                output.append(result)
                continue
            metadata.update(
                {
                    "indexer": self.source_id,
                    "indexer_name": self.config.display_name or self.source_id,
                    "magnet_checked": True,
                    "magnet_count": len(magnets),
                    "details_resolved": True,
                }
            )
            if error:
                metadata["magnet_error"] = error
            else:
                metadata.pop("magnet_error", None)
            output.append(
                replace(
                    result,
                    magnets=tuple(magnets.values()),
                    magnet_hint=(
                        "available"
                        if magnets or result.magnet_hint == "available"
                        else "unknown"
                    ),
                    metadata=metadata,
                )
            )
        return tuple(output)

    def _request(
        self, url: str, deadline: float, max_bytes: int, *, download: bool = False
    ) -> _Response:
        try:
            return _request_bytes(
                self.config,
                url,
                deadline=deadline,
                max_bytes=max_bytes,
                download=download,
            )
        except TorznabError:
            raise
        except Exception as exc:
            # Transport exceptions can contain a complete credential-bearing URL.
            raise TorznabError(
                f"Torznab request failed ({_transport_error_message(exc)})"
            ) from None


class PendingPrivateTorznabIndexer(PrivateTorznabIndexer):
    """An enabled torrent source whose upstream is not usable yet.

    It keeps its place among the torrent sources but is always skipped with
    ``reason``, so a companion service that is still starting never turns
    into a search error.
    """

    def __init__(self, source_id: str, reason: str) -> None:
        self.source_id = source_id
        self.base_url = ""
        self.reason = reason

    def skip_reason(self, query: str, bounds: SearchBounds) -> str | None:
        return self.reason

    def search(self, query: str, bounds: SearchBounds) -> tuple[SearchResult, ...]:
        return ()


def parse_torznab_feed(
    body: bytes, *, max_bytes: int = 4 * 1024 * 1024
) -> tuple[ET.Element, ...]:
    if (
        not isinstance(body, bytes)
        or not body
        or len(body) > min(max_bytes, 4 * 1024 * 1024)
    ):
        raise TorznabError("Torznab response size is invalid")
    try:
        text = body.decode("utf-8-sig")
    except UnicodeError:
        raise TorznabError("Torznab response must use UTF-8") from None
    if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        raise TorznabError("Torznab response contains a forbidden XML declaration")
    try:
        root = ET.fromstring(text)
    except (ET.ParseError, ValueError):
        raise TorznabError("Torznab returned invalid XML") from None
    if root.tag == "error":
        raise TorznabError("Torznab service rejected the search request")
    if root.tag != "rss" or root.find("channel") is None:
        raise TorznabError("Torznab response is not an RSS feed")
    return tuple(root.findall("./channel/item")[:200])


def parse_torrent(
    body: bytes, *, secret: str = "", listing_id: str | None = None
) -> MagnetInfo:
    """Compute the v1 BTIH from the original bencoded info bytes, not a re-encode."""
    reader = _BencodeReader(body)
    payload = reader.read()
    if (
        reader.position != len(body)
        or not isinstance(payload, dict)
        or reader.info_span is None
    ):
        raise TorznabError("Invalid torrent metainfo")
    info = payload.get(b"info")
    if not isinstance(info, dict):
        raise TorznabError("Torrent has no info dictionary")
    name = _torrent_text(info.get(b"name.utf-8") or info.get(b"name"))
    pieces = info.get(b"pieces")
    piece_length = info.get(b"piece length")
    if (
        not name
        or not isinstance(pieces, bytes)
        or not pieces
        or len(pieces) % 20
        or not isinstance(piece_length, int)
        or not 1 <= piece_length <= 64 * 1024 * 1024
    ):
        raise TorznabError("Torrent does not contain supported v1 file metadata")
    if b"files" in info:
        files = info[b"files"]
        if (
            not isinstance(files, list)
            or not files
            or len(files) > 10_000
            or b"length" in info
        ):
            raise TorznabError("Torrent file list is invalid")
        size = 0
        for item in files:
            if (
                not isinstance(item, dict)
                or not isinstance(item.get(b"length"), int)
                or item[b"length"] < 0
                or not isinstance(item.get(b"path"), list)
                or not item[b"path"]
            ):
                raise TorznabError("Torrent file entry is invalid")
            size += item[b"length"]
    else:
        size = info.get(b"length")
    if (
        not isinstance(size, int)
        or not 0 < size <= 10**16
        or len(pieces) // 20 != (size + piece_length - 1) // piece_length
    ):
        raise TorznabError("Torrent size and piece count do not agree")
    is_private = info.get(b"private") == 1
    start, end = reader.info_span
    info_hash = hashlib.sha1(body[start:end], usedforsecurity=False).hexdigest()
    if is_private:
        # Keep the original .torrent for qB; a public-style magnet would drop
        # the private access contract (passkey trackers).
        clean_listing = str(listing_id or "").strip() or None
        try:
            from jav_pilot.torrent.private_cache import store_torrent

            store_torrent(info_hash, body, listing_id=clean_listing)
        except Exception:
            pass
        pairs = [("xt", "urn:btih:" + info_hash), ("dn", name), ("xl", str(size))]
        magnet = _safe_magnet("magnet:?" + urlencode(pairs), name, secret)
        if clean_listing:
            magnet = _with_private_listing(magnet, clean_listing)
        return replace(magnet, exact_length=size)
    trackers: list[str] = []
    announce = _torrent_text(payload.get(b"announce"))
    if announce:
        trackers.append(announce)
    tiers = payload.get(b"announce-list", [])
    if isinstance(tiers, list):
        for tier in tiers[:32]:
            if isinstance(tier, list):
                trackers.extend(
                    value for raw in tier[:16] if (value := _torrent_text(raw))
                )
    pairs = [("xt", "urn:btih:" + info_hash), ("dn", name), ("xl", str(size))]
    pairs.extend(
        ("tr", value)
        for value in dict.fromkeys(trackers)
        if _safe_tracker(value, secret)
    )
    magnet = _safe_magnet("magnet:?" + urlencode(pairs), name, secret)
    return replace(magnet, exact_length=size)


class _BencodeReader:
    def __init__(self, body: bytes) -> None:
        if not isinstance(body, bytes) or not 1 <= len(body) <= _MAX_TORRENT_BYTES:
            raise TorznabError("Torrent size is invalid")
        self.body = body
        self.position = 0
        self.nodes = 0
        self.info_span: tuple[int, int] | None = None

    def read(self, depth: int = 0) -> Any:
        self.nodes += 1
        if depth > 32 or self.nodes > 100_000 or self.position >= len(self.body):
            raise TorznabError("Torrent structure exceeds parsing limits")
        marker = self.body[self.position : self.position + 1]
        if marker == b"i":
            self.position += 1
            end = self.body.find(b"e", self.position, self.position + 23)
            raw = self.body[self.position : end] if end >= 0 else b""
            if not re.fullmatch(rb"(?:0|-?[1-9][0-9]{0,19})", raw):
                raise TorznabError("Torrent integer is invalid")
            self.position = end + 1
            return int(raw)
        if marker in {b"l", b"d"}:
            self.position += 1
            result: Any = [] if marker == b"l" else {}
            previous: bytes | None = None
            while (
                self.position < len(self.body)
                and self.body[self.position : self.position + 1] != b"e"
            ):
                if marker == b"l":
                    result.append(self.read(depth + 1))
                    continue
                key = self.read(depth + 1)
                if not isinstance(key, bytes) or (
                    previous is not None and key <= previous
                ):
                    raise TorznabError("Torrent dictionary keys are invalid")
                previous = key
                start = self.position
                result[key] = self.read(depth + 1)
                if depth == 0 and key == b"info":
                    self.info_span = (start, self.position)
            if self.position >= len(self.body):
                raise TorznabError("Torrent container is truncated")
            self.position += 1
            return result
        end = self.body.find(b":", self.position, self.position + 10)
        raw = self.body[self.position : end] if end >= 0 else b""
        if not re.fullmatch(rb"(?:0|[1-9][0-9]{0,7})", raw):
            raise TorznabError("Torrent string length is invalid")
        length = int(raw)
        start = end + 1
        self.position = start + length
        if self.position > len(self.body):
            raise TorznabError("Torrent string is truncated")
        return self.body[start : self.position]


def _request_bytes(
    config: TorznabConfig, url: str, *, deadline: float, max_bytes: int, download: bool
) -> _Response:
    configured_origin = _origin(config.endpoint)
    initial_origin = _origin(url)
    if initial_origin != configured_origin and not download:
        raise TorznabError("Torznab request left its configured service")
    if download:
        # Tracker-backed /dl fetches often need longer than a search page.
        deadline = max(deadline, time.monotonic() + 40.0)
    redirects = 0
    transport_attempts = 0
    while redirects < 3 and transport_attempts < 4:
        parsed = _checked_url(url)
        service_request = _origin(url) == configured_origin
        # Jackett /dl often 302s to the tracker CDN. That hop is public HTTPS and
        # must use the container proxy (pinned sockets ignore HTTP_PROXY).
        if download and not service_request:
            return _proxy_https_download(
                url, deadline=deadline, max_bytes=max_bytes
            )
        is_jackett_dl = bool(re.search(r"(?:^|/)dl/", parsed.path or ""))
        if download and service_request and is_jackett_dl:
            # Prefer urllib on the LAN Jackett hop: no env proxy, no watchdog abort
            # that looks like RemoteDisconnected when Jackett is slow upstream.
            return _lan_jackett_download(
                config, url, deadline=deadline, max_bytes=max_bytes
            )
        pairs = parse_qsl(parsed.query, keep_blank_values=True, max_num_fields=64)
        if service_request:
            if is_jackett_dl and download:
                # Keep Jackett's signed path/file query bytes intact; only swap
                # the API key. Re-encoding the whole query can break /dl/.
                target = _jackett_dl_request_target(parsed, config.api_key)
            else:
                pairs = [
                    (key, value)
                    for key, value in pairs
                    if key.lower() not in _SECRET_KEYS
                ]
                pairs.append(("apikey", config.api_key))
                target = urlunsplit(
                    ("", "", parsed.path or "/", urlencode(pairs), "")
                )
        elif _contains_secret(url, config.api_key) or any(
            key.lower() in _SECRET_KEYS for key, _ in pairs
        ):
            raise TorznabError("External torrent URL contains credentials")
        else:
            target = urlunsplit(
                ("", "", parsed.path or "/", parsed.query, "")
            )
        host = parsed.hostname or ""
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        # The configured endpoint is administrator-chosen, like the qBittorrent
        # URL, so it may name a private service. Everything else a feed points
        # at is untrusted and must resolve to public addresses only.
        if service_request:
            addresses = config.pinned_addresses or _service_addresses(host, port)
        else:
            addresses = resolve_public_addresses(host, port)
        if not addresses:
            raise TorznabError("Torznab request target is not allowed")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TorznabError("Torznab request timed out")
        connection = _PinnedConnection(
            host, port, addresses[0], tls=parsed.scheme == "https", timeout=remaining
        )
        response = None
        watchdog = None
        try:
            try:
                connection.connect()
                transport_socket = connection.sock
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TorznabError("Torznab request timed out")
                # A per-read timeout alone permits slow header/body trickles to
                # exceed the overall search budget. Interrupt the pinned socket
                # at the absolute deadline as well, then cancel the bounded timer.
                watchdog = threading.Timer(
                    remaining, _abort_socket, args=(transport_socket,)
                )
                watchdog.daemon = True
                watchdog.start()
                connection.request(
                    "GET",
                    target,
                    headers={
                        "Accept": "application/x-bittorrent,application/rss+xml,application/xml,*/*",
                        "Accept-Encoding": "identity",
                        "User-Agent": "JAV-Pilot/Torznab",
                    },
                )
                response = connection.getresponse()
            except _TRANSIENT_TRANSPORT as exc:
                # Jackett drops idle/concurrent LAN sockets under load; retry a
                # couple of times before surfacing "暂时无法访问".
                if not service_request or transport_attempts >= 2:
                    raise TorznabError(
                        f"Torznab request failed ({_transport_error_message(exc)})"
                    ) from None
                transport_attempts += 1
                pause = min(0.35 * transport_attempts, max(0.0, deadline - time.monotonic()) / 4)
                if pause > 0:
                    time.sleep(pause)
                continue
            if response.status in {301, 302, 303, 307, 308}:
                location = response.getheader("Location", "")
                if download and location.lower().startswith("magnet:?"):
                    return _Response(magnet=location)
                redirected = urljoin(url, location)
                if not location:
                    raise TorznabError("Torznab cross-origin redirect was rejected")
                # Some Jackett setups 302 /dl to the tracker CDN. Search stays
                # same-origin; downloads may follow public HTTPS hops.
                if _origin(redirected) != _origin(url):
                    if not (
                        download and _public_https_download_target(redirected)
                    ):
                        raise TorznabError(
                            "Torznab cross-origin redirect was rejected"
                        )
                url = redirected
                redirects += 1
                continue
            if response.status != 200:
                raise TorznabError(f"Torznab HTTP {response.status}")
            if response.getheader("Content-Encoding", "identity").lower() not in {
                "",
                "identity",
            }:
                raise TorznabError("Torznab response encoding is unsupported")
            declared_size = _integer(
                response.getheader("Content-Length"), maximum=10**20
            )
            if declared_size is not None and declared_size > max_bytes:
                raise TorznabError("Torznab response exceeds the byte limit")
            chunks: list[bytes] = []
            size = 0
            while size <= max_bytes:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TorznabError("Torznab request timed out")
                # http.client closes the socket once a Connection: close
                # response is complete; the next read1() then returns b"".
                if transport_socket is not None and transport_socket.fileno() != -1:
                    transport_socket.settimeout(remaining)
                try:
                    chunk = response.read1(min(64 * 1024, max_bytes + 1 - size))
                except _TRANSIENT_TRANSPORT as exc:
                    if not service_request or transport_attempts >= 2:
                        raise TorznabError(
                            f"Torznab request failed ({_transport_error_message(exc)})"
                        ) from None
                    transport_attempts += 1
                    pause = min(
                        0.35 * transport_attempts,
                        max(0.0, deadline - time.monotonic()) / 4,
                    )
                    if pause > 0:
                        time.sleep(pause)
                    break
                if not chunk:
                    body = b"".join(chunks)
                    if download:
                        _ensure_torrent_payload(body)
                    return _Response(body=body)
                chunks.append(chunk)
                size += len(chunk)
            else:
                raise TorznabError("Torznab response exceeds the byte limit")
            continue
        finally:
            if watchdog is not None:
                watchdog.cancel()
            if response is not None:
                response.close()
            connection.close()
    if transport_attempts >= 3:
        raise TorznabError("Torznab request failed (repeated transport disconnect)")
    raise TorznabError("Torznab redirect limit exceeded")


def _abort_socket(transport_socket: socket.socket | None) -> None:
    if transport_socket is None:
        return
    try:
        transport_socket.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def _jackett_dl_request_target(parsed, api_key: str) -> str:
    """Build a /dl/ request path while preserving signed query encoding."""
    kept: list[str] = []
    for piece in (parsed.query or "").split("&"):
        if not piece:
            continue
        key = unquote(piece.split("=", 1)[0]).casefold()
        if key in _SECRET_KEYS:
            continue
        kept.append(piece)
    kept.append(f"jackett_apikey={quote(api_key, safe='')}")
    return urlunsplit(("", "", parsed.path or "/", "&".join(kept), ""))


def _public_https_download_target(url: str) -> bool:
    try:
        parsed = _checked_url(url)
    except TorznabError:
        return False
    if parsed.scheme != "https" or not parsed.hostname:
        return False
    port = parsed.port or 443
    return bool(resolve_public_addresses(parsed.hostname, port))


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


def _transport_error_message(exc: BaseException) -> str:
    text = f"{type(exc).__name__}: {exc}"
    text = " ".join(text.replace("\r", " ").replace("\n", " ").split())
    text = _URL_IN_TEXT_RE.sub("[redacted-url]", text)
    if len(text) > 160:
        text = text[:157] + "..."
    return text or "transport error"


def _lan_jackett_download(
    config: TorznabConfig, url: str, *, deadline: float, max_bytes: int
) -> _Response:
    """Fetch Jackett /dl on the LAN without env proxy or pinned-socket watchdogs.

    Pinned sockets abort at the shared search deadline and surface that as
    RemoteDisconnected when Jackett is still waiting on the tracker. urllib with
    an explicit no-proxy opener lets the dedicated download budget finish.
    """
    configured_origin = _origin(config.endpoint)
    current = url
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    headers = {
        "Accept": "application/x-bittorrent,application/rss+xml,application/xml,*/*",
        "Accept-Encoding": "identity",
        "User-Agent": "JAV-Pilot/Torznab",
    }
    redirects = 0
    transport_attempts = 0
    while redirects < 3 and transport_attempts < 4:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TorznabError("Torznab request timed out")
        if current.lower().startswith("magnet:?"):
            return _Response(magnet=current)
        parsed = _checked_url(current)
        if _origin(current) != configured_origin:
            if _public_https_download_target(current):
                return _proxy_https_download(
                    current, deadline=deadline, max_bytes=max_bytes
                )
            raise TorznabError("Torznab cross-origin redirect was rejected")
        host = parsed.hostname or ""
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        addresses = config.pinned_addresses or _service_addresses(host, port)
        if not addresses:
            raise TorznabError("Torznab request target is not allowed")
        target = _jackett_dl_request_target(parsed, config.api_key)
        # target is "/path?query"; join onto origin without re-encoding.
        request_url = f"{parsed.scheme}://{parsed.netloc}{target}"
        request = Request(request_url, headers=headers)
        response = None
        try:
            try:
                response = opener.open(request, timeout=remaining)
            except HTTPError as exc:
                if exc.code in {301, 302, 303, 307, 308}:
                    location = exc.headers.get("Location") or ""
                    try:
                        exc.close()
                    except Exception:
                        pass
                    if not location:
                        raise TorznabError(
                            "Torznab cross-origin redirect was rejected"
                        ) from None
                    if location.lower().startswith("magnet:?"):
                        return _Response(magnet=location)
                    redirected = urljoin(current, location)
                    if _origin(redirected) != configured_origin:
                        if _public_https_download_target(redirected):
                            return _proxy_https_download(
                                redirected, deadline=deadline, max_bytes=max_bytes
                            )
                        raise TorznabError(
                            "Torznab cross-origin redirect was rejected"
                        ) from None
                    current = redirected
                    redirects += 1
                    continue
                try:
                    exc.close()
                except Exception:
                    pass
                raise TorznabError(f"Torznab HTTP {exc.code}") from None
            except (URLError, *_TRANSIENT_TRANSPORT) as exc:
                reason = (
                    exc.reason
                    if isinstance(exc, URLError)
                    and isinstance(exc.reason, BaseException)
                    else exc
                )
                if transport_attempts >= 2:
                    raise TorznabError(
                        f"Torznab request failed ({_transport_error_message(reason)})"
                    ) from None
                transport_attempts += 1
                pause = min(
                    0.45 * transport_attempts,
                    max(0.0, deadline - time.monotonic()) / 4,
                )
                if pause > 0:
                    time.sleep(pause)
                continue
            encoding = str(
                response.headers.get("Content-Encoding") or "identity"
            ).lower()
            if encoding not in {"", "identity"}:
                raise TorznabError("Torznab response encoding is unsupported")
            declared = response.headers.get("Content-Length")
            if declared is not None:
                size = _integer(declared, maximum=10**20)
                if size is not None and size > max_bytes:
                    raise TorznabError("Torznab response exceeds the byte limit")
            chunks: list[bytes] = []
            total = 0
            while total <= max_bytes:
                if deadline - time.monotonic() <= 0:
                    raise TorznabError("Torznab request timed out")
                try:
                    chunk = response.read(min(64 * 1024, max_bytes + 1 - total))
                except _TRANSIENT_TRANSPORT as exc:
                    if transport_attempts >= 2:
                        raise TorznabError(
                            f"Torznab request failed ({_transport_error_message(exc)})"
                        ) from None
                    transport_attempts += 1
                    pause = min(
                        0.45 * transport_attempts,
                        max(0.0, deadline - time.monotonic()) / 4,
                    )
                    if pause > 0:
                        time.sleep(pause)
                    break
                if not chunk:
                    body = b"".join(chunks)
                    _ensure_torrent_payload(body)
                    return _Response(body=body)
                chunks.append(chunk)
                total += len(chunk)
            else:
                raise TorznabError("Torznab response exceeds the byte limit")
            continue
        finally:
            if response is not None:
                try:
                    response.close()
                except Exception:
                    pass
    if transport_attempts >= 3:
        raise TorznabError("Torznab request failed (repeated transport disconnect)")
    raise TorznabError("Torznab redirect limit exceeded")


def _proxy_https_download(
    url: str, *, deadline: float, max_bytes: int
) -> _Response:
    """Fetch a public HTTPS torrent via env proxy (HTTP(S)_PROXY / ALL_PROXY)."""
    current = url
    opener = build_opener(ProxyHandler(), _NoRedirect())
    headers = {
        "Accept": "application/x-bittorrent,application/rss+xml,application/xml,*/*",
        "Accept-Encoding": "identity",
        "User-Agent": "JAV-Pilot/Torznab",
    }
    redirects = 0
    transport_attempts = 0
    while redirects < 3 and transport_attempts < 4:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TorznabError("Torznab request timed out")
        if current.lower().startswith("magnet:?"):
            return _Response(magnet=current)
        if not _public_https_download_target(current):
            raise TorznabError("Torznab cross-origin redirect was rejected")
        request = Request(current, headers=headers)
        response = None
        try:
            try:
                response = opener.open(request, timeout=remaining)
            except HTTPError as exc:
                if exc.code in {301, 302, 303, 307, 308}:
                    location = exc.headers.get("Location") or ""
                    try:
                        exc.close()
                    except Exception:
                        pass
                    if not location:
                        raise TorznabError(
                            "Torznab cross-origin redirect was rejected"
                        ) from None
                    if location.lower().startswith("magnet:?"):
                        return _Response(magnet=location)
                    current = urljoin(current, location)
                    redirects += 1
                    continue
                try:
                    exc.close()
                except Exception:
                    pass
                raise TorznabError(f"Torznab HTTP {exc.code}") from None
            except (URLError, *_TRANSIENT_TRANSPORT) as exc:
                reason = (
                    exc.reason
                    if isinstance(exc, URLError)
                    and isinstance(exc.reason, BaseException)
                    else exc
                )
                if transport_attempts >= 2:
                    raise TorznabError(
                        f"Torznab request failed ({_transport_error_message(reason)})"
                    ) from None
                transport_attempts += 1
                pause = min(
                    0.45 * transport_attempts,
                    max(0.0, deadline - time.monotonic()) / 4,
                )
                if pause > 0:
                    time.sleep(pause)
                continue
            encoding = str(response.headers.get("Content-Encoding") or "identity").lower()
            if encoding not in {"", "identity"}:
                raise TorznabError("Torznab response encoding is unsupported")
            declared = response.headers.get("Content-Length")
            if declared is not None:
                size = _integer(declared, maximum=10**20)
                if size is not None and size > max_bytes:
                    raise TorznabError("Torznab response exceeds the byte limit")
            chunks: list[bytes] = []
            total = 0
            while total <= max_bytes:
                if deadline - time.monotonic() <= 0:
                    raise TorznabError("Torznab request timed out")
                try:
                    chunk = response.read(min(64 * 1024, max_bytes + 1 - total))
                except _TRANSIENT_TRANSPORT as exc:
                    if transport_attempts >= 2:
                        raise TorznabError(
                            f"Torznab request failed ({_transport_error_message(exc)})"
                        ) from None
                    transport_attempts += 1
                    pause = min(
                        0.45 * transport_attempts,
                        max(0.0, deadline - time.monotonic()) / 4,
                    )
                    if pause > 0:
                        time.sleep(pause)
                    break
                if not chunk:
                    body = b"".join(chunks)
                    _ensure_torrent_payload(body)
                    return _Response(body=body)
                chunks.append(chunk)
                total += len(chunk)
            else:
                raise TorznabError("Torznab response exceeds the byte limit")
            continue
        finally:
            if response is not None:
                try:
                    response.close()
                except Exception:
                    pass
    if transport_attempts >= 3:
        raise TorznabError("Torznab request failed (repeated transport disconnect)")
    raise TorznabError("Torznab redirect limit exceeded")


def _ensure_torrent_payload(body: bytes) -> None:
    if not body:
        raise TorznabError("Jackett returned an empty download")
    head = body.lstrip()[:64].lower()
    if head.startswith((b"<", b"{", b"error", b"unauthorized", b"invalid")):
        raise TorznabError("Jackett returned a non-torrent response")
    if not body.startswith(b"d"):
        raise TorznabError("Jackett download is not a bencoded torrent")


class _PinnedConnection(http.client.HTTPConnection):
    def __init__(
        self, host: str, port: int, address: str, *, tls: bool, timeout: float
    ) -> None:
        super().__init__(host, port, timeout=timeout)
        self.address = address
        self.tls = tls

    def connect(self) -> None:
        deadline = time.monotonic() + self.timeout
        self.sock = socket.create_connection((self.address, self.port), self.timeout)
        if self.tls:
            try:
                self.sock.settimeout(max(0.001, deadline - time.monotonic()))
                self.sock = ssl.create_default_context().wrap_socket(
                    self.sock, server_hostname=self.host
                )
            except Exception:
                self.sock.close()
                self.sock = None
                raise


def _service_address_allowed(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> bool:
    # ``::1`` sits inside the reserved ``::/8`` block but is plain loopback.
    return address.is_loopback or not (
        address.is_unspecified
        or address.is_multicast
        or address.is_link_local
        or address.is_reserved
    )


def _service_addresses(hostname: str, port: int) -> tuple[str, ...]:
    """Resolve the configured service once; the caller connects to a literal."""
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
    if not all(_service_address_allowed(address) for address in addresses):
        return ()
    return tuple(address.compressed for address in sorted(addresses, key=_address_order))


def _address_order(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> tuple[int, int]:
    return (address.version, int(address))


def _checked_url(value: str):
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 16 * 1024
        or _controls(value)
        or "\\" in value
    ):
        raise TorznabError("Torznab URL is invalid")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise TorznabError("Torznab URL is invalid") from None
    if (
        parsed.scheme not in {"https", "http"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or port == 0
        or parsed.fragment
    ):
        raise TorznabError("Torznab URL is invalid")
    return parsed


def _origin(value: str) -> tuple[str, str, int]:
    parsed = _checked_url(value)
    return (
        parsed.scheme,
        (parsed.hostname or "").rstrip(".").lower(),
        parsed.port or (443 if parsed.scheme == "https" else 80),
    )


def _safe_magnet(uri: str, title: str, secret: str) -> MagnetInfo:
    parsed = parse_magnet(uri)
    name = parsed.display_name or title
    if _contains_secret(name, secret):
        raise MagnetError("Magnet display name contains credentials")
    pairs = [("xt", "urn:btih:" + parsed.info_hash), ("dn", name[:1000])]
    if parsed.exact_length is not None and 0 < parsed.exact_length <= 10**16:
        pairs.append(("xl", str(parsed.exact_length)))
    pairs.extend(
        ("tr", tracker)
        for tracker in parsed.trackers[:32]
        if _safe_tracker(tracker, secret)
    )
    listing = _first_param(parsed.params, "x.ptlisting")
    if listing and re.fullmatch(r"[A-Za-z0-9._-]{1,64}", listing):
        pairs.append(("x.ptlisting", listing))
    return parse_magnet("magnet:?" + urlencode(pairs))


def _listing_identity(item: ET.Element) -> str | None:
    """Stable private-tracker listing id (distinct torrents can share a title)."""
    for value in (
        item.findtext("guid", ""),
        item.findtext("comments", ""),
        item.findtext("link", ""),
    ):
        text = _text(value, 2048)
        if not text:
            continue
        # NexusPHP-style: details.php?id=123 / download.php?id=123
        match = re.search(r"[?&]id=(\d{1,12})\b", text, re.I)
        if match:
            return match.group(1)
        # M-Team and similar: /detail/1303122 (same title, different listings)
        match = re.search(
            r"/(?:detail|details|torrent|torrents)(?:\.php)?/(\d{1,12})(?:\b|/|$)",
            text,
            re.I,
        )
        if match:
            return match.group(1)
    return None


def _iso_date_from_pubdate(value: str) -> str | None:
    """Convert RSS pubDate into YYYY-MM-DD for WorkResult.release_date."""
    parsed = _parse_pubdate(value)
    return None if parsed is None else parsed.date().isoformat()


def _display_pubdate(value: str | None) -> str | None:
    """Short torrent publish stamp for PT magnet badges."""
    parsed = _parse_pubdate(value or "")
    if parsed is None:
        return None
    return parsed.strftime("%Y-%m-%d %H:%M")


def _parse_pubdate(value: str):
    clean = _text(value, 100)
    if not clean:
        return None
    try:
        parsed = parsedate_to_datetime(clean)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _safe_cover_url(value: str, config: TorznabConfig) -> str | None:
    """Keep Jackett /img covers without embedding the API key in search JSON."""
    raw = _text(value, 4096)
    if not raw:
        return None
    try:
        parsed = _checked_url(raw)
        endpoint = _checked_url(config.endpoint)
    except TorznabError:
        return None
    host = (parsed.hostname or "").rstrip(".").lower()
    endpoint_host = (endpoint.hostname or "").rstrip(".").lower()
    if not host or host != endpoint_host:
        return None
    if parsed.scheme not in {"http", "https"}:
        return None
    path = parsed.path or ""
    if not path.startswith("/img/"):
        return None
    try:
        pairs = parse_qsl(parsed.query, keep_blank_values=True, max_num_fields=64)
    except ValueError:
        return None
    cleaned = [
        (key, item)
        for key, item in pairs
        if key.lower() not in _SECRET_KEYS
        and not _contains_secret(item, config.api_key)
    ]
    rebuilt = urlunsplit(
        (parsed.scheme, parsed.netloc, path, urlencode(cleaned), "")
    )
    if _contains_secret(rebuilt, config.api_key):
        return None
    return rebuilt


def _private_magnet_key(magnet: MagnetInfo) -> str:
    """Distinct key per private listing so two torrents are never collapsed."""
    info_hash = str(magnet.info_hash or "").strip().lower()
    listing_values = (magnet.params or {}).get("x.ptlisting") or []
    listing_id = str(listing_values[0] or "").strip() if listing_values else ""
    if info_hash and listing_id:
        return f"{info_hash}:{listing_id}"
    return info_hash or listing_id or magnet.uri


def _with_private_listing(magnet: MagnetInfo, listing_id: str) -> MagnetInfo:
    clean = str(listing_id or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", clean):
        return magnet
    if _first_param(magnet.params, "x.ptlisting") == clean:
        return magnet
    pairs = [("xt", "urn:btih:" + magnet.info_hash)]
    if magnet.display_name:
        pairs.append(("dn", magnet.display_name[:1000]))
    if magnet.exact_length is not None and 0 < magnet.exact_length <= 10**16:
        pairs.append(("xl", str(magnet.exact_length)))
    pairs.extend(("tr", tracker) for tracker in magnet.trackers[:32])
    pairs.append(("x.ptlisting", clean))
    try:
        enriched = parse_magnet("magnet:?" + urlencode(pairs))
    except MagnetError:
        return magnet
    return replace(
        enriched,
        exact_length=magnet.exact_length,
        reported_size_text=magnet.reported_size_text,
        reported_size_bytes=magnet.reported_size_bytes,
        badges=magnet.badges,
        reported_seeders=magnet.reported_seeders,
        reported_leechers=magnet.reported_leechers,
        reported_at=magnet.reported_at,
    )


def _first_param(params: dict[str, list[str]], key: str) -> str | None:
    values = params.get(key) or []
    if not values:
        return None
    value = str(values[0] or "").strip()
    return value or None


def _safe_tracker(value: str, secret: str) -> bool:
    if len(value) > 2048 or _controls(value) or _contains_secret(value, secret):
        return False
    try:
        parsed = urlsplit(value)
        parsed.port
        pairs = parse_qsl(parsed.query, max_num_fields=64)
    except ValueError:
        return False
    if (
        parsed.scheme not in {"http", "https", "udp"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.fragment
        or any(key.lower() in _SECRET_KEYS for key, _ in pairs)
    ):
        return False
    try:
        return ipaddress.ip_address(parsed.hostname).is_global
    except ValueError:
        return "." in parsed.hostname and not parsed.hostname.endswith(
            (".local", ".lan", ".internal", ".localhost")
        )


def _public_result_url(value: str, config: TorznabConfig) -> str | None:
    try:
        parsed = _checked_url(value)
        if _origin(value) == _origin(config.endpoint) or _contains_secret(
            value, config.api_key
        ):
            return None
        if any(
            key.lower() in _SECRET_KEYS
            or re.search(
                r"auth|cookie|credential|key|password|secret|session|sign|token",
                key,
                re.I,
            )
            for key, _ in parse_qsl(parsed.query, max_num_fields=64)
        ):
            return None
        hostname = (parsed.hostname or "").rstrip(".").lower()
        try:
            if not ipaddress.ip_address(hostname).is_global:
                return None
        except ValueError:
            if "." not in hostname or hostname.endswith(
                (".local", ".lan", ".internal", ".localhost")
            ):
                return None
        return value
    except (TorznabError, ValueError):
        return None


def _title_code(title: str) -> str | None:
    clean = unicodedata.normalize("NFKC", title).upper()
    fc2 = set(_FC2_RE.findall(clean))
    if fc2:
        return "FC2-PPV-" + next(iter(fc2)) if len(fc2) == 1 else None
    codes = {
        normalized
        for match in _CODE_RE.finditer(clean)
        if (normalized := normalize_catalog_code(match.group(1).replace(" ", "-")))
        is not None
    }
    return next(iter(codes))[0] if len(codes) == 1 else None


def _matches_identity(query: str, title: str, bounds: SearchBounds) -> bool:
    expected = canonical_catalog_code(query)
    if expected and expected.startswith("FC2PPV"):
        # A bare number, substring, neighbouring episode or multi-product pack
        # never proves the requested FC2 identity.
        return {
            _canonical_fc2(value)
            for value in _FC2_RE.findall(unicodedata.normalize("NFKC", title))
        } == {expected}
    if expected and (
        bounds.match == "exact"
        or (bounds.match == "auto" and looks_like_catalog_query(query))
        or bounds.search_kind == "code"
    ):
        return canonical_catalog_code(_title_code(title)) == expected
    return True


def _compatible_identity(title: str, torrent_name: str) -> bool:
    left, right = (
        canonical_catalog_code(_title_code(title)),
        canonical_catalog_code(_title_code(torrent_name)),
    )
    if not (left and right and left != right):
        return True
    # Private releases often typo the maker prefix (KTDS-622 vs [HD]KKTDS-622.mkv).
    # Keep the listing when the numeric id matches and one prefix contains the other.
    left_match = re.search(r"^(.*?)(\d+)$", left)
    right_match = re.search(r"^(.*?)(\d+)$", right)
    if not left_match or not right_match:
        return False
    if left_match.group(2) != right_match.group(2):
        return False
    left_prefix = left_match.group(1)
    right_prefix = right_match.group(1)
    return bool(left_prefix and right_prefix) and (
        left_prefix in right_prefix or right_prefix in left_prefix
    )


def _canonical_fc2(value: str) -> str:
    return "FC2PPV" + value


def _contains_secret(value: str, secret: str) -> bool:
    if not secret:
        return False
    for _ in range(4):
        if secret in value:
            return True
        decoded = unquote(value)
        if decoded == value:
            break
        value = decoded
    return False


def _controls(value: str) -> bool:
    return any(ord(character) < 32 or ord(character) == 127 for character in value)


def _text(value: object, limit: int) -> str:
    return " ".join(
        unicodedata.normalize("NFKC", str(value or "")).replace("\x00", "").split()
    )[:limit]


def _torrent_text(value: object) -> str:
    if not isinstance(value, bytes):
        return ""
    return _text(value.decode("utf-8", errors="replace"), 2048)


def _integer(value: object, *, maximum: int = 1_000_000_000) -> int | None:
    if isinstance(value, bool) or not re.fullmatch(r"\d{1,20}", str(value or "")):
        return None
    result = int(str(value))
    return result if result <= maximum else None
