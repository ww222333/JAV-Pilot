"""Manual private-tracker .torrent URL intake for the PT download lane."""
from __future__ import annotations

from urllib.parse import urlsplit

from ..net.http_client import FetchError, fetch_bytes
from ..indexers.torznab_private import TorznabError, parse_torrent
from .private_cache import store_torrent
from .pt_lane import PT_TAG, merge_pt_tags, task_has_pt_tag

_MAX_URLS = 40
_MAX_URL_LENGTH = 4096
_MAX_TORRENT_BYTES = 4 * 1024 * 1024

__all__ = [
    "PT_TAG",
    "PtImportError",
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
        parsed = urlsplit(line)
        if (
            parsed.scheme.lower() != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.fragment
        ):
            raise PtImportError("PT download URL must be https without credentials")
        host = parsed.hostname.lower().rstrip(".")
        if host in {"localhost"} or host.endswith(".localhost") or host.endswith(".local"):
            raise PtImportError("PT download host is not allowed")
        if line in seen:
            continue
        seen.add(line)
        urls.append(line)
        if len(urls) > _MAX_URLS:
            raise PtImportError("Too many PT download URLs")
    if not urls:
        raise PtImportError("No PT download URLs were provided")
    return urls


def fetch_pt_torrent(url: str) -> bytes:
    origin = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
    try:
        body = fetch_bytes(
            url,
            timeout=45,
            max_bytes=_MAX_TORRENT_BYTES,
            allowed_origins=(origin,),
            headers={
                "Accept": "application/x-bittorrent,*/*;q=0.8",
                "User-Agent": "JAV-Pilot/PT-Import",
            },
        )
    except FetchError as exc:
        raise PtImportError(str(exc) or "PT torrent download failed") from None
    if not isinstance(body, bytes) or not 1 <= len(body) <= _MAX_TORRENT_BYTES or body[:1] != b"d":
        raise PtImportError("URL did not return a torrent file")
    return body


def import_pt_torrent_url(url: str) -> dict[str, object]:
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
