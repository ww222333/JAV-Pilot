"""Cache private .torrent files so qB can be fed the file instead of a magnet."""

from __future__ import annotations

import os
import re
from pathlib import Path

_HASH_RE = re.compile(r"^[0-9a-f]{40}$")
_MAX_BYTES = 4 * 1024 * 1024


def _root() -> Path:
    base = os.environ.get("JAV_PILOT_DATA_DIR", "/app/data").strip() or "/app/data"
    path = Path(base) / "private-torrents"
    path.mkdir(parents=True, exist_ok=True)
    return path


def store_torrent(info_hash: str, body: bytes) -> Path | None:
    digest = str(info_hash or "").strip().lower()
    if not _HASH_RE.fullmatch(digest):
        return None
    if not isinstance(body, bytes) or not 1 <= len(body) <= _MAX_BYTES:
        return None
    if body[:1] != b"d":
        return None
    target = _root() / f"{digest}.torrent"
    tmp = target.with_suffix(".torrent.tmp")
    tmp.write_bytes(body)
    tmp.replace(target)
    return target


def load_torrent(info_hash: str) -> bytes | None:
    digest = str(info_hash or "").strip().lower()
    if not _HASH_RE.fullmatch(digest):
        return None
    target = _root() / f"{digest}.torrent"
    if not target.is_file():
        return None
    body = target.read_bytes()
    if not 1 <= len(body) <= _MAX_BYTES:
        return None
    return body
