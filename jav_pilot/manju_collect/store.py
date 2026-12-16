"""SQLite store for manju collect titles and jobs."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any

from ..config.content_types import CONTENT_TYPE_SET, normalize_content_type
from ..config.paths import default_database_path, runtime_data_dir
from ..translation.chinese import to_simplified
from .sites import ALL_COLLECT_CHANNELS, SIMPLIFY_TEXT_SITE_IDS

JOB_MODES = frozenset({"list", "detail"})
JOB_STATUSES = frozenset({"pending", "running", "paused", "completed", "failed", "cancelled"})
CHANNELS = ALL_COLLECT_CHANNELS
DEFAULT_CONTENT_TYPE = "tv"
DEFAULT_LIMIT = 50
MAX_TEXT = 500
_LOCK = threading.Lock()
_STORE: ManjuCollectStore | None = None


class ManjuCollectError(ValueError):
    pass


class ManjuCollectStore:
    def __init__(self, database_path: Path | None = None) -> None:
        self.path = Path(
            database_path or default_database_path("manju_collect.sqlite3")
        )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.covers_dir = runtime_data_dir() / "manju_covers"
        self.covers_dir.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS manju_titles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    site_id TEXT NOT NULL,
                    content_type TEXT NOT NULL DEFAULT 'tv',
                    content_kind TEXT NOT NULL,
                    external_id TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '',
                    cover_url TEXT NOT NULL DEFAULT '',
                    cover_local_path TEXT NOT NULL DEFAULT '',
                    score TEXT NOT NULL DEFAULT '',
                    episode_text TEXT NOT NULL DEFAULT '',
                    views TEXT NOT NULL DEFAULT '',
                    tags TEXT NOT NULL DEFAULT '[]',
                    detail_url TEXT NOT NULL DEFAULT '',
                    description TEXT NOT NULL DEFAULT '',
                    list_payload TEXT NOT NULL DEFAULT '{}',
                    detail_payload TEXT NOT NULL DEFAULT '{}',
                    collected_at REAL NOT NULL DEFAULT 0,
                    detail_collected_at REAL NOT NULL DEFAULT 0,
                    UNIQUE(site_id, content_kind, external_id)
                );
                CREATE INDEX IF NOT EXISTS manju_titles_site_kind
                    ON manju_titles(site_id, content_kind, collected_at DESC);
                CREATE INDEX IF NOT EXISTS manju_titles_title
                    ON manju_titles(title);
                CREATE TABLE IF NOT EXISTS manju_collect_jobs (
                    id TEXT PRIMARY KEY,
                    site_id TEXT NOT NULL,
                    content_type TEXT NOT NULL DEFAULT 'tv',
                    mode TEXT NOT NULL,
                    channels TEXT NOT NULL,
                    interval_min REAL NOT NULL DEFAULT 1,
                    interval_max REAL NOT NULL DEFAULT 3,
                    pause_every INTEGER NOT NULL DEFAULT 0,
                    pause_seconds REAL NOT NULL DEFAULT 0,
                    save_images INTEGER NOT NULL DEFAULT 0,
                    force_detail INTEGER NOT NULL DEFAULT 0,
                    max_pages INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL,
                    progress_done INTEGER NOT NULL DEFAULT 0,
                    progress_total INTEGER NOT NULL DEFAULT 0,
                    progress_message TEXT NOT NULL DEFAULT '',
                    error TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS manju_collect_jobs_created
                    ON manju_collect_jobs(created_at DESC);
                """
            )
            # Old DBs lack content_type; add columns before indexes that reference them.
            _ensure_column(connection, "manju_titles", "content_type", "TEXT NOT NULL DEFAULT 'tv'")
            _ensure_column(
                connection, "manju_collect_jobs", "content_type", "TEXT NOT NULL DEFAULT 'tv'"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS manju_titles_content_type "
                "ON manju_titles(content_type, collected_at DESC)"
            )
            connection.commit()

    def create_job(
        self,
        *,
        site_id: str,
        mode: str,
        channels: list[str],
        content_type: str = DEFAULT_CONTENT_TYPE,
        interval_min: float = 1.0,
        interval_max: float = 3.0,
        pause_every: int = 0,
        pause_seconds: float = 30.0,
        save_images: bool = False,
        force_detail: bool = False,
        max_pages: int = 0,
    ) -> dict[str, object]:
        clean_mode = str(mode or "").strip().lower()
        if clean_mode not in JOB_MODES:
            raise ManjuCollectError("collect mode must be list or detail")
        clean_site = _safe_text(site_id, 64)
        if not clean_site:
            raise ManjuCollectError("collect site_id is required")
        clean_type = normalize_content_type(content_type, default=DEFAULT_CONTENT_TYPE)
        if clean_type not in CONTENT_TYPE_SET:
            raise ManjuCollectError("content_type must be jav, domestic, or tv")
        clean_channels = [
            item for item in (_safe_text(value, 32).lower() for value in channels) if item
        ]
        if not clean_channels or any(item not in CHANNELS for item in clean_channels):
            raise ManjuCollectError(
                "collect channels must match the selected site list paths"
            )
        low = max(0.0, float(interval_min))
        high = max(low, float(interval_max))
        every = max(0, int(pause_every))
        pause = max(0.0, float(pause_seconds))
        pages = max(0, int(max_pages))
        now = time.time()
        job_id = uuid.uuid4().hex
        with _LOCK, closing(self._connect()) as connection:
            connection.execute(
                "INSERT INTO manju_collect_jobs ("
                "id, site_id, content_type, mode, channels, interval_min, interval_max, "
                "pause_every, pause_seconds, save_images, force_detail, max_pages, "
                "status, progress_done, progress_total, progress_message, error, "
                "created_at, updated_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, '', '', ?, ?)",
                (
                    job_id,
                    clean_site,
                    clean_type,
                    clean_mode,
                    json.dumps(clean_channels, ensure_ascii=False),
                    low,
                    high,
                    every,
                    pause,
                    1 if save_images else 0,
                    1 if force_detail else 0,
                    pages,
                    "pending",
                    now,
                    now,
                ),
            )
            connection.commit()
        return self.get_job(job_id)

    def get_job(self, job_id: str) -> dict[str, object]:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM manju_collect_jobs WHERE id = ?",
                (_safe_text(job_id, 64),),
            ).fetchone()
        if row is None:
            raise ManjuCollectError("collect job was not found")
        return _job_row(row)

    def list_jobs(self, *, limit: int = 30, offset: int = 0) -> dict[str, object]:
        bound = max(1, min(200, int(limit)))
        skip = max(0, int(offset))
        with closing(self._connect()) as connection:
            total = int(
                connection.execute("SELECT COUNT(*) FROM manju_collect_jobs").fetchone()[0]
            )
            rows = connection.execute(
                "SELECT * FROM manju_collect_jobs "
                "ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (bound, skip),
            ).fetchall()
        return {
            "total": total,
            "limit": bound,
            "offset": skip,
            "items": [_job_row(row) for row in rows],
        }

    def update_job(
        self,
        job_id: str,
        *,
        status: str | None = None,
        progress_done: int | None = None,
        progress_total: int | None = None,
        progress_message: str | None = None,
        error: str | None = None,
    ) -> dict[str, object]:
        fields: list[str] = []
        values: list[object] = []
        if status is not None:
            clean = str(status).strip().lower()
            if clean not in JOB_STATUSES:
                raise ManjuCollectError("collect job status is invalid")
            fields.append("status = ?")
            values.append(clean)
        if progress_done is not None:
            fields.append("progress_done = ?")
            values.append(max(0, int(progress_done)))
        if progress_total is not None:
            fields.append("progress_total = ?")
            values.append(max(0, int(progress_total)))
        if progress_message is not None:
            fields.append("progress_message = ?")
            values.append(_safe_text(progress_message, MAX_TEXT))
        if error is not None:
            fields.append("error = ?")
            values.append(_safe_text(error, 400))
        if not fields:
            return self.get_job(job_id)
        fields.append("updated_at = ?")
        values.append(time.time())
        values.append(_safe_text(job_id, 64))
        with _LOCK, closing(self._connect()) as connection:
            cursor = connection.execute(
                f"UPDATE manju_collect_jobs SET {', '.join(fields)} WHERE id = ?",
                tuple(values),
            )
            if cursor.rowcount <= 0:
                raise ManjuCollectError("collect job was not found")
            connection.commit()
        return self.get_job(job_id)

    def update_job_settings(
        self,
        job_id: str,
        *,
        content_type: str | None = None,
        channels: list[str] | None = None,
        interval_min: float | None = None,
        interval_max: float | None = None,
        pause_every: int | None = None,
        pause_seconds: float | None = None,
        save_images: bool | None = None,
        force_detail: bool | None = None,
        max_pages: int | None = None,
    ) -> dict[str, object]:
        job = self.get_job(job_id)
        if job["status"] == "running":
            raise ManjuCollectError("运行中的任务请先暂停再编辑")
        fields: list[str] = []
        values: list[object] = []
        if content_type is not None:
            clean_type = normalize_content_type(content_type, default=DEFAULT_CONTENT_TYPE)
            if clean_type not in CONTENT_TYPE_SET:
                raise ManjuCollectError("content_type must be jav, domestic, or tv")
            fields.append("content_type = ?")
            values.append(clean_type)
        if channels is not None:
            clean_channels = [
                item
                for item in (_safe_text(value, 32).lower() for value in channels)
                if item
            ]
            if not clean_channels or any(item not in CHANNELS for item in clean_channels):
                raise ManjuCollectError(
                    "collect channels must match the selected site list paths"
                )
            fields.append("channels = ?")
            values.append(json.dumps(clean_channels, ensure_ascii=False))
        if interval_min is not None or interval_max is not None:
            low = max(0.0, float(interval_min if interval_min is not None else job["interval_min"]))
            high = max(
                low, float(interval_max if interval_max is not None else job["interval_max"])
            )
            fields.extend(["interval_min = ?", "interval_max = ?"])
            values.extend([low, high])
        if pause_every is not None:
            fields.append("pause_every = ?")
            values.append(max(0, int(pause_every)))
        if pause_seconds is not None:
            fields.append("pause_seconds = ?")
            values.append(max(0.0, float(pause_seconds)))
        if save_images is not None:
            fields.append("save_images = ?")
            values.append(1 if save_images else 0)
        if force_detail is not None:
            fields.append("force_detail = ?")
            values.append(1 if force_detail else 0)
        if max_pages is not None:
            fields.append("max_pages = ?")
            values.append(max(0, int(max_pages)))
        if not fields:
            return job
        fields.append("updated_at = ?")
        values.append(time.time())
        values.append(_safe_text(job_id, 64))
        with _LOCK, closing(self._connect()) as connection:
            cursor = connection.execute(
                f"UPDATE manju_collect_jobs SET {', '.join(fields)} WHERE id = ?",
                tuple(values),
            )
            if cursor.rowcount <= 0:
                raise ManjuCollectError("collect job was not found")
            connection.commit()
        return self.get_job(job_id)

    def delete_job(self, job_id: str) -> None:
        with _LOCK, closing(self._connect()) as connection:
            cursor = connection.execute(
                "DELETE FROM manju_collect_jobs WHERE id = ?",
                (_safe_text(job_id, 64),),
            )
            if cursor.rowcount <= 0:
                raise ManjuCollectError("collect job was not found")
            connection.commit()

    def upsert_title(
        self,
        *,
        site_id: str,
        content_kind: str,
        external_id: str,
        content_type: str = DEFAULT_CONTENT_TYPE,
        title: str = "",
        cover_url: str = "",
        cover_local_path: str = "",
        score: str = "",
        episode_text: str = "",
        views: str = "",
        tags: list[str] | tuple[str, ...] | None = None,
        detail_url: str = "",
        description: str = "",
        list_payload: dict[str, Any] | None = None,
        detail_payload: dict[str, Any] | None = None,
        mark_detail: bool = False,
    ) -> dict[str, object]:
        kind = str(content_kind or "").strip().lower()
        if kind not in CHANNELS:
            raise ManjuCollectError("content_kind is not a supported collect channel")
        clean_type = normalize_content_type(content_type, default=DEFAULT_CONTENT_TYPE)
        eid = _safe_text(external_id, 64)
        sid = _safe_text(site_id, 64)
        if not eid or not sid:
            raise ManjuCollectError("site_id and external_id are required")
        now = time.time()
        tag_json = json.dumps(list(tags or []), ensure_ascii=False)
        list_json = json.dumps(list_payload or {}, ensure_ascii=False)
        detail_json = json.dumps(detail_payload or {}, ensure_ascii=False)
        with _LOCK, closing(self._connect()) as connection:
            connection.execute(
                "INSERT INTO manju_titles ("
                "site_id, content_type, content_kind, external_id, title, cover_url, "
                "cover_local_path, score, episode_text, views, tags, detail_url, description, "
                "list_payload, detail_payload, collected_at, detail_collected_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(site_id, content_kind, external_id) DO UPDATE SET "
                "content_type = CASE WHEN excluded.content_type != '' "
                "THEN excluded.content_type ELSE manju_titles.content_type END, "
                "title = CASE WHEN excluded.title != '' THEN excluded.title ELSE manju_titles.title END, "
                "cover_url = CASE WHEN excluded.cover_url != '' THEN excluded.cover_url ELSE manju_titles.cover_url END, "
                "cover_local_path = CASE WHEN excluded.cover_local_path != '' "
                "THEN excluded.cover_local_path ELSE manju_titles.cover_local_path END, "
                "score = CASE WHEN excluded.score != '' THEN excluded.score ELSE manju_titles.score END, "
                "episode_text = CASE WHEN excluded.episode_text != '' "
                "THEN excluded.episode_text ELSE manju_titles.episode_text END, "
                "views = CASE WHEN excluded.views != '' THEN excluded.views ELSE manju_titles.views END, "
                "tags = CASE WHEN excluded.tags != '[]' THEN excluded.tags ELSE manju_titles.tags END, "
                "detail_url = CASE WHEN excluded.detail_url != '' "
                "THEN excluded.detail_url ELSE manju_titles.detail_url END, "
                # Detail scrape is authoritative for plot (including clearing junk).
                "description = CASE WHEN ? THEN excluded.description "
                "WHEN excluded.description != '' "
                "THEN excluded.description ELSE manju_titles.description END, "
                "list_payload = CASE WHEN excluded.list_payload != '{}' "
                "THEN excluded.list_payload ELSE manju_titles.list_payload END, "
                "detail_payload = CASE WHEN excluded.detail_payload != '{}' "
                "THEN excluded.detail_payload ELSE manju_titles.detail_payload END, "
                "collected_at = excluded.collected_at, "
                "detail_collected_at = CASE WHEN ? THEN excluded.detail_collected_at "
                "ELSE manju_titles.detail_collected_at END",
                (
                    sid,
                    clean_type,
                    kind,
                    eid,
                    _safe_text(title, 200),
                    _safe_text(cover_url, 1000),
                    _safe_text(cover_local_path, 500),
                    _safe_text(score, 40),
                    _safe_text(episode_text, 80),
                    _safe_text(views, 40),
                    tag_json,
                    _safe_text(detail_url, 500),
                    _safe_text(description, 4000),
                    list_json,
                    detail_json,
                    now,
                    now if mark_detail else 0.0,
                    1 if mark_detail else 0,
                    1 if mark_detail else 0,
                ),
            )
            connection.commit()
            row = connection.execute(
                "SELECT * FROM manju_titles "
                "WHERE site_id = ? AND content_kind = ? AND external_id = ?",
                (sid, kind, eid),
            ).fetchone()
        assert row is not None
        return _title_row(row)

    def get_title(self, title_id: int) -> dict[str, object]:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM manju_titles WHERE id = ?",
                (int(title_id),),
            ).fetchone()
        if row is None:
            raise ManjuCollectError("collect title was not found")
        return _title_row(row)

    def resolve_cover_path(self, title_id: int) -> Path:
        title = self.get_title(title_id)
        raw = str(title.get("cover_local_path") or "").strip()
        if not raw:
            raise ManjuCollectError("local cover is not available")
        path = Path(raw).expanduser().resolve()
        root = self.covers_dir.resolve()
        try:
            path.relative_to(root)
        except ValueError as exc:
            raise ManjuCollectError("local cover path is invalid") from exc
        if not path.is_file():
            raise ManjuCollectError("local cover file is missing")
        return path

    def delete_titles(
        self,
        *,
        site_id: str,
        channels: list[str] | None = None,
    ) -> dict[str, object]:
        """Delete collected titles for a site, optionally limited to channels.

        Also removes local cover files recorded on those rows when they still
        live under ``covers_dir``.
        """
        sid = _safe_text(site_id, 64)
        if not sid:
            raise ManjuCollectError("collect site_id is required")
        kinds: list[str] = []
        if channels is not None:
            kinds = [
                item
                for item in (_safe_text(value, 32).lower() for value in channels)
                if item
            ]
            if any(item not in CHANNELS for item in kinds):
                raise ManjuCollectError(
                    "content_kind is not a supported collect channel"
                )
        clauses = ["site_id = ?"]
        values: list[object] = [sid]
        if kinds:
            placeholders = ",".join("?" for _ in kinds)
            clauses.append(f"content_kind IN ({placeholders})")
            values.extend(kinds)
        where = " AND ".join(clauses)
        cover_paths: list[str] = []
        with _LOCK, closing(self._connect()) as connection:
            rows = connection.execute(
                f"SELECT id, cover_local_path FROM manju_titles WHERE {where}",
                tuple(values),
            ).fetchall()
            cover_paths = [
                str(row["cover_local_path"] or "").strip()
                for row in rows
                if str(row["cover_local_path"] or "").strip()
            ]
            deleted = int(
                connection.execute(
                    f"DELETE FROM manju_titles WHERE {where}",
                    tuple(values),
                ).rowcount
            )
            connection.commit()
        removed_covers = 0
        root = self.covers_dir.resolve()
        for raw in cover_paths:
            try:
                path = Path(raw).expanduser().resolve()
                path.relative_to(root)
            except (OSError, ValueError):
                continue
            try:
                if path.is_file():
                    path.unlink()
                    removed_covers += 1
            except OSError:
                continue
        return {
            "site_id": sid,
            "channels": kinds,
            "deleted": deleted,
            "removed_covers": removed_covers,
        }

    def forum98_matches(self, query: str, *, limit: int, offset: int) -> list[dict]:
        terms = query.lower().replace("-", "").replace("_", "").split()
        if not terms:
            return []
        conditions = " AND ".join(
            "instr(replace(replace(lower(title), '-', ''), '_', ''), ?) > 0" for _ in terms[:16]
        )
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT * FROM manju_titles WHERE site_id = '98tang' "
                "AND content_kind IN ('cn-original', 'asia-uncensored') "
                f"AND {conditions} ORDER BY collected_at DESC, id DESC LIMIT ? OFFSET ?",
                (*terms[:16], limit, offset),
            ).fetchall()
        return [_title_row(row) for row in rows]

    def list_titles(
        self,
        *,
        site_id: str = "",
        content_type: str = "",
        content_kind: str = "",
        title: str = "",
        missing_detail: bool = False,
        limit: int = DEFAULT_LIMIT,
        offset: int = 0,
    ) -> dict[str, object]:
        bound = max(1, min(200, int(limit)))
        skip = max(0, int(offset))
        clauses: list[str] = []
        values: list[object] = []
        if site_id:
            clauses.append("site_id = ?")
            values.append(_safe_text(site_id, 64))
        if content_type:
            clean_type = str(content_type or "").strip().lower()
            if clean_type not in CONTENT_TYPE_SET:
                raise ManjuCollectError("content_type must be jav, domestic, or tv")
            clauses.append("content_type = ?")
            values.append(clean_type)
        if content_kind:
            kind = _safe_text(content_kind, 32).lower()
            if kind not in CHANNELS:
                raise ManjuCollectError("content_kind is not a supported collect channel")
            clauses.append("content_kind = ?")
            values.append(kind)
        title_query = _safe_text(title, 200)
        if title_query:
            # Exact title match for resource-library → /meta reopen.
            clauses.append("title = ?")
            values.append(title_query)
        if missing_detail:
            clauses.append("detail_collected_at <= 0")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with closing(self._connect()) as connection:
            total = int(
                connection.execute(
                    f"SELECT COUNT(*) FROM manju_titles {where}", tuple(values)
                ).fetchone()[0]
            )
            rows = connection.execute(
                f"SELECT * FROM manju_titles {where} "
                "ORDER BY collected_at DESC, id DESC LIMIT ? OFFSET ?",
                (*values, bound, skip),
            ).fetchall()
        return {
            "total": total,
            "limit": bound,
            "offset": skip,
            "items": [_title_row(row) for row in rows],
        }

    def titles_for_detail(
        self,
        *,
        site_id: str,
        channels: list[str],
        content_type: str = "",
        force: bool = False,
        limit: int = 5000,
    ) -> list[dict[str, object]]:
        kinds = [item for item in channels if item in CHANNELS]
        if not kinds:
            return []
        placeholders = ",".join("?" for _ in kinds)
        clause = "" if force else "AND detail_collected_at <= 0"
        values: list[object] = [_safe_text(site_id, 64), *kinds]
        type_clause = ""
        if content_type:
            clean_type = str(content_type or "").strip().lower()
            if clean_type in CONTENT_TYPE_SET:
                type_clause = "AND content_type = ?"
                values.append(clean_type)
        values.append(max(1, min(20000, int(limit))))
        with closing(self._connect()) as connection:
            rows = connection.execute(
                f"SELECT * FROM manju_titles "
                f"WHERE site_id = ? AND content_kind IN ({placeholders}) "
                f"{type_clause} {clause} "
                "ORDER BY collected_at DESC LIMIT ?",
                tuple(values),
            ).fetchall()
        return [_title_row(row) for row in rows]

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30.0, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=NORMAL")
        return connection


def manju_collect_store(database_path: Path | None = None) -> ManjuCollectStore:
    global _STORE
    if database_path is not None:
        return ManjuCollectStore(database_path)
    with _LOCK:
        if _STORE is None:
            _STORE = ManjuCollectStore()
        return _STORE


def _safe_text(value: object, limit: int) -> str:
    return str(value or "").replace("\r", "").strip()[:limit]


def _ensure_column(
    connection: sqlite3.Connection, table: str, column: str, definition: str
) -> None:
    existing = {
        str(row[1])
        for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
    }
    if column in existing:
        return
    connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def _job_row(row: sqlite3.Row) -> dict[str, object]:
    channels = []
    try:
        raw = json.loads(str(row["channels"] or "[]"))
        if isinstance(raw, list):
            channels = [str(item) for item in raw]
    except json.JSONDecodeError:
        channels = []
    keys = set(row.keys())
    return {
        "id": row["id"],
        "site_id": row["site_id"],
        "content_type": normalize_content_type(
            row["content_type"] if "content_type" in keys else DEFAULT_CONTENT_TYPE,
            default=DEFAULT_CONTENT_TYPE,
        ),
        "mode": row["mode"],
        "channels": channels,
        "interval_min": float(row["interval_min"]),
        "interval_max": float(row["interval_max"]),
        "pause_every": int(row["pause_every"]),
        "pause_seconds": float(row["pause_seconds"]),
        "save_images": bool(row["save_images"]),
        "force_detail": bool(row["force_detail"]),
        "max_pages": int(row["max_pages"]),
        "status": row["status"],
        "progress_done": int(row["progress_done"]),
        "progress_total": int(row["progress_total"]),
        "progress_message": row["progress_message"],
        "error": row["error"],
        "created_at": float(row["created_at"]),
        "updated_at": float(row["updated_at"]),
    }


def _title_row(row: sqlite3.Row) -> dict[str, object]:
    try:
        tags = json.loads(str(row["tags"] or "[]"))
    except json.JSONDecodeError:
        tags = []
    if not isinstance(tags, list):
        tags = []
    keys = set(row.keys())
    site_id = str(row["site_id"] or "")
    title = str(row["title"] or "")
    episode_text = str(row["episode_text"] or "")
    description = str(row["description"] or "")
    tag_list = [str(item) for item in tags]
    episodes: list[dict[str, object]] = []
    episode_count = 0
    try:
        detail_payload = json.loads(str(row["detail_payload"] or "{}"))
    except json.JSONDecodeError:
        detail_payload = {}
    if isinstance(detail_payload, dict):
        raw_episodes = detail_payload.get("episodes")
        if isinstance(raw_episodes, list):
            for item in raw_episodes[:120]:
                if not isinstance(item, dict):
                    continue
                try:
                    ep_num = int(item.get("ep") or 0)
                except (TypeError, ValueError):
                    continue
                if ep_num < 1:
                    continue
                ep_title = str(item.get("title") or f"第{ep_num}集").strip()[:200]
                entry: dict[str, object] = {"ep": ep_num, "title": ep_title}
                try:
                    duration = int(item.get("duration") or 0)
                except (TypeError, ValueError):
                    duration = 0
                if duration > 0:
                    entry["duration"] = duration
                episodes.append(entry)
        try:
            episode_count = int(detail_payload.get("episode_count") or len(episodes))
        except (TypeError, ValueError):
            episode_count = len(episodes)
    if not episode_count:
        episode_count = len(episodes)
    # Legacy Traditional rows still convert on read for JAVDAY collect.
    if site_id in SIMPLIFY_TEXT_SITE_IDS:
        title = to_simplified(title)
        episode_text = to_simplified(episode_text)
        description = to_simplified(description)
        tag_list = [to_simplified(item) for item in tag_list]
        episodes = [
            {**item, "title": to_simplified(str(item.get("title") or ""))}
            for item in episodes
        ]
    magnets = []
    forum_torrent_meta = {}
    if site_id == "98tang":
        from .forum98 import extract_magnets, torrent_display_metadata

        saved = detail_payload.get("magnets") if isinstance(detail_payload, dict) else None
        magnets = saved if isinstance(saved, list) else extract_magnets(description)
        stored = detail_payload.get("forum_torrent_meta") if isinstance(detail_payload, dict) else None
        # Older records have the first-post text but no stored attachment labels.
        forum_torrent_meta = (
            stored if isinstance(stored, dict) else torrent_display_metadata(magnets, (), description)
        )
    return {
        "id": int(row["id"]),
        "site_id": site_id,
        "content_type": normalize_content_type(
            row["content_type"] if "content_type" in keys else DEFAULT_CONTENT_TYPE,
            default=DEFAULT_CONTENT_TYPE,
        ),
        "content_kind": row["content_kind"],
        "external_id": row["external_id"],
        "title": title,
        "cover_url": row["cover_url"],
        "cover_local_path": row["cover_local_path"],
        "score": row["score"],
        "episode_text": episode_text,
        "episode_count": episode_count,
        "episodes": episodes,
        "magnets": magnets,
        **({"forum_torrent_meta": forum_torrent_meta} if site_id == "98tang" else {}),
        "views": row["views"],
        "tags": tag_list,
        "detail_url": row["detail_url"],
        "description": description,
        "collected_at": float(row["collected_at"]),
        "detail_collected_at": float(row["detail_collected_at"]),
    }


__all__ = [
    "CHANNELS",
    "DEFAULT_CONTENT_TYPE",
    "JOB_MODES",
    "JOB_STATUSES",
    "ManjuCollectError",
    "ManjuCollectStore",
    "manju_collect_store",
]
