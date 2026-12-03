"""Persistent product detail catalog keyed by content kind + 番号/title.

``/meta/{jav|domestic|tv}/{key}`` reads and writes here so the same catalog
identity always opens one stored detail. Incomplete entries can still be
filled; only an explicit refresh replaces the whole snapshot.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from ..config.content_types import CONTENT_TYPE_SET, normalize_content_type
from ..core.catalog_code import canonical_catalog_code, normalize_catalog_code
from ..core.migrations import SQLiteMigration, migrate_sqlite, require_columns
from ..core.models import WorkResult
from .detail_prefetch import work_result_from_snapshot

META_CATALOG_SCHEMA_COMPONENT = "meta_catalog"
META_CATALOG_SCHEMA_VERSION = 1
MAX_META_KEY_LENGTH = 180
_WHITESPACE = re.compile(r"\s+")


class MetaCatalogError(RuntimeError):
    pass


class MetaCatalogUnavailableError(MetaCatalogError):
    pass


class MetaCatalogRequestError(MetaCatalogError):
    pass


def normalize_meta_kind(value: object) -> str:
    kind = normalize_content_type(value, default="")
    if kind not in CONTENT_TYPE_SET:
        raise MetaCatalogRequestError("meta kind is invalid")
    return kind


def normalize_meta_key(kind: object, raw: object) -> tuple[str, str]:
    """Return ``(key_norm, key_display)`` for storage and URLs."""

    clean_kind = normalize_meta_kind(kind)
    text = unicodedata.normalize("NFKC", str(raw or "")).strip()
    text = _WHITESPACE.sub(" ", text)
    if not text or len(text) > MAX_META_KEY_LENGTH:
        raise MetaCatalogRequestError("meta key is invalid")
    if clean_kind == "jav":
        normalized = normalize_catalog_code(text)
        if normalized is not None:
            display, key = normalized
            return key, display
        canonical = canonical_catalog_code(text)
        if canonical is not None:
            return canonical, canonical
    # tv / domestic (and jav fallbacks without a catalog code): title identity.
    return text.casefold(), text


def work_gaps(work: object, kind: object) -> list[str]:
    """Fields still missing from a stored snapshot."""

    clean_kind = normalize_meta_kind(kind)
    if not isinstance(work, dict):
        return ["cover", "synopsis", "detail"]
    gaps: list[str] = []
    cover = work.get("cover")
    if not isinstance(cover, dict) or not str(cover.get("url") or "").strip():
        gaps.append("cover")
    sources = work.get("sources")
    source_rows = sources if isinstance(sources, list) else []
    if not any(
        isinstance(row, dict) and str(row.get("description") or "").strip()
        for row in source_rows
    ):
        gaps.append("synopsis")
    if not any(
        isinstance(row, dict) and str(row.get("detail_url") or "").strip()
        for row in source_rows
    ):
        gaps.append("detail")
    if clean_kind == "jav":
        magnets = work.get("magnets")
        hint = str(work.get("magnet_hint") or "")
        if not (isinstance(magnets, list) and magnets) and hint != "unavailable":
            gaps.append("magnets")
    return gaps


def work_is_complete(work: object, kind: object) -> bool:
    return not work_gaps(work, kind)


class MetaCatalogStore:
    def __init__(self, path: Path | str, *, clock: Any = time.time) -> None:
        self.path = Path(path)
        self._clock = clock
        self._lock = threading.RLock()
        if not self.path.is_absolute():
            raise MetaCatalogUnavailableError("meta catalog database path must be absolute")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def get(self, kind: object, key: object) -> dict[str, Any] | None:
        clean_kind = normalize_meta_kind(kind)
        key_norm, _display = normalize_meta_key(clean_kind, key)
        with self._lock, self._connect() as connection:
            row = connection.execute(
                """
                SELECT kind, key_norm, key_display, work_json, seed_json, updated_at
                FROM meta_entries
                WHERE kind = ? AND key_norm = ?
                """,
                (clean_kind, key_norm),
            ).fetchone()
        if row is None:
            return None
        return _entry_payload(row)

    def upsert(
        self,
        kind: object,
        key: object,
        work: object,
        *,
        seed: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_kind = normalize_meta_kind(kind)
        key_norm, key_display = normalize_meta_key(clean_kind, key)
        work_dict = _work_dict(work)
        seed_payload = dict(seed or {})
        seed_payload.setdefault("kind", clean_kind)
        seed_payload.setdefault("key", key_display)
        now = float(self._clock())
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                INSERT INTO meta_entries (
                    kind, key_norm, key_display, work_json, seed_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(kind, key_norm) DO UPDATE SET
                    key_display = excluded.key_display,
                    work_json = excluded.work_json,
                    seed_json = excluded.seed_json,
                    updated_at = excluded.updated_at
                """,
                (
                    clean_kind,
                    key_norm,
                    key_display,
                    json.dumps(work_dict, ensure_ascii=False, separators=(",", ":")),
                    json.dumps(seed_payload, ensure_ascii=False, separators=(",", ":")),
                    now,
                ),
            )
            connection.commit()
        entry = self.get(clean_kind, key_display)
        if entry is None:
            raise MetaCatalogError("meta catalog entry could not be read back")
        return entry

    def _initialize(self) -> None:
        with self._connect() as connection:
            migrate_sqlite(
                connection,
                component=META_CATALOG_SCHEMA_COMPONENT,
                current_version=META_CATALOG_SCHEMA_VERSION,
                migrations=(SQLiteMigration(1, _create_schema, _verify_schema),),
                clock=self._clock,
                verify_current=_verify_schema,
            )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=30.0, isolation_level=None)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA busy_timeout = 30000")
            yield connection
        finally:
            connection.close()


def _work_dict(work: object) -> dict[str, Any]:
    if isinstance(work, WorkResult):
        return work.to_dict()
    if isinstance(work, dict):
        # Round-trip through the snapshot parser so stored JSON stays valid.
        return work_result_from_snapshot(work).to_dict()
    raise MetaCatalogRequestError("meta work payload is invalid")


def _entry_payload(row: sqlite3.Row) -> dict[str, Any]:
    try:
        work = json.loads(str(row["work_json"]))
        seed = json.loads(str(row["seed_json"]))
    except (TypeError, ValueError) as exc:
        raise MetaCatalogError("meta catalog entry is corrupt") from exc
    if not isinstance(work, dict) or not isinstance(seed, dict):
        raise MetaCatalogError("meta catalog entry is corrupt")
    kind = str(row["kind"])
    return {
        "kind": kind,
        "key": str(row["key_display"]),
        "key_norm": str(row["key_norm"]),
        "work": work,
        "seed": seed,
        "gaps": work_gaps(work, kind),
        "complete": work_is_complete(work, kind),
        "updated_at": float(row["updated_at"]),
    }


def _create_schema(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE meta_entries (
            kind TEXT NOT NULL,
            key_norm TEXT NOT NULL,
            key_display TEXT NOT NULL,
            work_json TEXT NOT NULL,
            seed_json TEXT NOT NULL,
            updated_at REAL NOT NULL,
            PRIMARY KEY (kind, key_norm)
        )
        """
    )
    connection.execute(
        "CREATE INDEX meta_entries_updated_idx ON meta_entries(updated_at DESC)"
    )


def _verify_schema(connection: sqlite3.Connection) -> None:
    require_columns(
        connection,
        "meta_entries",
        ("kind", "key_norm", "key_display", "work_json", "seed_json", "updated_at"),
    )


__all__ = [
    "META_CATALOG_SCHEMA_COMPONENT",
    "META_CATALOG_SCHEMA_VERSION",
    "MetaCatalogError",
    "MetaCatalogRequestError",
    "MetaCatalogStore",
    "MetaCatalogUnavailableError",
    "normalize_meta_key",
    "normalize_meta_kind",
    "work_gaps",
    "work_is_complete",
]
