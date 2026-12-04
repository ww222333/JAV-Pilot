"""Resolve per-job web download archive library roots."""

from __future__ import annotations

from pathlib import Path

from ..config.app_config import AppConfig
from ..config.content_types import CONTENT_TYPE_SET, normalize_content_type
from ..config.paths import resolved_media_library_path
from ..config.qb_libraries import resolve_library, resolve_library_by_kind
from ..config.qb_paths import QbPathError


def resolve_web_archive_target(
    *,
    library_id: object = None,
    content_type: object = None,
) -> tuple[str, str]:
    """Return ``(library_id, library_path)`` for a new web download job.

    Empty strings mean the worker should use the global WebDownloadConfig
    library path (current automatic behavior).
    """
    clean_id = str(library_id or "").strip().lower()
    raw_type = str(content_type or "").strip().lower()
    if raw_type and raw_type not in CONTENT_TYPE_SET:
        raise ValueError("content type is invalid")
    clean_type = normalize_content_type(raw_type) if raw_type else ""

    if not clean_id and not clean_type:
        return "", ""

    try:
        profiles = list(AppConfig.from_env().qbittorrent.libraries)
    except Exception:
        profiles = []

    if clean_id:
        if not profiles:
            raise ValueError("media library was not found")
        try:
            profile = resolve_library(profiles, library_id=clean_id)
        except QbPathError as exc:
            raise ValueError(str(exc)) from exc
        path = str(profile.app_library_path or "").strip()
        if not path:
            raise ValueError("media library path is not configured")
        return profile.id, path

    if not profiles:
        return "", ""

    matched = resolve_library_by_kind(profiles, clean_type)
    if matched is None:
        return "", ""
    path = str(matched.app_library_path or "").strip()
    if not path:
        return "", ""
    return matched.id, path


def effective_job_library_root(
    job: dict[str, object],
    default_library_root: Path | str,
) -> Path:
    """Archive root for one job: persisted path, else the manager default."""
    raw = str(job.get("library_path") or "").strip()
    if raw:
        return Path(raw)
    return Path(default_library_root)


def default_web_library_path() -> str:
    return resolved_media_library_path(
        explicit_env="JAV_PILOT_WEB_DOWNLOAD_LIBRARY_PATH"
    )


__all__ = [
    "default_web_library_path",
    "effective_job_library_root",
    "resolve_web_archive_target",
]
