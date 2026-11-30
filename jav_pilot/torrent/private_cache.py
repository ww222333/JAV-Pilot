"""Cache private .torrent files so qB can be fed the file instead of a magnet."""

from __future__ import annotations

import os
import re
from pathlib import Path

_HASH_RE = re.compile(r"^[0-9a-f]{40}$")
_LISTING_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_MAX_BYTES = 4 * 1024 * 1024


def _root() -> Path:
    base = os.environ.get("JAV_PILOT_DATA_DIR", "/app/data").strip() or "/app/data"
    path = Path(base) / "private-torrents"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _listing_key(listing_id: str | None) -> str | None:
    value = str(listing_id or "").strip()
    if not _LISTING_RE.fullmatch(value):
        return None
    return value


def store_torrent(
    info_hash: str, body: bytes, *, listing_id: str | None = None
) -> Path | None:
    digest = str(info_hash or "").strip().lower()
    if not _HASH_RE.fullmatch(digest):
        return None
    if not isinstance(body, bytes) or not 1 <= len(body) <= _MAX_BYTES:
        return None
    if body[:1] != b"d":
        return None
    listing = _listing_key(listing_id)
    name = f"{digest}__{listing}.torrent" if listing else f"{digest}.torrent"
    target = _root() / name
    tmp = target.with_suffix(".torrent.tmp")
    tmp.write_bytes(body)
    tmp.replace(target)
    # Keep a hash-only fallback for older clients / missing listing ids.
    if listing:
        fallback = _root() / f"{digest}.torrent"
        fallback_tmp = fallback.with_suffix(".torrent.tmp")
        fallback_tmp.write_bytes(body)
        fallback_tmp.replace(fallback)
    return target


def load_torrent(
    info_hash: str, *, listing_id: str | None = None
) -> bytes | None:
    digest = str(info_hash or "").strip().lower()
    if not _HASH_RE.fullmatch(digest):
        return None
    listing = _listing_key(listing_id)
    candidates: list[Path] = []
    if listing:
        candidates.append(_root() / f"{digest}__{listing}.torrent")
    candidates.append(_root() / f"{digest}.torrent")
    for target in candidates:
        if not target.is_file():
            continue
        body = target.read_bytes()
        if 1 <= len(body) <= _MAX_BYTES:
            return body
    return None
