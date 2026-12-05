"""Persistent organizer transfer history for qB and Web archive events."""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from ..config.paths import default_database_path
from ..library.transfer import TRANSFER_MODES

LOGGER = logging.getLogger(__name__)

CHANNELS = frozenset({"qb", "web"})
STATUSES = frozenset({"success", "failed"})
MAX_TEXT = 500
MAX_ERROR = 400
DEFAULT_LIMIT = 50
_LOCK = threading.Lock()
_STORE: OrganizerHistoryStore | None = None


class OrganizerHistoryError(ValueError):
    pass


class OrganizerHistoryStore:
    def __init__(self, database_path: Path | None = None) -> None:
        self.path = Path(
            database_path or default_database_path("organizer_history.sqlite3")
        )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS organizer_transfers ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "title TEXT NOT NULL DEFAULT '', "
                "code TEXT NOT NULL DEFAULT '', "
                "channel TEXT NOT NULL, "
                "info_hash TEXT NOT NULL DEFAULT '', "
                "job_id TEXT NOT NULL DEFAULT '', "
                "source_path TEXT NOT NULL DEFAULT '', "
                "target_path TEXT NOT NULL DEFAULT '', "
                "transfer_mode TEXT NOT NULL DEFAULT '', "
                "size_bytes INTEGER NOT NULL DEFAULT 0, "
                "status TEXT NOT NULL, "
                "error TEXT NOT NULL DEFAULT '', "
                "rule_id TEXT NOT NULL DEFAULT '', "
                "created_at REAL NOT NULL)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS organizer_transfers_created "
                "ON organizer_transfers(created_at DESC, id DESC)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS organizer_transfers_status "
                "ON organizer_transfers(status, created_at DESC)"
            )
            connection.commit()

    def record(
        self,
        *,
        channel: str,
        status: str,
        title: str = "",
        code: str = "",
        info_hash: str = "",
        job_id: str = "",
        source_path: str = "",
        target_path: str = "",
        transfer_mode: str = "",
        size_bytes: int = 0,
        error: str = "",
        rule_id: str = "",
        created_at: float | None = None,
    ) -> dict[str, object]:
        clean_channel = str(channel or "").strip().lower()
        clean_status = str(status or "").strip().lower()
        if clean_channel not in CHANNELS:
            raise OrganizerHistoryError("organizer history channel is invalid")
        if clean_status not in STATUSES:
            raise OrganizerHistoryError("organizer history status is invalid")
        mode = str(transfer_mode or "").strip().lower()
        if mode and mode not in TRANSFER_MODES:
            raise OrganizerHistoryError("organizer history transfer mode is invalid")
        stamp = float(created_at if created_at is not None else time.time())
        payload = (
            _safe_text(title, MAX_TEXT),
            _safe_text(code, 80),
            clean_channel,
            _safe_text(info_hash, 80),
            _safe_text(job_id, 80),
            _safe_text(source_path, MAX_TEXT),
            _safe_text(target_path, MAX_TEXT),
            mode,
            max(0, int(size_bytes or 0)),
            clean_status,
            _safe_text(error, MAX_ERROR),
            _safe_text(rule_id, 80),
            stamp,
        )
        with _LOCK, closing(self._connect()) as connection:
            cursor = connection.execute(
                "INSERT INTO organizer_transfers ("
                "title, code, channel, info_hash, job_id, source_path, target_path, "
                "transfer_mode, size_bytes, status, error, rule_id, created_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                payload,
            )
            record_id = int(cursor.lastrowid)
            connection.commit()
        return self.get(record_id)

    def get(self, record_id: int) -> dict[str, object]:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM organizer_transfers WHERE id = ?",
                (int(record_id),),
            ).fetchone()
        if row is None:
            raise OrganizerHistoryError("organizer history record was not found")
        return _public(row)

    def list(
        self,
        *,
        limit: int = DEFAULT_LIMIT,
        offset: int = 0,
        status: str | None = None,
    ) -> dict[str, object]:
        clean_limit = max(1, min(int(limit), 200))
        clean_offset = max(0, int(offset))
        clauses: list[str] = []
        values: list[object] = []
        if status is not None and str(status).strip():
            clean_status = str(status).strip().lower()
            if clean_status not in STATUSES:
                raise OrganizerHistoryError("organizer history status is invalid")
            clauses.append("status = ?")
            values.append(clean_status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with closing(self._connect()) as connection:
            total = int(
                connection.execute(
                    f"SELECT COUNT(*) FROM organizer_transfers {where}",
                    values,
                ).fetchone()[0]
            )
            rows = connection.execute(
                f"SELECT * FROM organizer_transfers {where} "
                "ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                (*values, clean_limit, clean_offset),
            ).fetchall()
        return {
            "items": [_public(row) for row in rows],
            "count": total,
            "offset": clean_offset,
            "limit": clean_limit,
            "has_more": clean_offset + len(rows) < total,
        }

    def delete(self, record_id: int) -> bool:
        with _LOCK, closing(self._connect()) as connection:
            changed = connection.execute(
                "DELETE FROM organizer_transfers WHERE id = ?",
                (int(record_id),),
            ).rowcount
            connection.commit()
        return bool(changed)

    def clear(self) -> int:
        with _LOCK, closing(self._connect()) as connection:
            changed = connection.execute("DELETE FROM organizer_transfers").rowcount
            connection.commit()
        return int(changed)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=5.0, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection


def organizer_history_store(
    database_path: Path | None = None,
) -> OrganizerHistoryStore:
    global _STORE
    if database_path is not None:
        return OrganizerHistoryStore(database_path)
    if _STORE is None:
        _STORE = OrganizerHistoryStore()
    return _STORE


def record_organizer_transfer(**kwargs: Any) -> dict[str, object] | None:
    """Best-effort write used by organizer workers; never raises to callers."""

    try:
        return organizer_history_store().record(**kwargs)
    except Exception:
        LOGGER.exception("failed to record organizer transfer history")
        return None


def _safe_text(value: object, limit: int) -> str:
    return str(value or "").replace("\r", "").replace("\n", " ").strip()[:limit]


def _public(row: sqlite3.Row) -> dict[str, object]:
    return {
        "id": int(row["id"]),
        "title": str(row["title"] or ""),
        "code": str(row["code"] or ""),
        "channel": str(row["channel"] or ""),
        "info_hash": str(row["info_hash"] or ""),
        "job_id": str(row["job_id"] or ""),
        "source_path": str(row["source_path"] or ""),
        "target_path": str(row["target_path"] or ""),
        "transfer_mode": str(row["transfer_mode"] or ""),
        "size_bytes": int(row["size_bytes"] or 0),
        "status": str(row["status"] or ""),
        "error": str(row["error"] or ""),
        "rule_id": str(row["rule_id"] or ""),
        "created_at": float(row["created_at"] or 0),
    }


__all__ = [
    "CHANNELS",
    "OrganizerHistoryError",
    "OrganizerHistoryStore",
    "STATUSES",
    "organizer_history_store",
    "record_organizer_transfer",
]
