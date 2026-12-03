"""Lazy MetaCatalogStore bound to the process data directory."""

from __future__ import annotations

import os
import threading
from pathlib import Path

from ...config.settings import settings_path
from ...search.meta_catalog import MetaCatalogStore, MetaCatalogUnavailableError

_LOCK = threading.RLock()
_STORE: MetaCatalogStore | None = None


def meta_catalog_database_path() -> Path:
    configured = os.environ.get("JAV_PILOT_META_CATALOG_DATABASE_PATH", "").strip()
    path = (
        Path(configured).expanduser()
        if configured
        else settings_path().parent / "meta_catalog.sqlite3"
    )
    try:
        return path.resolve()
    except OSError as exc:
        raise MetaCatalogUnavailableError("meta catalog database path is invalid") from exc


def meta_catalog_store() -> MetaCatalogStore:
    global _STORE
    with _LOCK:
        if _STORE is None:
            _STORE = MetaCatalogStore(meta_catalog_database_path())
        return _STORE
