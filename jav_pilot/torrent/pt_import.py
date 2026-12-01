"""Manual private-tracker .torrent / RSS intake for the PT download lane."""
from __future__ import annotations

import ipaddress
import json
import re
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree as ET

from ..net.http_client import FetchError, fetch_bytes
from ..indexers.torznab_private import TorznabError, parse_torrent
from .private_cache import load_torrent, store_torrent
from .pt_lane import PT_TAG, merge_pt_tags, task_has_pt_tag

_MAX_URLS = 60
_MAX_URL_LENGTH = 8192
_MAX_TORRENT_BYTES = 4 * 1024 * 1024
_MAX_RSS_BYTES = 2 * 1024 * 1024
_TORRENT_TYPE = re.compile(r"bittorrent|torrent", re.I)

__all__ = [
    "PT_TAG",
    "PtImportError",
    "expand_pt_import_urls",
    "fetch_pt_torrent",
    "import_pt_torrent_url",
    "merge_pt_tags",
    "parse_pt_download_urls",
    "task_has_pt_tag",
]


class PtImportError(ValueError):
    """Raised when a pasted PT download URL cannot be imported."""


def parse_pt_download_urls(text: object) -> list[str]:
    if not isinstance(text, str):
        raise PtImportError("PT download input is invalid")
    lines = [line.strip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    urls: list[str] = []
    seen: set[str] = set()
    for line in lines:
        if not line or line.startswith("#"):
            continue
        if len(line) > _MAX_URL_LENGTH:
            raise PtImportError("PT download URL is too long")
        _validate_pt_url(line)
        if line in seen:
            continue
        seen.add(line)
        urls.append(line)
        if len(urls) > _MAX_URLS:
            raise PtImportError("Too many PT download URLs")
    if not urls:
        raise PtImportError("No PT download URLs were provided")
    return urls


def expand_pt_import_urls(text: object) -> list[str]:
    """Expand pasted HTTPS links: RSS feeds become enclosure torrent URLs."""
    seed_urls = parse_pt_download_urls(text)
    expanded: list[str] = []
    seen: set[str] = set()
    for seed in seed_urls:
        body = _fetch_pt_payload(seed)
        if _looks_like_torrent(body):
            if seed not in seen:
                seen.add(seed)
                expanded.append(seed)
        elif _looks_like_rss(body):
            for item in _torrent_urls_from_rss(body, seed):
                if item in seen:
                    continue
                seen.add(item)
                expanded.append(item)
                if len(expanded) > _MAX_URLS:
                    raise PtImportError("Too many PT download URLs")
        else:
            raise PtImportError("URL did not return a torrent file or RSS feed")
        if len(expanded) > _MAX_URLS:
            raise PtImportError("Too many PT download URLs")
    if not expanded:
        raise PtImportError("RSS feed did not contain torrent download links")
    return expanded


def fetch_pt_torrent(url: str) -> bytes:
    body = _fetch_pt_payload(url, prefer_torrent=True)
    if not _looks_like_torrent(body):
        raise PtImportError(_non_torrent_error(body))
    return body


def import_pt_torrent_url(url: str, *, info_hash: str | None = None) -> dict[str, object]:
    """Fetch and parse a PT torrent; prefer a previously cached body when possible."""
    body: bytes | None = None
    digest = str(info_hash or "").strip().lower()
    if digest:
        body = load_torrent(digest)
    if body is None:
        body = fetch_pt_torrent(url)
    try:
        magnet = parse_torrent(body)
    except TorznabError as exc:
        raise PtImportError(str(exc) or "Torrent file is invalid") from None
    store_torrent(magnet.info_hash, body)
    return {
        "url": url,
        "info_hash": magnet.info_hash,
        "display_name": magnet.display_name or magnet.info_hash,
        "magnet": magnet.uri,
        "exact_length": magnet.exact_length,
    }


def _validate_pt_url(url: str) -> None:
    parsed = urlsplit(url)
    if (
        parsed.scheme.lower() != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.fragment
    ):
        raise PtImportError("PT download URL must be https without credentials")
    host = parsed.hostname.lower().rstrip(".")
    if host in {"localhost"} or host.endswith((".localhost", ".local", ".lan", ".internal")):
        raise PtImportError("PT download host is not allowed")
    try:
        if not ipaddress.ip_address(host).is_global:
            raise PtImportError("PT download host is not allowed")
    except ValueError:
        if "." not in host:
            raise PtImportError("PT download host is not allowed") from None


def _fetch_pt_payload(url: str, *, prefer_torrent: bool = False) -> bytes:
    origin = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
    limit = _MAX_TORRENT_BYTES if prefer_torrent else _MAX_RSS_BYTES
    accept = (
        "application/x-bittorrent,*/*;q=0.8"
        if prefer_torrent
        else "application/x-bittorrent,application/rss+xml,application/xml,text/xml,*/*;q=0.8"
    )
    try:
        # PT download links (e.g. M-Team RSS dlv2) often 302 to a CDN host.
        body = fetch_bytes(
            url,
            timeout=45,
            max_bytes=limit,
            allowed_origins=(origin,),
            allow_public_https_redirects=True,
            headers={
                "Accept": accept,
                "User-Agent": "JAV-Pilot/PT-Import",
            },
        )
    except FetchError as exc:
        raise PtImportError(str(exc) or "PT download failed") from None
    if not isinstance(body, bytes) or not 1 <= len(body) <= limit:
        raise PtImportError("PT download response is invalid")
    return body


def _looks_like_torrent(body: bytes) -> bool:
    return bool(body) and body[:1] == b"d" and len(body) <= _MAX_TORRENT_BYTES


def _non_torrent_error(body: bytes) -> str:
    head = body.lstrip()[:1]
    if head == b"{":
        try:
            payload = json.loads(body.decode("utf-8", errors="replace"))
        except (TypeError, ValueError, UnicodeError):
            payload = None
        if isinstance(payload, dict):
            message = str(payload.get("message") or "").strip()
            if message:
                lowered = message.lower()
                if any(token in message for token in ("有效期", "不可用", "过期")) or "expir" in lowered:
                    return f"PT download link expired: {message}"
                return f"PT download rejected: {message}"
    return "URL did not return a torrent file"


def _looks_like_rss(body: bytes) -> bool:
    head = body.lstrip()[:400].lower()
    return head.startswith(b"<?xml") or head.startswith(b"<rss") or b"<rss" in head


def _torrent_urls_from_rss(body: bytes, feed_url: str) -> list[str]:
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        raise PtImportError("RSS feed is invalid") from exc
    tag = root.tag.lower() if isinstance(root.tag, str) else ""
    if not tag.endswith("rss") and root.find("channel") is None:
        raise PtImportError("URL did not return a torrent file or RSS feed")
    urls: list[str] = []
    seen: set[str] = set()
    for item in root.findall("./channel/item"):
        candidates: list[str] = []
        for enclosure in item.findall("enclosure"):
            href = str(enclosure.get("url") or "").strip()
            kind = str(enclosure.get("type") or "")
            if href and (not kind or _TORRENT_TYPE.search(kind) or href.lower().endswith(".torrent")):
                candidates.append(href)
        if not candidates:
            link = str(item.findtext("link") or "").strip()
            if link and _looks_like_download_href(link):
                candidates.append(link)
        for raw in candidates:
            absolute = urljoin(feed_url, raw)
            try:
                _validate_pt_url(absolute)
            except PtImportError:
                continue
            if absolute in seen:
                continue
            seen.add(absolute)
            urls.append(absolute)
            break
    return urls


def _looks_like_download_href(url: str) -> bool:
    lower = url.lower()
    if lower.endswith(".torrent"):
        return True
    return any(
        token in lower
        for token in (
            "download",
            "passkey=",
            "sign=",
            "torrent.php",
            "/rss/download",
            "dl=",
        )
    )
