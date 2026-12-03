from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import unicodedata
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import Callable, Iterator, Mapping, Sequence

from ..config.app_config import AppConfig
from ..config.content_types import (
    CONTENT_TYPE_LABELS,
    DEFAULT_CONTENT_TYPE,
    normalize_content_type,
)
from ..library.archive import plan_archive_layout
from ..library.filesystem import indexable_name
from ..core.catalog_code import canonical_catalog_code, normalize_catalog_code
from ..torrent.qbittorrent import DownloaderError, QbittorrentClient
from .images import MetadataArtworkSelection, select_metadata_artwork
from .publish import (
    Artwork,
    MetadataMigrationError,
    MetadataPublishConflict,
    MetadataPublishError,
    VIDEO_SUFFIXES,
    inspect_movie_nfo_title,
    inspect_movie_metadata_assets,
    migrate_movie_nfo_title,
    publish_movie_metadata,
    safe_relative_media_path,
)
from .sources import (
    MediaMetadata,
    MediaMetadataNotFound,
    MediaMetadataSourceError,
    resolve_media_metadata,
)
from .store import (
    CANCELLED_ERROR,
    PAUSED_ERROR,
    MediaMetadataConflictError,
    MediaMetadataNotFoundError,
    MediaMetadataStore,
    MediaMetadataStoreError,
)
from ..library.nfo import read_movie_nfo
from ..subtitles.sidecars import (
    is_generated_subtitle,
    is_subtitle_sidecar,
    renamed_sidecar,
    subtitle_sidecars,
)
from ..config.qb_paths import QbPathError, is_at_or_below, normalize_qb_path
from ..config.paths import (
    default_database_path,
    default_nfo_backup_path,
    resolved_media_library_path,
)
from ..web_download.errors import WebDownloadError
from ..web_download.variant import (
    DEFAULT_WEB_DOWNLOAD_VARIANT,
    MissavVariant,
    normalize_web_download_variant,
    web_download_variant_from_stem,
)


LOGGER = logging.getLogger(__name__)
DEFAULT_POLL_SECONDS = 2.0
DEFAULT_DESCRIPTION_TIMEOUT_SECONDS = 30.0
MEDIA_WAIT_MIN_SECONDS = 30.0
MEDIA_WAIT_JITTER_SECONDS = 30
QB_MISSING_GRACE_SECONDS = 60.0 * 60.0
WEB_PATH_MISSING_GRACE_SECONDS = 15.0 * 60.0
QB_TASK_MISSING_ERROR = "qBittorrent task was not found"
# Another file already holds the archive name, usually a second download of
# the same work. Renaming cannot succeed until someone removes one of them.
ARCHIVE_TARGET_EXISTS_ERROR = "archive target already exists"
MAX_SCAN_ENUM_ENTRIES = 100_000
MAX_SCAN_CANDIDATES = 10_000
MAX_SCAN_DEPTH = 8
MAX_ATTEMPTS = 10
SEARCH_CARD_DETAIL = "search_card"
# Retry delays grow from one minute to one day (about 3.5 days in total), so a
# source outage such as a JavDB challenge or a work that is listed a few days
# after release is retried instead of failing within minutes.
RETRY_BASE_SECONDS = 60.0
RETRY_MAX_SECONDS = 86_400.0
NFO_MIGRATION_PREVIEW_SECONDS = 10.0 * 60.0
_DESCRIPTION_OUTPUT_BYTES = 64 * 1024
_SAFE_ERROR_RE = re.compile(r"(?:https?|wss?|ftp)://\S+", flags=re.IGNORECASE)
_SCAN_LAYOUT_NAME_RE = re.compile(
    r"^(?:CD|DISC|DISK|PART|PT|VOL|VOLUME|SEASON)[-._ ]?\d{1,3}$",
    flags=re.IGNORECASE,
)
_SCAN_CODE_RE = re.compile(
    r"(?<![A-Z0-9])(?:"
    r"FC2PPV\d{2,9}"
    r"|"
    r"[A-Z0-9]{2,16}(?:[-._ ][A-Z0-9]{2,10})*[-._ ]\d{2,9}"
    r"|[A-Z]{2,12}\d{2,8}"
    r")(?![A-Z0-9])",
    flags=re.IGNORECASE,
)


class MediaMetadataError(RuntimeError):
    pass


class MediaMetadataDisabledError(MediaMetadataError):
    pass


class MediaMetadataUnavailableError(MediaMetadataError):
    pass


class _ArchiveTargetExists(MetadataPublishConflict):
    pass


class _JobInterrupted(MediaMetadataError):
    def __init__(self, action: str) -> None:
        self.action = action
        super().__init__(f"metadata job {action}")


class _MediaNotReady(MediaMetadataError):
    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__("media file is not ready")


class _ProcessTrail:
    """Persist the live scrape/publish trail for the metadata UI."""

    def __init__(
        self,
        manager: "MediaMetadataManager",
        job_id: str,
        *,
        initial: Sequence[Mapping[str, object]] | None = None,
    ) -> None:
        self._manager = manager
        self._store = manager.store
        self._job_id = job_id
        self._clock = manager._clock
        self.steps: list[dict[str, object]] = [
            dict(step) for step in (initial or ())
        ]
        self._counter = len(self.steps)
        self._publish()

    def stage(
        self,
        stage: str,
        *,
        status: str,
        detail: str | None = None,
    ) -> None:
        self._manager.raise_if_interrupted(self._job_id)
        self._upsert(
            {
                "kind": "stage",
                "stage": stage,
                "status": status,
                "detail": detail or "",
            }
        )

    def progress_event(self, event: dict[str, object]) -> None:
        self._manager.raise_if_interrupted(self._job_id)
        payload = dict(event)
        payload.setdefault("kind", "site" if payload.get("site_id") else "stage")
        self._upsert(payload)

    def finish(self) -> None:
        self._manager.clear_live_process(self._job_id)

    def _upsert(self, event: Mapping[str, object] | dict[str, object]) -> None:
        kind = str(event.get("kind") or "stage")
        stage = str(event.get("stage") or "")
        site_id = str(event.get("site_id") or "")
        action = str(event.get("action") or "")
        status = str(event.get("status") or "running")
        detail = str(event.get("detail") or "").strip()
        now = float(self._clock())
        match_index = None
        for index in range(len(self.steps) - 1, -1, -1):
            step = self.steps[index]
            if str(step.get("status")) != "running":
                continue
            if kind == "site":
                if (
                    str(step.get("kind")) == "site"
                    and str(step.get("site_id") or "") == site_id
                    and str(step.get("action") or "") == action
                ):
                    match_index = index
                    break
            elif (
                str(step.get("kind")) == "stage"
                and str(step.get("stage") or "") == stage
            ):
                match_index = index
                break
        if match_index is None and status == "running":
            for index in range(len(self.steps) - 1, -1, -1):
                step = self.steps[index]
                if str(step.get("status")) != "running":
                    continue
                # A new running step closes the previous open one as skipped.
                step["status"] = "skipped"
                step["at"] = now
                if not str(step.get("detail") or "").strip():
                    step["detail"] = "进入下一步"
                break
        if match_index is None:
            self._counter += 1
            step = {
                "id": f"step-{self._counter}",
                "kind": kind,
                "status": status,
                "at": now,
            }
            if stage:
                step["stage"] = stage
            if action:
                step["action"] = action
            if site_id:
                step["site_id"] = site_id
            site_name = str(event.get("site_name") or "").strip()
            if site_name:
                step["site_name"] = site_name
            if detail:
                step["detail"] = detail[:240]
            self.steps.append(step)
        else:
            step = self.steps[match_index]
            step["status"] = status
            step["at"] = now
            if detail:
                step["detail"] = detail[:240]
            site_name = str(event.get("site_name") or "").strip()
            if site_name:
                step["site_name"] = site_name
        self._publish()

    def _publish(self) -> None:
        snapshot = [dict(step) for step in self.steps]
        self._manager.set_live_process(self._job_id, snapshot)
        try:
            self._store.set_process(self._job_id, snapshot)
        except (MediaMetadataConflictError, MediaMetadataNotFoundError):
            return
        except MediaMetadataStoreError as exc:
            LOGGER.warning("metadata process persist failed: %s", exc)
            return
        except Exception:
            LOGGER.exception("unexpected metadata process persist failure")


_WAIT_QB_MISSING = "qb_missing"
_WAIT_QB_INCOMPLETE = "qb_incomplete"
_WAIT_QB_NOT_ARCHIVED = "qb_not_archived"
_WAIT_QB_FILES_PENDING = "qb_files_pending"
_WAIT_QB_UNAVAILABLE = "qb_unavailable"
_WAIT_WEB_PATH_MISSING = "web_path_missing"
_WAIT_KNOWN_PATH_MISSING = "known_path_missing"
_WAIT_LIBRARY_TIMEOUT = "library_timeout"
_RESOLVE_MEDIA_TIMEOUT_SECONDS = 20.0
_RESOLVE_HEARTBEAT_SECONDS = 2.0
_QB_RESOLVE_TIMEOUT_SECONDS = 8.0
_ARCHIVE_RELOCATION_DIRECTORY = "archive_relocations"
_ARCHIVE_RELOCATION_REVISION = 2
_READABLE_ARCHIVE_RELOCATION_REVISIONS = frozenset({1, 2})
_MAX_ARCHIVE_SUBTITLE_MOVES = 64
_MAX_ARCHIVE_RELOCATION_BYTES = 64 * 1024


@dataclass(frozen=True, slots=True)
class _ArchiveRelocationIntent:
    job_id: str
    kind: str
    download_key: str
    old_relative_path: str
    new_relative_path: str
    media_identity: tuple[int, int, int, int]
    nfo_identity: tuple[int, int, int, int]
    phase: str = "prepared"
    subtitle_moves: tuple[tuple[str, str, tuple[int, int, int, int]], ...] = ()


@dataclass(frozen=True, slots=True)
class MediaMetadataConfig:
    enabled: bool
    database_path: Path
    library_path: Path
    poll_seconds: float = DEFAULT_POLL_SECONDS
    max_attempts: int = MAX_ATTEMPTS
    backup_path: Path = field(default_factory=default_nfo_backup_path)

    @classmethod
    def from_env(cls) -> "MediaMetadataConfig":
        enabled = _env_bool("JAV_PILOT_MEDIA_METADATA_ENABLED", True)
        database_path = Path(
            os.environ.get("JAV_PILOT_MEDIA_METADATA_DATABASE_PATH", "").strip()
            or default_database_path("media_metadata.sqlite3")
        ).expanduser()
        backup_path = Path(
            os.environ.get("JAV_PILOT_MEDIA_METADATA_BACKUP_PATH", "").strip()
            or default_nfo_backup_path()
        ).expanduser()
        # Prefer explicit metadata env, then Settings「应用内媒体库路径」, then image defaults.
        library_path = Path(resolved_media_library_path()).expanduser()
        if (
            not database_path.is_absolute()
            or not library_path.is_absolute()
            or not backup_path.is_absolute()
        ):
            raise MediaMetadataUnavailableError("metadata paths must be absolute")
        poll_seconds = _bounded_float(
            os.environ.get("JAV_PILOT_MEDIA_METADATA_POLL_SECONDS", DEFAULT_POLL_SECONDS),
            minimum=0.2,
            maximum=60.0,
            default=DEFAULT_POLL_SECONDS,
        )
        return cls(
            enabled=enabled,
            database_path=database_path,
            library_path=library_path,
            poll_seconds=poll_seconds,
            backup_path=backup_path,
        )

    def public_dict(self) -> dict[str, object]:
        return {
            "enabled": self.enabled,
            "library_path": self.library_path.as_posix(),
        }


MetadataResolver = Callable[[str], MediaMetadata]
ArtworkSelector = Callable[..., MetadataArtworkSelection]
DescriptionResolver = Callable[..., str | None]
PublicationObserver = Callable[[str], None]
ArchiveRelocationObserver = Callable[[str, str, str, str], None]


class MediaMetadataManager:
    def __init__(
        self,
        config: MediaMetadataConfig | None = None,
        *,
        store: MediaMetadataStore | None = None,
        metadata_resolver: MetadataResolver | None = None,
        artwork_selector: ArtworkSelector | None = None,
        description_resolver: DescriptionResolver | None = None,
        on_published: PublicationObserver | None = None,
        on_archive_relocated: ArchiveRelocationObserver | None = None,
        qb_client_factory: Callable[[], QbittorrentClient] | None = None,
        clock: Callable[[], float] = time.time,
        start_worker: bool = True,
    ) -> None:
        self.config = config or MediaMetadataConfig.from_env()
        self.store = store or MediaMetadataStore(self.config.database_path)
        self._metadata_resolver = metadata_resolver
        self._artwork_selector = artwork_selector or select_metadata_artwork
        self._description_resolver = (
            description_resolver or discover_optional_description
        )
        self._on_published = on_published
        self._on_archive_relocated = on_archive_relocated
        self._qb_client_factory = qb_client_factory or (
            lambda: QbittorrentClient(AppConfig.from_env().qbittorrent)
        )
        self._clock = clock
        self._condition = threading.Condition(threading.RLock())
        self._lifecycle_lock = threading.RLock()
        self._nfo_migration_lock = threading.Lock()
        self._nfo_migration_previews: dict[str, dict[str, object]] = {}
        self._live_process: dict[str, list[dict[str, object]]] = {}
        self._live_process_lock = threading.Lock()
        self._job_controls: dict[str, str] = {}
        self._job_controls_lock = threading.Lock()
        self._stopping = False
        self._recover_archive_relocations()
        self.store.recover_running()
        self._worker = threading.Thread(
            target=self._dispatch,
            name="jav-media-metadata",
            daemon=True,
        )
        if start_worker:
            self._worker.start()

    def set_live_process(
        self,
        job_id: str,
        process: Sequence[Mapping[str, object]],
    ) -> None:
        with self._live_process_lock:
            self._live_process[job_id] = [dict(step) for step in process]

    def clear_live_process(self, job_id: str) -> None:
        with self._live_process_lock:
            self._live_process.pop(job_id, None)

    def live_process(self, job_id: str) -> list[dict[str, object]] | None:
        with self._live_process_lock:
            current = self._live_process.get(job_id)
            return None if current is None else [dict(step) for step in current]

    def request_pause(self, job_id: object) -> dict[str, object]:
        self._require_enabled()
        clean_id = str(job_id)
        with self._lifecycle_lock:
            job = self.store.get(clean_id)
            public = self._public_status(job)
            if public in {"completed", "failed", "cancelled", "paused"}:
                raise MediaMetadataConflictError("metadata job cannot be paused")
            if public == "running":
                with self._job_controls_lock:
                    self._job_controls[clean_id] = "pause"
                self.notify()
                return self._public_job(job)
            paused = self.store.set_paused(clean_id, from_running=False)
            self.notify()
            return self._public_job(paused)

    def request_resume(self, job_id: object) -> dict[str, object]:
        self._require_enabled()
        with self._lifecycle_lock:
            job = self.store.get(job_id)
            if self._public_status(job) != "paused":
                raise MediaMetadataConflictError("metadata job is not paused")
            resumed = self.store.clear_pause(job_id)
            self.notify()
            return self._public_job(resumed)

    def request_cancel(self, job_id: object) -> dict[str, object]:
        self._require_enabled()
        clean_id = str(job_id)
        with self._lifecycle_lock:
            job = self.store.get(clean_id)
            public = self._public_status(job)
            if public in {"completed", "cancelled"}:
                raise MediaMetadataConflictError("metadata job cannot be cancelled")
            if public == "running":
                with self._job_controls_lock:
                    self._job_controls[clean_id] = "cancel"
                self.notify()
                return self._public_job(job)
            cancelled = self.store.set_cancelled(clean_id, from_running=False)
            self.clear_live_process(clean_id)
            self.notify()
            return self._public_job(cancelled)

    def request_delete(self, job_id: object) -> dict[str, object]:
        """Remove a metadata task record (and its process trail) from history.

        Running jobs are force-deleted immediately so a hung locate-media step
        cannot trap the row; the worker is still signaled to abandon work.
        """

        self._require_enabled()
        clean_id = str(job_id)
        with self._lifecycle_lock:
            job = self.store.get(clean_id)
            was_running = self._public_status(job) == "running"
            if was_running:
                with self._job_controls_lock:
                    self._job_controls[clean_id] = "delete"
            deleted = self.store.delete_job(clean_id, force=was_running)
            self.clear_live_process(clean_id)
            if not was_running:
                with self._job_controls_lock:
                    self._job_controls.pop(clean_id, None)
            self.notify()
            return self._public_job(deleted)

    def raise_if_interrupted(self, job_id: str) -> None:
        with self._job_controls_lock:
            action = self._job_controls.pop(job_id, None)
        if action in {"pause", "cancel", "delete"}:
            raise _JobInterrupted(action)

    def _public_status(self, job: Mapping[str, object]) -> str:
        status = str(job.get("status") or "")
        error = str(job.get("error") or "")
        if status == "retry" and error == PAUSED_ERROR:
            return "paused"
        if status == "failed" and error == CANCELLED_ERROR:
            return "cancelled"
        return status


    def _primary_content_type(self) -> str:
        try:
            return normalize_content_type(
                AppConfig.from_env().qbittorrent.primary().kind
            )
        except Exception:
            return DEFAULT_CONTENT_TYPE

    def _content_type_for_library(
        self,
        *,
        library_id: object | None = None,
        category: object | None = None,
    ) -> str:
        try:
            config = AppConfig.from_env().qbittorrent
            if library_id or category:
                profile = config.library(
                    library_id=str(library_id) if library_id else None,
                    category=str(category) if category else None,
                )
                return normalize_content_type(profile.kind)
            return normalize_content_type(config.primary().kind)
        except Exception:
            return DEFAULT_CONTENT_TYPE

    def enqueue_qb(
        self,
        info_hash: str,
        code: object,
        *,
        library_id: object | None = None,
        category: object | None = None,
    ) -> dict[str, object]:
        self._require_enabled()
        content_type = self._content_type_for_library(
            library_id=library_id, category=category
        )
        with self._lifecycle_lock:
            job = self.store.enqueue(
                "qb", info_hash, code, content_type=content_type
            )
            if not job.get("relative_media_path") and str(job["status"]) != "completed":
                job = self.store.refresh_qb_registration(job["job_id"])
        self.notify()
        return self._public_job(job)

    def discard_qb(
        self,
        info_hashes: Sequence[str],
        *,
        delete_files: bool = False,
    ) -> int:
        self._require_enabled()
        with self._lifecycle_lock:
            return len(
                self.store.delete_incomplete_qb(
                    info_hashes,
                    include_bound=delete_files,
                )
            )

    def delete_qb(
        self,
        client: QbittorrentClient,
        info_hashes: Sequence[str],
        *,
        delete_files: bool = False,
    ) -> tuple[dict[str, object], int | None]:
        self._require_enabled()
        with self._lifecycle_lock:
            result = client.torrent_action(
                "delete",
                tuple(info_hashes),
                delete_files=delete_files,
            )
            try:
                removed = len(
                    self.store.delete_incomplete_qb(
                        info_hashes,
                        include_bound=delete_files,
                    )
                )
            except (MediaMetadataStoreError, OSError, sqlite3.Error):
                removed = None
        return result, removed

    def enqueue_web(
        self,
        job_id: str,
        code: object,
        relative_media_path: object | None = None,
        *,
        variant: object = DEFAULT_WEB_DOWNLOAD_VARIANT,
        library_id: object | None = None,
        content_type: object | None = None,
    ) -> dict[str, object]:
        self._require_enabled()
        resolved_type = (
            normalize_content_type(content_type)
            if content_type is not None
            else self._content_type_for_library(library_id=library_id)
        )
        job = self.store.enqueue(
            "web",
            job_id,
            code,
            relative_media_path,
            variant=variant,
            content_type=resolved_type,
        )
        self.notify()
        return self._public_job(job)

    def web_completed(self, job: dict[str, object]) -> None:
        try:
            if str(job.get("status") or "") != "completed":
                return
            output_path = safe_relative_media_path(job.get("output_path"))
            self.enqueue_web(
                str(job.get("job_id") or ""),
                job.get("code"),
                output_path,
                variant=job.get("variant", DEFAULT_WEB_DOWNLOAD_VARIANT),
            )
        except (MediaMetadataError, MediaMetadataStoreError, MetadataPublishError):
            LOGGER.warning("could not queue completed Web metadata")

    def reconcile_web(self, jobs: list[dict[str, object]]) -> None:
        for job in jobs:
            self.web_completed(job)

    def complete_all(self) -> dict[str, object]:
        """一键补全: queue every incomplete library item and retry stalled jobs.

        Manually created folders are included: any playable video is found by
        the library scan. Videos whose names carry no catalog code are only
        reported, because metadata cannot be looked up without one.
        """

        self._require_enabled()
        unidentified: list[str] = []
        queued = self.scan(unidentified=unidentified)
        queued_ids = {str(job["job_id"]) for job in queued}
        retried = 0
        skipped = 0
        for status in ("failed", "retry"):
            for job in self.store.list(500, status_filter=status):
                if str(job["job_id"]) in queued_ids:
                    continue
                if job.get("error") == ARCHIVE_TARGET_EXISTS_ERROR:
                    # Retrying cannot help until the duplicate file is gone;
                    # the task's own retry button stays available for that.
                    skipped += 1
                    continue
                try:
                    self.retry(job["job_id"])
                except (MediaMetadataConflictError, MediaMetadataUnavailableError):
                    skipped += 1
                    continue
                retried += 1
        self.notify()
        return {
            "queued": len(queued),
            "retried": retried,
            "skipped": skipped,
            "unidentified": len(unidentified),
            "unidentified_examples": unidentified[:10],
        }

    def scan(
        self,
        code: object | None = None,
        *,
        unidentified: list[str] | None = None,
        retry_existing: bool = True,
    ) -> list[dict[str, object]]:
        self._require_enabled()
        root = _regular_library_root(self.config.library_path)
        requested_key = canonical_catalog_code(code, max_length=40) if code else None
        if code is not None and requested_key is None:
            raise MediaMetadataError("invalid catalog code")
        queued: list[dict[str, object]] = []
        candidates = _collect_library_media_candidates(
            root,
            requested_key=requested_key,
            unidentified=unidentified,
        )

        matched_media = len(candidates)
        path_jobs = self.store.media_path_jobs()
        queued_candidates: list[tuple[str, str, str, MissavVariant | None]] = []
        for (entry_key, _, _), (
            _,
            relative,
            display_code,
            variant,
        ) in sorted(candidates.items()):
            media_file = root.joinpath(*PurePosixPath(relative).parts)
            try:
                plan = inspect_movie_metadata_assets(
                    library_root=root,
                    media_file=media_file,
                )
            except MetadataPublishError:
                plan = None
            if plan is not None and plan.complete:
                continue
            if (
                requested_key is None
                and plan is not None
                and not plan.needs_nfo
                and not plan.needs_portrait
                and any(
                    job["status"] == "completed"
                    for job in path_jobs.get(relative, ())
                )
            ):
                # The worker completes a work with one image when no source
                # has landscape art (FC2, many digital releases). Library-wide
                # passes accept that result instead of re-running the work
                # every time; a code-specific pass still retries it.
                continue
            queued_candidates.append((entry_key, relative, display_code, variant))

        for entry_key, relative, display_code, variant in queued_candidates:
            # A file renamed by an earlier pass keeps its job; keying a new
            # job by the new path would add a duplicate after every rename.
            existing = next(
                (
                    job
                    for job in path_jobs.get(relative, ())
                    if job["kind"] == "manual" and job["code_key"] == entry_key
                ),
                None,
            )
            if existing is not None:
                job = self.store.get(existing["job_id"])
            else:
                path_key = hashlib.sha256(relative.encode("utf-8")).hexdigest()[:24]
                job = self.store.enqueue(
                    "manual",
                    f"{entry_key}:{path_key}",
                    display_code,
                    relative,
                    variant=variant,
                    content_type=self._primary_content_type(),
                )
            if str(job["status"]) in {"completed", "failed", "retry"}:
                if not retry_existing:
                    # Automatic scans only add new media; they never restart
                    # a job that already ran, which would loop forever on a
                    # work no source can identify.
                    continue
                try:
                    job = self.store.retry(job["job_id"])
                except MediaMetadataConflictError:
                    pass
            queued.append(self._public_job(job))
        if requested_key and not matched_media:
            raise MediaMetadataNotFoundError(
                "no media file was found for this catalog code"
            )
        self.notify()
        return queued

    def preview_nfo_title_migration(
        self,
        code: object | None = None,
    ) -> dict[str, object]:
        self._require_enabled()
        root = _regular_library_root(self.config.library_path)
        requested_key = canonical_catalog_code(code, max_length=40) if code else None
        if code is not None and requested_key is None:
            raise MediaMetadataError("invalid catalog code")

        with self._nfo_migration_lock:
            candidates = _collect_library_media_candidates(
                root,
                requested_key=requested_key,
            )
            if requested_key and not candidates:
                raise MediaMetadataNotFoundError(
                    "no media file was found for this catalog code"
                )
            provenance_by_nfo = self.store.nfo_provenance_map()
            results: list[dict[str, object]] = []
            processable: list[dict[str, object]] = []
            for (entry_key, _, _), (_, relative, display_code, _variant) in sorted(
                candidates.items()
            ):
                media_file = root.joinpath(*PurePosixPath(relative).parts)
                nfo_name = media_file.with_suffix(".nfo").name
                provenance = provenance_by_nfo.get((entry_key, relative, nfo_name))
                base_result: dict[str, object] = {
                    "code": display_code,
                    "relative_media_path": relative,
                    "nfo_path": media_file.with_suffix(".nfo")
                    .relative_to(root)
                    .as_posix(),
                    "provenance": provenance,
                }
                if provenance is None:
                    results.append({**base_result, "status": "unverified"})
                    continue
                try:
                    inspected = inspect_movie_nfo_title(
                        library_root=root,
                        media_file=media_file,
                        code=display_code,
                    )
                except (MetadataPublishError, OSError):
                    results.append(
                        {
                            **base_result,
                            "status": "failed",
                            "error": "NFO inspection failed",
                        }
                    )
                    continue
                item = {
                    **base_result,
                    "nfo_path": inspected.nfo_path,
                    "status": inspected.status,
                }
                results.append(item)
                if inspected.status in {"ready", "current"} and inspected.sha256:
                    processable.append(
                        {
                            **base_result,
                            "expected_sha256": inspected.sha256,
                        }
                    )

            ready_count = sum(item["status"] == "ready" for item in results)
            current_count = sum(item["status"] == "current" for item in results)
            failed_count = sum(item["status"] == "failed" for item in results)
            skipped_count = len(results) - ready_count - current_count - failed_count
            preview_id: str | None = None
            self._nfo_migration_previews.clear()
            if ready_count:
                now = float(self._clock())
                preview_id = uuid.uuid4().hex
                self._nfo_migration_previews[preview_id] = {
                    "expires_at": now + NFO_MIGRATION_PREVIEW_SECONDS,
                    "scanned": len(results),
                    "processable": processable,
                    "fixed_results": [
                        item
                        for item in results
                        if item["status"] not in {"ready", "current"}
                    ],
                }

        return {
            "preview_id": preview_id,
            "scanned": len(results),
            "ready": ready_count,
            "current": current_count,
            "skipped": skipped_count,
            "failed": failed_count,
            "tracked_existing": sum(
                item["status"] == "ready"
                and item.get("provenance") == "tracked_existing"
                for item in results
            ),
            "results": results,
        }

    def migrate_nfo_titles(self, preview_id: object) -> dict[str, object]:
        self._require_enabled()
        clean_preview_id = str(preview_id or "").strip().lower()
        if not re.fullmatch(r"[a-f0-9]{32}", clean_preview_id):
            raise MediaMetadataError("invalid NFO migration preview")
        root = _regular_library_root(self.config.library_path)
        with self._nfo_migration_lock:
            now = float(self._clock())
            preview = self._nfo_migration_previews.pop(clean_preview_id, None)
            if preview is None or float(preview["expires_at"]) <= now:
                raise MediaMetadataConflictError(
                    "NFO migration preview expired; inspect the library again"
                )
            processable = [dict(item) for item in list(preview["processable"])]
            for item in processable:
                try:
                    relative = safe_relative_media_path(item["relative_media_path"])
                    media_file = root.joinpath(*PurePosixPath(relative).parts)
                    inspected = inspect_movie_nfo_title(
                        library_root=root,
                        media_file=media_file,
                        code=item["code"],
                    )
                except (MetadataPublishError, OSError) as exc:
                    raise MediaMetadataConflictError(
                        "NFO migration preview changed; inspect the library again"
                    ) from exc
                if inspected.sha256 != str(item["expected_sha256"]):
                    raise MediaMetadataConflictError(
                        "NFO migration preview changed; inspect the library again"
                    )
            run_id = (
                time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(now))
                + f"-{uuid.uuid4().hex[:8]}"
            )
            backup_run_path = self.config.backup_path / run_id
            results = [dict(item) for item in list(preview["fixed_results"])]
            for item in processable:
                relative = safe_relative_media_path(item["relative_media_path"])
                media_file = root.joinpath(*PurePosixPath(relative).parts)
                base_result = {
                    key: value
                    for key, value in item.items()
                    if key != "expected_sha256"
                }
                try:
                    migrated = migrate_movie_nfo_title(
                        library_root=root,
                        media_file=media_file,
                        code=item["code"],
                        backup_root=self.config.backup_path,
                        backup_run_id=run_id,
                        expected_sha256=str(item["expected_sha256"]),
                    )
                    migrated_result = {
                        **base_result,
                        "nfo_path": migrated.nfo_path,
                        "status": migrated.status,
                    }
                    if migrated.backup_path is not None:
                        migrated_result["backup_path"] = migrated.backup_path
                    results.append(migrated_result)
                except MetadataMigrationError as exc:
                    failed_result = {
                        **base_result,
                        "status": "failed",
                        "error": "NFO migration failed",
                    }
                    if exc.backup_path is not None:
                        failed_result["backup_path"] = exc.backup_path
                    results.append(failed_result)
                except (MetadataPublishError, OSError):
                    results.append(
                        {
                            **base_result,
                            "status": "failed",
                            "error": "NFO changed after preview or migration failed",
                        }
                    )

        migrated_count = sum(item["status"] == "migrated" for item in results)
        current_count = sum(item["status"] == "current" for item in results)
        failed_count = sum(item["status"] == "failed" for item in results)
        skipped_count = len(results) - migrated_count - current_count - failed_count
        has_backup = any(item.get("backup_path") for item in results)
        migrated_path = next(
            (
                str(item["relative_media_path"])
                for item in results
                if item["status"] == "migrated"
            ),
            None,
        )
        if migrated_path is not None:
            self._notify_published(migrated_path)
        return {
            "scanned": int(preview["scanned"]),
            "migrated": migrated_count,
            "current": current_count,
            "skipped": skipped_count,
            "failed": failed_count,
            "backup_path": backup_run_path.as_posix() if has_backup else None,
            "results": results,
        }

    def list(
        self,
        limit: int = 200,
        *,
        offset: int = 0,
        status_filter: str = "all",
        query: object | None = None,
    ) -> list[dict[str, object]]:
        return [
            self._public_job(job)
            for job in self.store.list(
                limit,
                offset=offset,
                status_filter=status_filter,
                query=query,
            )
        ]

    def count(
        self,
        *,
        status_filter: str = "all",
        query: object | None = None,
    ) -> int:
        return self.store.count(status_filter=status_filter, query=query)

    def summary(self) -> dict[str, int]:
        return self.store.summary()

    def retry(self, job_id: object) -> dict[str, object]:
        self._require_enabled()
        current = self.store.get(job_id)
        if (
            str(current["status"]) in {"completed", "failed", "retry"}
            and str(current["kind"]) == "qb"
            and not current.get("relative_media_path")
        ):
            try:
                snapshot = self._qb_client_factory().torrent_snapshot(
                    str(current["download_key"])
                )
            except DownloaderError as exc:
                raise MediaMetadataUnavailableError(
                    "qBittorrent is unavailable; metadata retry was not started"
                ) from exc
            if snapshot is None:
                raise MediaMetadataConflictError(
                    "qBittorrent task no longer exists; add the download again "
                    "before retrying metadata"
                )
        job = self.store.retry(job_id)
        self.notify()
        return self._public_job(job)

    def notify(self) -> None:
        with self._condition:
            self._condition.notify_all()

    def shutdown(self, *, timeout: float = 45.0) -> bool:
        with self._condition:
            self._stopping = True
            self._condition.notify_all()
        if self._worker.ident is not None:
            self._worker.join(timeout=max(0.0, timeout))
        return not self._worker.is_alive()

    def process_once(self) -> bool:
        job = self.store.claim_ready()
        if job is None:
            return False
        job_id = str(job["job_id"])
        try:
            self._process_job(job)
        except _JobInterrupted as interrupted:
            try:
                if interrupted.action == "pause":
                    self.store.set_paused(job_id, from_running=True)
                elif interrupted.action == "delete":
                    try:
                        self.store.set_cancelled(job_id, from_running=True)
                    except (MediaMetadataNotFoundError, MediaMetadataConflictError):
                        pass
                    self.store.delete_job(job_id)
                else:
                    self.store.set_cancelled(job_id, from_running=True)
            except (MediaMetadataNotFoundError, MediaMetadataConflictError):
                pass
        finally:
            self.clear_live_process(job_id)
        return True

    def _dispatch(self) -> None:
        while True:
            with self._condition:
                if self._stopping:
                    return
            try:
                if not self.process_once():
                    with self._condition:
                        if self._stopping:
                            return
                        self._condition.wait(timeout=self.config.poll_seconds)
            except (OSError, sqlite3.Error, MediaMetadataStoreError):
                with self._condition:
                    if self._stopping:
                        return
                    self._condition.wait(timeout=self.config.poll_seconds)
            except Exception:
                LOGGER.exception("unexpected media metadata worker failure")
                with self._condition:
                    if self._stopping:
                        return
                    self._condition.wait(timeout=self.config.poll_seconds)

    def _process_job(self, job: dict[str, object]) -> None:
        job_id = str(job["job_id"])
        initial = job.get("process") if isinstance(job.get("process"), list) else []
        trail = _ProcessTrail(self, job_id, initial=initial)  # type: ignore[arg-type]
        trail.stage(
            "attempt",
            status="ok",
            detail=f"开始第 {int(job.get('attempts') or 1)} 次补全",
        )
        try:
            # Keep disk/qB I/O outside the lifecycle lock so the UI can refresh
            # and pause/cancel still works while locating a large NAS path.
            trail.stage(
                "resolve_media",
                status="running",
                detail="正在确认媒体库中的视频文件",
            )
            try:
                media_file = self._resolve_media_file_bounded(job, trail)
            except _MediaNotReady as exc:
                trail.stage(
                    "resolve_media",
                    status="failed",
                    detail=_media_wait_detail(exc.reason),
                )
                with self._lifecycle_lock:
                    self._wait_for_media(job, exc)
                return
            root = _library_root_fast(self.config.library_path)
            resolved_relative = media_file.relative_to(root).as_posix()
            current_relative = job.get("relative_media_path")
            with self._lifecycle_lock:
                if current_relative and str(current_relative) != resolved_relative:
                    old_relative = safe_relative_media_path(current_relative)
                    observer_applied = False
                    try:
                        if self._on_archive_relocated is not None:
                            self._on_archive_relocated(
                                str(job["kind"]),
                                str(job["download_key"]),
                                old_relative,
                                resolved_relative,
                            )
                            observer_applied = True
                        job = self.store.relocate_media_path(
                            job_id,
                            old_relative,
                            resolved_relative,
                        )
                    except BaseException:
                        if observer_applied and self._on_archive_relocated is not None:
                            try:
                                self._on_archive_relocated(
                                    str(job["kind"]),
                                    str(job["download_key"]),
                                    resolved_relative,
                                    old_relative,
                                )
                            except Exception:
                                LOGGER.error(
                                    "archive reference recovery rollback failed"
                                )
                        raise
                else:
                    job = self.store.bind_media_path(job_id, resolved_relative)
            trail.stage("resolve_media", status="ok", detail=resolved_relative)
        except (
            DownloaderError,
            MediaMetadataError,
            MediaMetadataStoreError,
            MetadataPublishError,
            QbPathError,
            WebDownloadError,
            OSError,
        ):
            trail.stage(
                "resolve_media",
                status="failed",
                detail="媒体库路径不可用或文件尚未就绪",
            )
            self._retry_or_fail(job, "media file is not ready")
            return

        try:
            trail.stage("inspect_assets", status="running", detail="检查本地 NFO 与图片")
            plan = inspect_movie_metadata_assets(
                library_root=self.config.library_path,
                media_file=media_file,
            )
        except MetadataPublishError:
            trail.stage("inspect_assets", status="failed", detail="本地目标暂不可用")
            self._retry_or_fail(job, "metadata targets are temporarily unavailable")
            return
        if plan.complete:
            trail.stage("inspect_assets", status="ok", detail="本地资料已完整")
            try:
                nfo = read_movie_nfo(media_file.with_suffix(".nfo"), root)
                with self._lifecycle_lock:
                    trail.stage("relocate", status="running", detail="整理归档目录")
                    if nfo is not None:
                        media_file, assets = self._relocate_published_archive(
                            job,
                            media_file,
                            title=nfo.title,
                            release_date=nfo.release_date,
                            assets=plan.assets,
                        )
                    else:
                        assets = plan.assets
                    relative = media_file.relative_to(root).as_posix()
                    trail.stage("done", status="ok", detail="无需刮削，已完成")
                    self.store.set_completed(
                        job_id,
                        relative_media_path=relative,
                        assets=assets,
                    )
                self._notify_published(relative)
            except _ArchiveTargetExists:
                trail.stage("relocate", status="failed", detail="归档目标已存在")
                self.store.set_failed(job_id, ARCHIVE_TARGET_EXISTS_ERROR)
            except (MetadataPublishError, MediaMetadataStoreError, OSError):
                trail.stage("relocate", status="failed", detail="归档命名暂不可用")
                self._retry_or_fail(job, "archive naming is temporarily unavailable")
            return
        if plan.has_conflict:
            trail.stage("inspect_assets", status="failed", detail="目标文件受保护")
            self.store.set_failed(job_id, "metadata target is protected")
            return
        trail.stage("inspect_assets", status="ok", detail="需要补全缺失资料")

        try:
            job_content_type = normalize_content_type(
                job.get("content_type") or self._primary_content_type()
            )
            type_label = CONTENT_TYPE_LABELS.get(job_content_type, job_content_type)
            trail.stage(
                "scrape",
                status="running",
                detail=f"开始按站点优先级刮削（类型={type_label}）",
            )
            if self._metadata_resolver is None:
                metadata = resolve_media_metadata(
                    str(job["code"]),
                    on_progress=trail.progress_event,
                    content_type=job_content_type,
                )
            else:
                metadata = self._metadata_resolver(str(job["code"]))
            trail.stage("scrape", status="ok", detail="站点资料已汇总")
            if plan.needs_nfo and not metadata.description:
                trail.stage("description", status="running", detail="补抓简介")
                try:
                    description = self._description_resolver(
                        str(job["code"]),
                        variant=job.get("variant")
                        or DEFAULT_WEB_DOWNLOAD_VARIANT,
                    )
                except Exception:
                    description = None
                if description:
                    metadata = _with_description(metadata, description)
                    trail.stage("description", status="ok", detail="简介已写入")
                else:
                    trail.stage("description", status="skipped", detail="未获取到简介")
            selection = (
                self._artwork_selector(
                    metadata.image_candidates,
                    need_portrait=plan.needs_portrait,
                    need_landscape=plan.needs_landscape,
                )
                if plan.needs_portrait or plan.needs_landscape
                else MetadataArtworkSelection(portrait=None, landscape=None)
            )
            trail.stage(
                "artwork",
                status="running",
                detail="挑选封面与横图",
            )
            has_artwork = (
                selection.portrait is not None
                or selection.landscape is not None
                or any(
                    asset.get("status") == "existing"
                    for name, asset in plan.assets.items()
                    if not name.endswith(".nfo")
                )
            )
            artwork_incomplete = (plan.needs_portrait and selection.portrait is None) or (
                plan.needs_landscape and selection.landscape is None
            )
            # One image is enough: many works (digital-only releases, FC2)
            # have no landscape art at any source, and retrying for it only
            # ends in failure. Retry a missing image only when a candidate
            # failed transiently, and not past the last attempt, so a work
            # that already has an image is never marked failed for another.
            artwork_missing = not has_artwork or (
                artwork_incomplete
                and selection.transient_failure
                and int(job.get("attempts") or 0) < self.config.max_attempts
            )
            if artwork_missing:
                trail.stage(
                    "artwork",
                    status="failed",
                    detail="图片暂不可用，将重试",
                )
            else:
                trail.stage("artwork", status="ok", detail="图片已选定")
            portrait = _artwork(selection.portrait)
            landscape = _artwork(selection.landscape)
            with self._lifecycle_lock:
                self.store.get(job_id)
                trail.stage("publish", status="running", detail="写入 NFO 与图片")
                published = publish_movie_metadata(
                    library_root=self.config.library_path,
                    media_file=media_file,
                    metadata=metadata,
                    portrait=portrait,
                    landscape=landscape,
                    variant=job.get("variant"),
                )
                trail.stage("publish", status="ok", detail="本地文件已发布")
                trail.stage("relocate", status="running", detail="整理归档目录")
                media_file, assets = self._relocate_published_archive(
                    job,
                    media_file,
                    title=metadata.title,
                    release_date=metadata.release_date,
                    assets=published.assets,
                )
                assets = _mark_search_card_nfo(
                    assets,
                    job.get("assets"),
                    search_card_only=metadata.search_card_only,
                )
                relative = media_file.relative_to(root).as_posix()
                if artwork_missing:
                    # NFO/title publication is independent from remote artwork.
                    # Keep the job retryable so a later pass can fill missing
                    # images without leaving the media under a provisional name.
                    trail.stage("done", status="failed", detail="资料已写入，图片待重试")
                    self._retry_or_fail(
                        job,
                        "metadata artwork is temporarily unavailable",
                        assets=assets,
                    )
                else:
                    trail.stage("done", status="ok", detail="补全完成")
                    self.store.set_completed(
                        job_id,
                        relative_media_path=relative,
                        assets=assets,
                    )
            self._notify_published(relative)
        except _JobInterrupted as interrupted:
            if interrupted.action == "pause":
                trail.stage("done", status="failed", detail="已暂停")
                try:
                    self.store.set_paused(job_id, from_running=True)
                except MediaMetadataNotFoundError:
                    return
            elif interrupted.action == "delete":
                trail.stage("done", status="failed", detail="已删除")
                try:
                    self.store.set_cancelled(job_id, from_running=True)
                except (MediaMetadataNotFoundError, MediaMetadataConflictError):
                    pass
                try:
                    self.store.delete_job(job_id)
                except (MediaMetadataNotFoundError, MediaMetadataConflictError):
                    return
            else:
                trail.stage("done", status="failed", detail="已取消")
                try:
                    self.store.set_cancelled(job_id, from_running=True)
                except MediaMetadataNotFoundError:
                    return
        except MediaMetadataNotFoundError:
            return
        except MediaMetadataNotFound:
            trail.stage("scrape", status="failed", detail="所有站点都未找到该番号")
            self._retry_or_fail(job, "metadata was not found")
        except _ArchiveTargetExists:
            trail.stage("relocate", status="failed", detail="归档目标已存在")
            self.store.set_failed(job_id, ARCHIVE_TARGET_EXISTS_ERROR)
        except MetadataPublishConflict:
            trail.stage("publish", status="failed", detail="目标文件受保护")
            self.store.set_failed(job_id, "metadata target is protected")
        except (MediaMetadataSourceError, MetadataPublishError, OSError):
            trail.stage("scrape", status="failed", detail="站点或发布暂时失败")
            self._retry_or_fail(job, "metadata is temporarily unavailable")
        except Exception:
            trail.stage("done", status="failed", detail="补全过程异常")
            self._retry_or_fail(job, "metadata processing failed")

    def _notify_published(self, relative_media_path: str) -> None:
        if self._on_published is None:
            return
        try:
            self._on_published(relative_media_path)
        except Exception:
            LOGGER.warning("media metadata publication observer failed")

    def _relocate_published_archive(
        self,
        job: dict[str, object],
        media_file: Path,
        *,
        title: object | None,
        release_date: object | None,
        assets: dict[str, dict[str, object]],
    ) -> tuple[Path, dict[str, dict[str, object]]]:
        root = _regular_library_root(self.config.library_path)
        media = media_file.resolve(strict=True)
        try:
            layout = plan_archive_layout(
                code=job["code"],
                title=title,
                release_date=release_date,
                suffix=media.suffix,
                variant=job.get("variant"),
            )
        except ValueError as exc:
            raise MetadataPublishError("archive layout is invalid") from exc
        if not layout.ready:
            return media, assets
        target = root.joinpath(*layout.relative_media_path.parts)
        if target == media:
            return media, assets
        if media.parent != target.parent:
            # Cross-directory moves need to coordinate all sidecars and any
            # qBittorrent save-path mapping. The explicit library migration
            # handles those bundles while workers are paused.
            return media, assets

        old_relative = media.relative_to(root).as_posix()
        new_relative = target.relative_to(root).as_posix()
        old_nfo = media.with_suffix(".nfo")
        target_nfo = target.with_suffix(".nfo")
        media_identity = _archive_file_identity(media, root)
        nfo_identity = _archive_file_identity(old_nfo, root)
        _require_archive_target_absent(target, root)
        _require_archive_target_absent(target_nfo, root)
        subtitle_moves = _archive_subtitle_moves(media, target, root, kind=str(job["kind"]))
        intent = _ArchiveRelocationIntent(
            job_id=str(job["job_id"]),
            kind=str(job["kind"]),
            download_key=str(job["download_key"]),
            old_relative_path=old_relative,
            new_relative_path=new_relative,
            media_identity=media_identity,
            nfo_identity=nfo_identity,
            subtitle_moves=subtitle_moves,
        )
        _write_archive_relocation_intent(self.config.database_path.parent, intent)
        try:
            self._complete_archive_relocation(job, intent, root)
        except BaseException:
            try:
                self._rollback_archive_relocation(job, intent, root)
            except Exception:
                LOGGER.error("archive relocation rollback requires recovery")
            raise

        updated_assets = dict(assets)
        if old_nfo.name in updated_assets:
            updated_assets[target_nfo.name] = updated_assets.pop(old_nfo.name)
        return target, updated_assets

    def _recover_archive_relocations(self) -> None:
        root = _regular_library_root(self.config.library_path)
        for intent in _read_archive_relocation_intents(
            self.config.database_path.parent
        ):
            try:
                job = self.store.get(intent.job_id)
                if (
                    str(job["kind"]) != intent.kind
                    or str(job["download_key"]) != intent.download_key
                ):
                    raise MetadataPublishConflict(
                        "archive relocation ownership changed"
                    )
                self._complete_archive_relocation(job, intent, root)
            except Exception as exc:
                try:
                    job = self.store.get(intent.job_id)
                    self._rollback_archive_relocation(job, intent, root)
                except Exception as rollback_exc:
                    raise MediaMetadataUnavailableError(
                        "archive relocation recovery is incomplete"
                    ) from rollback_exc
                LOGGER.warning(
                    "rolled back interrupted archive relocation for %s",
                    intent.job_id,
                )
                if isinstance(exc, MediaMetadataStoreError):
                    continue

    def _complete_archive_relocation(
        self,
        job: dict[str, object],
        intent: _ArchiveRelocationIntent,
        root: Path,
    ) -> None:
        source = root.joinpath(*PurePosixPath(intent.old_relative_path).parts)
        target = root.joinpath(*PurePosixPath(intent.new_relative_path).parts)
        if source.parent != target.parent:
            raise MetadataPublishError("archive relocation directory changed")
        if intent.kind == "qb":
            self._ensure_qb_archive_target(job, source, target, intent, root)
        else:
            _ensure_archive_target(source, target, intent.media_identity, root)
        _ensure_archive_target(
            source.with_suffix(".nfo"),
            target.with_suffix(".nfo"),
            intent.nfo_identity,
            root,
        )
        for old_name, new_name, identity in intent.subtitle_moves:
            _ensure_archive_target(
                source.with_name(old_name),
                target.with_name(new_name),
                identity,
                root,
            )
        intent = replace(intent, phase="files_published")
        _write_archive_relocation_intent(self.config.database_path.parent, intent)

        if self._on_archive_relocated is not None:
            self._on_archive_relocated(
                intent.kind,
                intent.download_key,
                intent.old_relative_path,
                intent.new_relative_path,
            )
        intent = replace(intent, phase="references_published")
        _write_archive_relocation_intent(self.config.database_path.parent, intent)
        self.store.relocate_media_path(
            intent.job_id,
            intent.old_relative_path,
            intent.new_relative_path,
        )
        _remove_archive_relocation_intent(
            self.config.database_path.parent,
            intent.job_id,
        )

    def _rollback_archive_relocation(
        self,
        job: dict[str, object],
        intent: _ArchiveRelocationIntent,
        root: Path,
    ) -> None:
        source = root.joinpath(*PurePosixPath(intent.old_relative_path).parts)
        target = root.joinpath(*PurePosixPath(intent.new_relative_path).parts)
        rollback_errors: list[Exception] = []
        if self._on_archive_relocated is not None:
            try:
                self._on_archive_relocated(
                    intent.kind,
                    intent.download_key,
                    intent.new_relative_path,
                    intent.old_relative_path,
                )
            except Exception as exc:
                rollback_errors.append(exc)
        try:
            self.store.relocate_media_path(
                intent.job_id,
                intent.new_relative_path,
                intent.old_relative_path,
            )
        except MediaMetadataStoreError as exc:
            rollback_errors.append(exc)
        for old_name, new_name, identity in reversed(intent.subtitle_moves):
            try:
                _restore_archive_source(
                    source.with_name(old_name),
                    target.with_name(new_name),
                    identity,
                    root,
                )
            except (MetadataPublishError, OSError) as exc:
                rollback_errors.append(exc)
        try:
            _restore_archive_source(
                source.with_suffix(".nfo"),
                target.with_suffix(".nfo"),
                intent.nfo_identity,
                root,
            )
        except (MetadataPublishError, OSError) as exc:
            rollback_errors.append(exc)
        try:
            if intent.kind == "qb":
                self._ensure_qb_archive_target(job, target, source, intent, root)
            else:
                _restore_archive_source(
                    source,
                    target,
                    intent.media_identity,
                    root,
                )
        except (DownloaderError, MetadataPublishError, OSError) as exc:
            rollback_errors.append(exc)
        if rollback_errors:
            raise MetadataPublishError(
                "archive relocation rollback is incomplete"
            ) from (rollback_errors[0])
        _remove_archive_relocation_intent(
            self.config.database_path.parent,
            intent.job_id,
        )

    def _ensure_qb_archive_target(
        self,
        job: dict[str, object],
        source: Path,
        target: Path,
        intent: _ArchiveRelocationIntent,
        root: Path,
    ) -> None:
        expected = intent.media_identity
        source_identity = _optional_archive_file_identity(source, root)
        target_identity = _optional_archive_file_identity(target, root)
        if target_identity == expected and source_identity is None:
            return
        if source_identity != expected or target_identity is not None:
            raise MetadataPublishConflict("qBittorrent archive relocation is ambiguous")
        self._rename_qb_archive_file(job, source, target, root)
        _verify_archive_move(source, target, expected, root)

    def _rename_qb_archive_file(
        self,
        job: dict[str, object],
        source: Path,
        target: Path,
        root: Path,
    ) -> None:
        client = self._qb_client_factory()
        info_hash = str(job["download_key"])
        snapshot = client.torrent_snapshot(info_hash)
        if snapshot is None or not bool(snapshot.get("complete")):
            raise MetadataPublishError("qBittorrent archive is unavailable")
        config = client.config
        if not config.library_path or not config.app_library_path:
            raise MetadataPublishError("qBittorrent archive mapping is unavailable")
        save_path = PurePosixPath(
            normalize_qb_path(str(snapshot.get("save_path") or ""))
        )
        qb_library = PurePosixPath(normalize_qb_path(config.library_path))
        if not is_at_or_below(save_path, qb_library):
            raise MetadataPublishError("qBittorrent archive has not settled")
        app_library = _regular_library_root(Path(config.app_library_path))
        if not app_library.is_relative_to(root):
            raise MetadataPublishError("qBittorrent archive mapping is unsafe")
        mapped_save = app_library.joinpath(*save_path.relative_to(qb_library).parts)
        try:
            old_name = source.relative_to(mapped_save).as_posix()
            new_name = target.relative_to(mapped_save).as_posix()
        except ValueError as exc:
            raise MetadataPublishError(
                "qBittorrent archive target is outside the mapped save path"
            ) from exc
        names = {
            str(item.get("name") or "") for item in client.torrent_files(info_hash)
        }
        if old_name not in names:
            if new_name in names and target.exists() and not source.exists():
                return
            raise MetadataPublishError("qBittorrent archive file was not found")
        if new_name in names:
            raise MetadataPublishError("qBittorrent archive target is occupied")
        try:
            client.rename_torrent_file(info_hash, old_name, new_name)
        except DownloaderError as exc:
            refreshed = {
                str(item.get("name") or "") for item in client.torrent_files(info_hash)
            }
            if (
                new_name in refreshed
                and old_name not in refreshed
                and target.exists()
                and not source.exists()
            ):
                return
            if old_name in refreshed and new_name not in refreshed:
                raise
            raise MetadataPublishError(
                "qBittorrent archive rename outcome is ambiguous"
            ) from exc

    def _resolve_media_file_bounded(
        self,
        job: dict[str, object],
        trail: _ProcessTrail,
        *,
        timeout_seconds: float = _RESOLVE_MEDIA_TIMEOUT_SECONDS,
    ) -> Path:
        """Resolve the media path with heartbeat + hard timeout.

        NAS mounts and qB calls can block forever; never leave the UI on
        "进行中" without a next state.
        """
        job_id = str(job["job_id"])
        box: dict[str, object] = {}

        def runner() -> None:
            try:
                box["path"] = self._resolve_media_file(job)
            except BaseException as exc:  # noqa: BLE001 - marshalled to caller
                box["error"] = exc

        worker = threading.Thread(
            target=runner,
            name=f"jav-meta-resolve-{job_id[:12]}",
            daemon=True,
        )
        started = float(self._clock())
        worker.start()
        while worker.is_alive():
            self.raise_if_interrupted(job_id)
            elapsed = float(self._clock()) - started
            if elapsed >= timeout_seconds:
                trail.stage(
                    "resolve_media",
                    status="running",
                    detail=f"媒体库响应过慢，已等待 {int(elapsed)} 秒，转入重试",
                )
                raise _MediaNotReady(_WAIT_LIBRARY_TIMEOUT)
            trail.stage(
                "resolve_media",
                status="running",
                detail=f"正在确认媒体库中的视频文件（已等待 {int(elapsed)} 秒）",
            )
            worker.join(timeout=_RESOLVE_HEARTBEAT_SECONDS)
        error = box.get("error")
        if isinstance(error, _JobInterrupted):
            raise error
        if isinstance(error, _MediaNotReady):
            raise error
        if isinstance(error, BaseException):
            raise error
        path = box.get("path")
        if not isinstance(path, Path):
            raise _MediaNotReady(_WAIT_KNOWN_PATH_MISSING)
        return path

    def _resolve_media_file(self, job: dict[str, object]) -> Path:
        self.raise_if_interrupted(str(job["job_id"]))
        root = _library_root_fast(self.config.library_path)
        relative = job.get("relative_media_path")
        if relative:
            clean = safe_relative_media_path(relative)
            target = root.joinpath(*PurePosixPath(clean).parts)
            self.raise_if_interrupted(str(job["job_id"]))
            try:
                target_stat = target.lstat()
            except OSError:
                target_stat = None
            if target_stat is None or not stat.S_ISREG(target_stat.st_mode):
                self.raise_if_interrupted(str(job["job_id"]))
                # Avoid deep recovery walks that hang on flaky NAS directories.
                reason = (
                    _WAIT_WEB_PATH_MISSING
                    if str(job["kind"]) == "web"
                    else _WAIT_KNOWN_PATH_MISSING
                )
                raise _MediaNotReady(reason)
            if stat.S_ISLNK(target_stat.st_mode) or target_stat.st_size <= 0:
                raise _MediaNotReady(_WAIT_KNOWN_PATH_MISSING)
            return target
        if str(job["kind"]) != "qb":
            raise _MediaNotReady(_WAIT_KNOWN_PATH_MISSING)
        self.raise_if_interrupted(str(job["job_id"]))
        client = self._qb_client_factory()
        try:
            snapshot = client.torrent_snapshot(str(job["download_key"]))
        except DownloaderError as exc:
            raise _MediaNotReady(_WAIT_QB_UNAVAILABLE) from exc
        if snapshot is None:
            raise _MediaNotReady(_WAIT_QB_MISSING)
        config = client.config
        # Multi-library: accept any configured library category, not only primary.
        allowed_categories = {
            str(profile.category).strip()
            for profile in (config.libraries or (config.primary(),))
            if str(profile.category or "").strip()
        }
        if not allowed_categories:
            allowed_categories = {str(config.category or "").strip()}
        torrent_category = str(snapshot.get("category") or "").strip()
        if torrent_category not in allowed_categories:
            raise _MediaNotReady(_WAIT_QB_INCOMPLETE)
        if (
            not bool(snapshot.get("complete"))
            or str(snapshot.get("stage") or "") == "error"
        ):
            raise _MediaNotReady(_WAIT_QB_INCOMPLETE)
        save_path = PurePosixPath(
            normalize_qb_path(str(snapshot.get("save_path") or ""))
        )
        matched_library = None
        for profile in (config.libraries or (config.primary(),)):
            if not profile.library_path:
                continue
            library = PurePosixPath(normalize_qb_path(profile.library_path))
            if is_at_or_below(save_path, library):
                matched_library = profile
                break
        if matched_library is None:
            raise _MediaNotReady(_WAIT_QB_NOT_ARCHIVED)
        library = PurePosixPath(normalize_qb_path(matched_library.library_path))
        app_library = _library_root_fast(Path(matched_library.app_library_path))
        # Metadata worker currently indexes the primary library root only.
        if app_library != root and not str(app_library).startswith(str(root)):
            raise _MediaNotReady(_WAIT_QB_NOT_ARCHIVED)
        relative_save_path = save_path.relative_to(library)
        mapped_save_path = app_library.joinpath(*relative_save_path.parts)
        candidates: list[tuple[int, str, Path]] = []
        self.raise_if_interrupted(str(job["job_id"]))
        try:
            torrent_files = client.torrent_files(
                str(job["download_key"]),
                timeout_seconds=_QB_RESOLVE_TIMEOUT_SECONDS,
            )
        except DownloaderError as exc:
            raise _MediaNotReady(_WAIT_QB_UNAVAILABLE) from exc
        for item in torrent_files:
            name = str(item.get("name") or "")
            size = int(item.get("size") or 0)
            progress = float(item.get("progress") or 0)
            if (
                progress < 1.0
                or size <= 0
                or PurePosixPath(name).suffix.lower() not in VIDEO_SUFFIXES
            ):
                continue
            path = mapped_save_path.joinpath(*PurePosixPath(name).parts)
            try:
                path_stat = path.lstat()
            except OSError:
                continue
            if (
                stat.S_ISLNK(path_stat.st_mode)
                or not stat.S_ISREG(path_stat.st_mode)
                or not path_stat.st_size
                or path_stat.st_size != size
            ):
                continue
            try:
                relative_posix = path.relative_to(root).as_posix()
            except ValueError:
                continue
            candidates.append((size, relative_posix, path))
        if not candidates:
            raise _MediaNotReady(_WAIT_QB_FILES_PENDING)
        candidates.sort(key=lambda item: (-item[0], item[1]))
        return candidates[0][2]

    def _wait_for_media(
        self,
        job: dict[str, object],
        pending: _MediaNotReady,
    ) -> None:
        now = float(self._clock())
        job_id = str(job["job_id"])
        try:
            job = self.store.get(job_id)
        except MediaMetadataNotFoundError:
            return
        if pending.reason == _WAIT_QB_MISSING:
            created_at = float(job.get("created_at") or now)
            if now - created_at >= QB_MISSING_GRACE_SECONDS:
                self.store.delete_incomplete_qb((job["download_key"],))
                return
        failure = self._media_wait_failure(job, pending.reason, now)
        if failure is not None:
            self.store.set_failed(job_id, failure)
            return
        self.store.set_waiting(
            job_id,
            next_attempt_at=now + self._media_wait_delay(job_id),
        )

    def _media_wait_failure(
        self,
        job: dict[str, object],
        reason: str,
        now: float,
    ) -> str | None:
        if reason == _WAIT_WEB_PATH_MISSING:
            created_at = float(job.get("created_at") or now)
            if now - created_at >= WEB_PATH_MISSING_GRACE_SECONDS:
                return "Web media file was not found"
        return None

    def _media_wait_delay(self, job_id: str) -> float:
        base = max(MEDIA_WAIT_MIN_SECONDS, self.config.poll_seconds)
        digest = hashlib.sha256(job_id.encode("ascii", errors="ignore")).digest()
        return base + digest[0] % (MEDIA_WAIT_JITTER_SECONDS + 1)

    def _retry_or_fail(
        self,
        job: dict[str, object],
        message: str,
        *,
        assets: dict[str, dict[str, object]] | None = None,
    ) -> None:
        attempts = int(job.get("attempts") or 0)
        clean = _safe_error(message)
        try:
            if attempts >= self.config.max_attempts:
                self.store.set_failed(job["job_id"], clean, assets=assets)
                return
            delay = min(RETRY_MAX_SECONDS, RETRY_BASE_SECONDS * (3 ** max(0, attempts - 1)))
            self.store.set_retry(
                job["job_id"],
                clean,
                next_attempt_at=float(self._clock()) + delay,
                assets=assets,
            )
        except MediaMetadataNotFoundError:
            return

    def _public_job(self, job: dict[str, object]) -> dict[str, object]:
        raw_status = str(job["status"])
        status = self._public_status(job)
        orphaned_qb = (
            str(job["kind"]) == "qb"
            and not job.get("relative_media_path")
            and str(job.get("error") or "") == QB_TASK_MISSING_ERROR
        )
        process = self.live_process(str(job["job_id"]))
        if process is None:
            process = list(job.get("process") or [])
        error = job["error"]
        if status in {"paused", "cancelled"}:
            error = None
        return {
            "job_id": job["job_id"],
            "kind": job["kind"],
            "code": job["code"],
            "variant": job.get("variant"),
            "status": status,
            "relative_media_path": job["relative_media_path"],
            "attempts": job["attempts"],
            "max_attempts": self.config.max_attempts,
            "next_attempt_at": job.get("next_attempt_at") if raw_status == "retry" and status != "paused" else None,
            "error": error,
            "assets": job["assets"],
            "process": process,
            "content_type": normalize_content_type(
                job.get("content_type") or DEFAULT_CONTENT_TYPE
            ),
            "created_at": job["created_at"],
            "updated_at": job["updated_at"],
            "can_retry": status in {"completed", "failed", "retry", "cancelled"} and not orphaned_qb,
            "can_pause": status in {"queued", "waiting_media", "retry", "running"},
            "can_resume": status == "paused",
            "can_cancel": status in {"queued", "waiting_media", "retry", "running", "paused"},
            "can_delete": True,
        }

    def _require_enabled(self) -> None:
        if not self.config.enabled:
            raise MediaMetadataDisabledError("media metadata is disabled")


def _archive_file_identity(path: Path, root: Path) -> tuple[int, int, int, int]:
    try:
        file_stat = path.lstat()
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise MetadataPublishError("archive file is unavailable") from exc
    if (
        path.is_symlink()
        or not stat.S_ISREG(file_stat.st_mode)
        or not resolved.is_relative_to(root)
    ):
        raise MetadataPublishError("archive file is unsafe")
    return (
        int(file_stat.st_dev),
        int(file_stat.st_ino),
        int(file_stat.st_size),
        int(file_stat.st_mtime_ns),
    )


def _optional_archive_file_identity(
    path: Path,
    root: Path,
) -> tuple[int, int, int, int] | None:
    try:
        return _archive_file_identity(path, root)
    except MetadataPublishError:
        if not path.exists() and not path.is_symlink():
            return None
        raise


def _require_archive_target_absent(path: Path, root: Path) -> None:
    if not path.parent.resolve(strict=True).is_relative_to(root):
        raise MetadataPublishError("archive target is unsafe")
    if path.exists() or path.is_symlink():
        raise _ArchiveTargetExists(ARCHIVE_TARGET_EXISTS_ERROR)


def _move_archive_no_replace(
    source: Path,
    target: Path,
    expected: tuple[int, int, int, int],
    root: Path,
) -> None:
    if _archive_file_identity(source, root) != expected:
        raise MetadataPublishConflict("archive source changed before relocation")
    _require_archive_target_absent(target, root)
    try:
        os.link(source, target, follow_symlinks=False)
    except FileExistsError as exc:
        raise MetadataPublishConflict("archive target already exists") from exc
    except OSError as exc:
        raise MetadataPublishError("archive target could not be created") from exc
    try:
        if (
            _archive_file_identity(source, root) != expected
            or _archive_file_identity(target, root) != expected
        ):
            raise MetadataPublishConflict(
                "archive file changed while its target was created"
            )
        _fsync_archive_directory(source.parent)
        source.unlink()
        _fsync_archive_directory(source.parent)
        _verify_archive_move(source, target, expected, root)
    except BaseException:
        if (
            source.exists()
            and target.exists()
            and _optional_archive_file_identity(source, root) == expected
            and _optional_archive_file_identity(target, root) == expected
        ):
            try:
                target.unlink()
                _fsync_archive_directory(source.parent)
            except OSError:
                pass
        raise


def _ensure_archive_target(
    source: Path,
    target: Path,
    expected: tuple[int, int, int, int],
    root: Path,
) -> None:
    source_identity = _optional_archive_file_identity(source, root)
    target_identity = _optional_archive_file_identity(target, root)
    if target_identity == expected:
        if source_identity is None:
            return
        if source_identity == expected:
            source.unlink()
            _fsync_archive_directory(source.parent)
            _verify_archive_move(source, target, expected, root)
            return
        raise MetadataPublishConflict("archive source was replaced during relocation")
    if target_identity is not None or source_identity != expected:
        raise MetadataPublishConflict("archive relocation state is ambiguous")
    _move_archive_no_replace(source, target, expected, root)


def _restore_archive_source(
    source: Path,
    target: Path,
    expected: tuple[int, int, int, int],
    root: Path,
) -> None:
    source_identity = _optional_archive_file_identity(source, root)
    target_identity = _optional_archive_file_identity(target, root)
    if source_identity == expected:
        if target_identity == expected:
            target.unlink()
            _fsync_archive_directory(source.parent)
        return
    if source_identity is None and target_identity == expected:
        _move_archive_no_replace(target, source, expected, root)
        return
    if source_identity is None and target_identity is None:
        raise MetadataPublishConflict("archive relocation files are missing")
    raise MetadataPublishConflict("archive rollback would overwrite another file")


def _verify_archive_move(
    source: Path,
    target: Path,
    expected: tuple[int, int, int, int],
    root: Path,
) -> None:
    if source.exists() or source.is_symlink():
        raise MetadataPublishError("archive source remained after relocation")
    if _archive_file_identity(target, root) != expected:
        raise MetadataPublishError("archive identity changed during relocation")


def _fsync_archive_directory(directory: Path) -> None:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    try:
        descriptor = os.open(directory, flags)
    except OSError:
        if os.name == "nt":
            return
        raise
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _archive_relocation_directory(data_dir: Path, *, create: bool) -> Path:
    root = Path(data_dir)
    directory = root / _ARCHIVE_RELOCATION_DIRECTORY
    if not root.is_absolute():
        raise MediaMetadataUnavailableError("archive relocation storage is unavailable")
    if not root.exists() and not create:
        return directory
    if not root.exists() and create:
        root.mkdir(parents=True, mode=0o700)
    if root.is_symlink() or not root.is_dir():
        raise MediaMetadataUnavailableError("archive relocation storage is unavailable")
    if not directory.exists() and create:
        directory.mkdir(mode=0o700)
        _fsync_archive_directory(root)
    if not directory.exists():
        return directory
    if directory.is_symlink() or not directory.is_dir():
        raise MediaMetadataUnavailableError("archive relocation storage is unsafe")
    return directory


def _archive_relocation_path(data_dir: Path, job_id: str) -> Path:
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{15,79}", job_id) is None:
        raise MediaMetadataUnavailableError("archive relocation identity is invalid")
    return _archive_relocation_directory(data_dir, create=True) / f"{job_id}.json"


def _write_archive_relocation_intent(
    data_dir: Path,
    intent: _ArchiveRelocationIntent,
) -> None:
    target = _archive_relocation_path(data_dir, intent.job_id)
    payload = {
        "revision": _ARCHIVE_RELOCATION_REVISION,
        "job_id": intent.job_id,
        "kind": intent.kind,
        "download_key": intent.download_key,
        "old_relative_path": intent.old_relative_path,
        "new_relative_path": intent.new_relative_path,
        "media_identity": list(intent.media_identity),
        "nfo_identity": list(intent.nfo_identity),
        "phase": intent.phase,
        "subtitle_moves": [
            [old_name, new_name, list(identity)]
            for old_name, new_name, identity in intent.subtitle_moves
        ],
    }
    body = json.dumps(
        payload,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("ascii")
    if len(body) > _MAX_ARCHIVE_RELOCATION_BYTES:
        raise MediaMetadataUnavailableError("archive relocation journal is too large")
    temporary = target.parent / f".{intent.job_id}.{uuid.uuid4().hex}.tmp"
    try:
        with temporary.open("xb") as writer:
            os.chmod(temporary, stat.S_IRUSR | stat.S_IWUSR)
            writer.write(body)
            writer.flush()
            os.fsync(writer.fileno())
        os.replace(temporary, target)
        _fsync_archive_directory(target.parent)
    finally:
        if temporary.exists() and temporary.is_file() and not temporary.is_symlink():
            temporary.unlink()


def _read_archive_relocation_intents(
    data_dir: Path,
) -> tuple[_ArchiveRelocationIntent, ...]:
    directory = _archive_relocation_directory(data_dir, create=False)
    if not directory.exists():
        return ()
    intents: list[_ArchiveRelocationIntent] = []
    with os.scandir(directory) as entries:
        for entry in entries:
            if entry.name.startswith("."):
                continue
            entry_stat = entry.stat(follow_symlinks=False)
            if (
                not entry.name.endswith(".json")
                or stat.S_ISLNK(entry_stat.st_mode)
                or not stat.S_ISREG(entry_stat.st_mode)
                or not 0 < entry_stat.st_size <= _MAX_ARCHIVE_RELOCATION_BYTES
            ):
                raise MediaMetadataUnavailableError(
                    "archive relocation journal is unsafe"
                )
            try:
                payload = json.loads(Path(entry.path).read_text(encoding="ascii"))
                intent = _decode_archive_relocation_intent(payload)
            except (
                OSError,
                UnicodeDecodeError,
                json.JSONDecodeError,
                ValueError,
            ) as exc:
                raise MediaMetadataUnavailableError(
                    "archive relocation journal is invalid"
                ) from exc
            if entry.name != f"{intent.job_id}.json":
                raise MediaMetadataUnavailableError(
                    "archive relocation journal identity is invalid"
                )
            intents.append(intent)
    return tuple(sorted(intents, key=lambda item: item.job_id))


def _decode_archive_relocation_intent(
    payload: object,
) -> _ArchiveRelocationIntent:
    base_keys = {
        "revision",
        "job_id",
        "kind",
        "download_key",
        "old_relative_path",
        "new_relative_path",
        "media_identity",
        "nfo_identity",
        "phase",
    }
    if not isinstance(payload, dict):
        raise ValueError("archive relocation journal shape is invalid")
    revision = payload.get("revision")
    if isinstance(revision, bool) or revision not in _READABLE_ARCHIVE_RELOCATION_REVISIONS:
        raise ValueError("archive relocation journal revision is invalid")
    # Revision 1 journals predate subtitle moves; they still recover.
    expected_keys = base_keys | ({"subtitle_moves"} if revision >= 2 else set())
    if set(payload) != expected_keys:
        raise ValueError("archive relocation journal shape is invalid")
    kind = str(payload["kind"])
    phase = str(payload["phase"])
    if kind not in {"qb", "web", "manual"} or phase not in {
        "prepared",
        "files_published",
        "references_published",
    }:
        raise ValueError("archive relocation journal state is invalid")
    old_path = safe_relative_media_path(payload["old_relative_path"])
    new_path = safe_relative_media_path(payload["new_relative_path"])
    if (
        old_path == new_path
        or PurePosixPath(old_path).parent != PurePosixPath(new_path).parent
    ):
        raise ValueError("archive relocation journal paths are invalid")
    return _ArchiveRelocationIntent(
        job_id=str(payload["job_id"]),
        kind=kind,
        download_key=str(payload["download_key"]),
        old_relative_path=old_path,
        new_relative_path=new_path,
        media_identity=_decode_archive_identity(payload["media_identity"]),
        nfo_identity=_decode_archive_identity(payload["nfo_identity"]),
        phase=phase,
        subtitle_moves=_decode_subtitle_moves(
            payload.get("subtitle_moves", []), old_path, new_path
        ),
    )


def _decode_archive_identity(value: object) -> tuple[int, int, int, int]:
    if not isinstance(value, list) or len(value) != 4:
        raise ValueError("archive relocation identity is invalid")
    if any(isinstance(item, bool) or not isinstance(item, int) for item in value):
        raise ValueError("archive relocation identity is invalid")
    identity = tuple(value)
    if any(item < 0 for item in identity) or identity[2] <= 0:
        raise ValueError("archive relocation identity is invalid")
    return identity  # type: ignore[return-value]


def _decode_subtitle_moves(
    value: object,
    old_path: str,
    new_path: str,
) -> tuple[tuple[str, str, tuple[int, int, int, int]], ...]:
    if not isinstance(value, list) or len(value) > _MAX_ARCHIVE_SUBTITLE_MOVES:
        raise ValueError("archive relocation subtitles are invalid")
    old_stem = PurePosixPath(old_path).stem
    new_stem = PurePosixPath(new_path).stem
    moves: list[tuple[str, str, tuple[int, int, int, int]]] = []
    for item in value:
        if (
            not isinstance(item, list)
            or len(item) != 3
            or not isinstance(item[0], str)
            or not isinstance(item[1], str)
            or not is_subtitle_sidecar(item[0], old_stem)
            or renamed_sidecar(item[0], old_stem, new_stem) != item[1]
        ):
            raise ValueError("archive relocation subtitles are invalid")
        moves.append((item[0], item[1], _decode_archive_identity(item[2])))
    return tuple(moves)


def _archive_subtitle_moves(
    media: Path,
    target: Path,
    root: Path,
    *,
    kind: str,
) -> tuple[tuple[str, str, tuple[int, int, int, int]], ...]:
    """Subtitles that must follow a same-directory media rename.

    qBittorrent may track subtitles shipped inside the torrent, and renaming
    those behind its back breaks the torrent, so for qB downloads only the
    subtitles this application wrote are moved.
    """

    try:
        names = os.listdir(media.parent)
    except OSError as exc:
        raise MetadataPublishError("archive directory could not be read") from exc
    moves: list[tuple[str, str, tuple[int, int, int, int]]] = []
    for name in subtitle_sidecars(media.stem, names):
        if kind == "qb" and not is_generated_subtitle(name, media.stem):
            continue
        identity = _archive_file_identity(media.with_name(name), root)
        if identity[2] <= 0:
            continue
        new_name = renamed_sidecar(name, media.stem, target.stem)
        _require_archive_target_absent(target.with_name(new_name), root)
        moves.append((name, new_name, identity))
        if len(moves) >= _MAX_ARCHIVE_SUBTITLE_MOVES:
            break
    return tuple(moves)


def _remove_archive_relocation_intent(data_dir: Path, job_id: str) -> None:
    target = _archive_relocation_path(data_dir, job_id)
    if not target.exists():
        return
    if target.is_symlink() or not target.is_file():
        raise MediaMetadataUnavailableError("archive relocation journal is unsafe")
    target.unlink()
    _fsync_archive_directory(target.parent)


def _recover_canonical_media_path(
    root: Path,
    old_relative_path: str,
    code: object,
    *,
    variant: object | None = None,
) -> Path | None:
    old_relative = PurePosixPath(safe_relative_media_path(old_relative_path))
    expected_code_key = canonical_catalog_code(code, max_length=40)
    if expected_code_key is None:
        return None
    directory = root.joinpath(*old_relative.parent.parts)
    try:
        directory_stat = directory.lstat()
        resolved_directory = directory.resolve(strict=True)
    except OSError:
        return None
    if (
        directory.is_symlink()
        or not stat.S_ISDIR(directory_stat.st_mode)
        or not resolved_directory.is_relative_to(root)
    ):
        raise MetadataPublishError("archive recovery directory is unsafe")
    try:
        expected_variant = (
            normalize_web_download_variant(variant) if variant is not None else None
        )
    except ValueError:
        return None
    candidates: list[Path] = []
    same_work: list[Path] = []
    with os.scandir(resolved_directory) as entries:
        for entry in entries:
            if entry.name.startswith("."):
                continue
            entry_stat = entry.stat(follow_symlinks=False)
            candidate = Path(entry.path)
            if (
                stat.S_ISLNK(entry_stat.st_mode)
                or not stat.S_ISREG(entry_stat.st_mode)
                or entry_stat.st_size <= 0
                or candidate.suffix.lower() not in VIDEO_SUFFIXES
            ):
                continue
            nfo = read_movie_nfo(candidate.with_suffix(".nfo"), root)
            if nfo is None or nfo.code_key != expected_code_key:
                continue
            if web_download_variant_from_stem(candidate.name) == expected_variant:
                same_work.append(candidate.resolve(strict=True))
            if nfo.title is None:
                continue
            try:
                layout = plan_archive_layout(
                    code=code,
                    title=nfo.title,
                    release_date=nfo.release_date,
                    suffix=candidate.suffix,
                    variant=variant,
                )
            except ValueError:
                continue
            if layout.ready and candidate.relative_to(root) == Path(
                *layout.relative_media_path.parts
            ):
                candidates.append(candidate.resolve(strict=True))
    if len(candidates) == 1:
        return candidates[0]
    # A file renamed outside this flow (an older release, or an NFO without a
    # release date) has no canonical name to match. Fall back to the one video
    # of the same work and variant, and never guess between several.
    if not candidates and len(same_work) == 1:
        return same_work[0]
    return None


def discover_optional_description(
    code: str,
    *,
    variant: object = DEFAULT_WEB_DOWNLOAD_VARIANT,
    command: Sequence[str] | None = None,
    timeout_seconds: float = DEFAULT_DESCRIPTION_TIMEOUT_SECONDS,
) -> str | None:
    try:
        clean_variant = normalize_web_download_variant(variant)
    except ValueError:
        return None
    task = json.dumps(
        {
            "code": str(code),
            "variant": clean_variant,
            "timeout_seconds": timeout_seconds,
        },
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode("ascii")
    worker = tuple(command) if command is not None else _description_worker_command()
    if not worker:
        return None
    process: subprocess.Popen[bytes] | None = None
    try:
        kwargs: dict[str, object] = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.DEVNULL,
            "shell": False,
            "bufsize": 0,
        }
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        process = subprocess.Popen(list(worker), **kwargs)
        stdout, _ = process.communicate(input=task, timeout=timeout_seconds + 12.0)
    except subprocess.TimeoutExpired:
        if process is not None:
            _terminate_process_group(process)
        return None
    except (OSError, subprocess.SubprocessError, ValueError):
        if process is not None:
            _terminate_process_group(process)
        return None
    if process.returncode not in {0, 1, 3} or len(stdout) > _DESCRIPTION_OUTPUT_BYTES:
        return None
    try:
        response = json.loads(
            stdout.decode("ascii"),
            object_pairs_hook=_reject_duplicate_description_keys,
            parse_constant=_reject_description_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return None
    if not isinstance(response, dict) or set(response) != {
        "code",
        "variant",
        "description",
        "error",
    }:
        return None
    if canonical_catalog_code(
        response.get("code"), max_length=32
    ) != canonical_catalog_code(code, max_length=32):
        return None
    if response.get("variant") != clean_variant:
        return None
    description = response.get("description")
    if response.get("error") is not None or description is None:
        return None
    clean = " ".join(str(description).split())
    return clean[:8192] if clean else None


def _reject_duplicate_description_keys(
    pairs: list[tuple[str, object]],
) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_description_constant(_value: str) -> object:
    raise ValueError("invalid JSON constant")


def _description_worker_command() -> tuple[str, ...] | None:
    worker = (sys.executable, "-m", "jav_pilot.media_metadata.description_worker")
    if os.name == "nt" or sys.platform == "darwin" or os.environ.get("DISPLAY"):
        return worker
    xvfb_run = shutil.which("xvfb-run")
    return (xvfb_run, "-a", *worker) if xvfb_run else None


def _terminate_process_group(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    try:
        if os.name == "nt":
            process.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            os.killpg(os.getpgid(process.pid), signal.SIGTERM)
    except (OSError, ProcessLookupError, ValueError):
        try:
            process.terminate()
        except OSError:
            return
    try:
        process.wait(timeout=2.0)
    except (OSError, subprocess.TimeoutExpired):
        try:
            if os.name == "nt":
                process.kill()
            else:
                os.killpg(os.getpgid(process.pid), signal.SIGKILL)
        except (OSError, ProcessLookupError, ValueError):
            try:
                process.kill()
            except OSError:
                pass
        try:
            process.wait(timeout=2.0)
        except (OSError, subprocess.TimeoutExpired):
            pass


def _mark_search_card_nfo(
    assets: dict[str, dict[str, object]],
    previous: object,
    *,
    search_card_only: bool,
) -> dict[str, dict[str, object]]:
    """Flag an NFO written from a search card so it can be found and enriched."""

    previous_marked = isinstance(previous, dict) and any(
        str(name).endswith(".nfo")
        and isinstance(asset, dict)
        and asset.get("detail") == SEARCH_CARD_DETAIL
        for name, asset in previous.items()
    )
    output = dict(assets)
    for name, asset in assets.items():
        if not name.endswith(".nfo"):
            continue
        status = asset.get("status")
        if (search_card_only and status == "generated") or (
            previous_marked and status == "existing"
        ):
            output[name] = {**asset, "detail": SEARCH_CARD_DETAIL}
    return output


def _with_description(metadata: MediaMetadata, description: str) -> MediaMetadata:
    return replace(metadata, description=description)


def _artwork(value: object | None) -> Artwork | None:
    if value is None:
        return None
    return Artwork(
        body=bytes(getattr(value, "body")),
        width=int(getattr(value, "width")),
        height=int(getattr(value, "height")),
        source_id=str(getattr(value, "source_id")),
    )


def _media_wait_detail(reason: str) -> str:
    return {
        _WAIT_QB_MISSING: "qB 任务已不存在，稍后重试或清理记录",
        _WAIT_QB_INCOMPLETE: "下载尚未完成或不在当前媒体库分类",
        _WAIT_QB_NOT_ARCHIVED: "文件还在下载目录，未进入完成整理目录",
        _WAIT_QB_FILES_PENDING: "种子文件列表尚未可读，或视频未落盘",
        _WAIT_QB_UNAVAILABLE: "暂时连不上 qBittorrent",
        _WAIT_WEB_PATH_MISSING: "Web 下载成品路径不存在",
        _WAIT_KNOWN_PATH_MISSING: "记录的媒体路径不存在，正在等待入库或移动完成",
        _WAIT_LIBRARY_TIMEOUT: "媒体库或 qB 响应超时，稍后自动重试",
    }.get(reason, "媒体尚未就绪，等待后自动重试")


def _library_root_fast(path: Path) -> Path:
    """Validate library root without resolve(strict=True) NFS hangs."""
    try:
        clean = path.expanduser()
        if not clean.is_absolute():
            clean = clean.resolve()
        st = clean.lstat()
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            raise MediaMetadataUnavailableError("metadata library is unavailable")
        return clean
    except OSError as exc:
        raise MediaMetadataUnavailableError("metadata library is unavailable") from exc


def _regular_library_root(path: Path) -> Path:
    # Prefer the fast path; fall back to strict resolve only when needed.
    try:
        return _library_root_fast(path)
    except MediaMetadataUnavailableError:
        try:
            if path.is_symlink() or not path.is_dir():
                raise MediaMetadataUnavailableError("metadata library is unavailable")
            return path.resolve(strict=True)
        except OSError as exc:
            raise MediaMetadataUnavailableError(
                "metadata library is unavailable"
            ) from exc


def _safe_error(value: object) -> str:
    clean = " ".join(str(value or "metadata processing failed").split())
    clean = _SAFE_ERROR_RE.sub("<redacted>", clean)
    lowered = clean.casefold()
    if any(
        marker in lowered
        for marker in (
            "cookie",
            "header",
            "manifest",
            "password",
            "secret",
            "token",
            "url",
        )
    ):
        return "metadata processing failed"
    return clean[:500] or "metadata processing failed"


def _collect_library_media_candidates(
    root: Path,
    *,
    requested_key: str | None,
    unidentified: list[str] | None = None,
) -> dict[
    tuple[str, str, str],
    tuple[int, str, str, MissavVariant | None],
]:
    candidates: dict[
        tuple[str, str, str],
        tuple[int, str, str, MissavVariant | None],
    ] = {}
    for media_file, size in _scan_library_media_files(root):
        detected = _scan_media_identity(
            media_file,
            root,
            requested_key=requested_key,
        )
        if detected is None:
            if unidentified is not None and requested_key is None:
                try:
                    unidentified.append(media_file.relative_to(root).as_posix())
                except ValueError:
                    pass
            continue
        display_code, entry_key, scope = detected
        try:
            relative = media_file.relative_to(root).as_posix()
        except ValueError:
            continue
        variant = web_download_variant_from_stem(media_file.name)
        group_key = (entry_key, scope, variant or "")
        current = candidates.get(group_key)
        if current is None or (-size, relative) < (-current[0], current[1]):
            candidates[group_key] = (size, relative, display_code, variant)
        if len(candidates) > MAX_SCAN_CANDIDATES:
            raise MediaMetadataUnavailableError(
                "metadata library contains too many media candidates"
            )
    return candidates


def _scan_library_media_files(root: Path) -> Iterator[tuple[Path, int]]:
    pending: list[tuple[Path, int]] = [(root, 0)]
    visited = 0
    while pending:
        directory, depth = pending.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    visited += 1
                    if visited > MAX_SCAN_ENUM_ENTRIES:
                        raise MediaMetadataUnavailableError(
                            "metadata library contains too many entries"
                        )
                    # Names the library index cannot store are skipped there
                    # too; one of them must not fail the whole scan.
                    if entry.name.startswith(".") or not indexable_name(entry.name):
                        continue
                    try:
                        entry_stat = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if stat.S_ISLNK(entry_stat.st_mode):
                        continue
                    path = Path(entry.path)
                    if stat.S_ISDIR(entry_stat.st_mode):
                        if depth < MAX_SCAN_DEPTH:
                            pending.append((path, depth + 1))
                        continue
                    if (
                        stat.S_ISREG(entry_stat.st_mode)
                        and path.suffix.lower() in VIDEO_SUFFIXES
                        and entry_stat.st_size > 0
                    ):
                        yield path, entry_stat.st_size
        except MediaMetadataUnavailableError:
            raise
        except OSError as exc:
            if directory == root:
                raise MediaMetadataUnavailableError(
                    "metadata library is unavailable"
                ) from exc


def _scan_media_identity(
    media_file: Path,
    root: Path,
    *,
    requested_key: str | None,
) -> tuple[str, str, str] | None:
    file_identity = _scan_media_code(media_file.stem)
    parent = media_file.parent
    while parent != root:
        detected = _scan_media_code(parent.name)
        if detected is not None:
            if file_identity is not None and file_identity[1] != detected[1]:
                if not _starts_with_catalog_code(media_file.stem, detected[1]):
                    return None
            if requested_key is not None and detected[1] != requested_key:
                return None
            try:
                scope = parent.relative_to(root).as_posix()
            except ValueError:
                return None
            return detected[0], detected[1], scope
        parent = parent.parent
    if file_identity is None or (
        requested_key is not None and file_identity[1] != requested_key
    ):
        return None
    try:
        scope = media_file.relative_to(root).as_posix()
    except ValueError:
        return None
    return file_identity[0], file_identity[1], scope


def _scan_media_code(
    value: object,
    *,
    requested_key: str | None = None,
) -> tuple[str, str] | None:
    normalized = unicodedata.normalize("NFKC", str(value or "")).strip().upper()
    if not normalized:
        return None

    def candidate(raw: str) -> tuple[str, str] | None:
        normalized_code = normalize_catalog_code(
            re.sub(r"\s+", "-", raw.strip().upper()),
            max_length=40,
        )
        if normalized_code is None:
            return None
        display, code_key = normalized_code
        alpha_count = sum(character.isalpha() for character in display)
        if (
            sum(character.isdigit() for character in display) < 2
            or _SCAN_LAYOUT_NAME_RE.fullmatch(display)
            or (
                not any(separator in display for separator in "-._") and alpha_count < 2
            )
        ):
            return None
        return display, code_key

    exact = candidate(normalized) if normalized[-1:].isdigit() else None
    if exact is not None and (requested_key is None or exact[1] == requested_key):
        return exact

    matches = [
        (
            parsed,
            sum(character in "-._" for character in match.group(0)),
            match.start(),
        )
        for match in _SCAN_CODE_RE.finditer(normalized)
        if (parsed := candidate(match.group(0))) is not None
    ]
    if requested_key is not None:
        return next(
            (item for item, _, _ in matches if item[1] == requested_key),
            None,
        )
    if not matches:
        return None
    return max(matches, key=lambda item: (item[1], -item[2]))[0]


def _starts_with_catalog_code(value: object, code_key: str) -> bool:
    candidate: list[str] = []
    normalized = unicodedata.normalize("NFKC", str(value or "")).upper()
    for index, character in enumerate(normalized):
        if character.isascii() and character.isalnum():
            candidate.append(character)
            joined = "".join(candidate)
            if not code_key.startswith(joined):
                return False
            if joined == code_key:
                return (
                    index + 1 == len(normalized) or not normalized[index + 1].isalnum()
                )
        elif not candidate:
            return False
    return False


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().casefold() in {"1", "true", "yes", "on"}


def _bounded_float(
    value: object,
    *,
    minimum: float,
    maximum: float,
    default: float,
) -> float:
    try:
        parsed = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        return default
    return max(minimum, min(parsed, maximum))


__all__ = [
    "MediaMetadataConfig",
    "MediaMetadataDisabledError",
    "MediaMetadataError",
    "MediaMetadataManager",
    "MediaMetadataUnavailableError",
    "discover_optional_description",
]
