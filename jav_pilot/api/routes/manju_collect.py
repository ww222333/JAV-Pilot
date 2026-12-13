"""HTTP routes for manju / short-drama collection jobs and titles."""

from __future__ import annotations

import mimetypes
import sqlite3
from http import HTTPStatus

from ...manju_collect import (
    ManjuCollectError,
    cancel_job,
    manju_collect_store,
    start_job,
)
from ...manju_collect.parser import DEFAULT_LIST_ORIGIN
from ...config.settings import COLLECTION_CAPABILITY, load_settings, site_has_capability
from ..base import BaseHandler
from ..request import int_param, query_params, single_param

_MAX_COVER_BYTES = 6 * 1024 * 1024


class ManjuCollectRoutes(BaseHandler):
    def _handle_manju_collect_cover_get(self, query_string: str) -> None:
        try:
            params = query_params(query_string)
            title_id = int_param(params, "id", 0)
            if title_id <= 0:
                raise ManjuCollectError("cover id is required")
            path = manju_collect_store().resolve_cover_path(title_id)
            size = path.stat().st_size
            if size <= 0 or size > _MAX_COVER_BYTES:
                raise ManjuCollectError("local cover file is invalid")
            content_type = mimetypes.guess_type(path.name)[0] or "image/jpeg"
            self._send_bytes(
                path.read_bytes(),
                content_type=content_type,
                cache_control="private, max-age=86400",
                headers={"X-Content-Type-Options": "nosniff"},
            )
        except (ManjuCollectError, TypeError, ValueError, OSError) as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)

    def _handle_manju_collect_jobs_get(self, query_string: str) -> None:
        try:
            params = query_params(query_string)
            job_id = single_param(params, "id")
            store = manju_collect_store()
            if job_id:
                self._send_json({"job": store.get_job(job_id)})
                return
            payload = store.list_jobs(
                limit=int_param(params, "limit", 30),
                offset=int_param(params, "offset", 0),
            )
            self._send_json(payload)
        except (ManjuCollectError, TypeError, ValueError, sqlite3.Error) as exc:
            self._send_json({"error": str(exc)}, 400)

    def _handle_manju_collect_titles_get(self, query_string: str) -> None:
        try:
            params = query_params(query_string)
            store = manju_collect_store()
            payload = store.list_titles(
                site_id=single_param(params, "site_id") or "",
                content_type=single_param(params, "content_type") or "",
                content_kind=single_param(params, "content_kind") or "",
                missing_detail=single_param(params, "missing_detail") in {"1", "true", "yes"},
                limit=int_param(params, "limit", 50),
                offset=int_param(params, "offset", 0),
            )
            self._send_json(payload)
        except (ManjuCollectError, TypeError, ValueError, sqlite3.Error) as exc:
            self._send_json({"error": str(exc)}, 400)

    def _handle_manju_collect_jobs_create(self) -> None:
        try:
            body = self._read_json_body(16 * 1024)
            site_id = str(body.get("site_id") or "").strip()
            settings = load_settings()
            site = next(
                (
                    item
                    for item in settings.get("sites", [])
                    if isinstance(item, dict) and item.get("id") == site_id
                ),
                None,
            )
            if site is None or not site.get("enabled"):
                raise ManjuCollectError("请选择已启用的采集站点")
            if not site_has_capability(site, COLLECTION_CAPABILITY):
                raise ManjuCollectError("该站点未开启采集能力")
            channels = body.get("channels") or []
            if not isinstance(channels, list):
                raise ManjuCollectError("channels must be a list")
            store = manju_collect_store()
            site_types = site.get("content_types") if isinstance(site.get("content_types"), list) else []
            default_type = str(site_types[0]) if site_types else "tv"
            job = store.create_job(
                site_id=site_id,
                content_type=str(body.get("content_type") or default_type),
                mode=str(body.get("mode") or "list"),
                channels=[str(item) for item in channels],
                interval_min=float(body.get("interval_min", 1)),
                interval_max=float(body.get("interval_max", 3)),
                pause_every=int(body.get("pause_every", 0) or 0),
                pause_seconds=float(body.get("pause_seconds", 30) or 0),
                save_images=bool(body.get("save_images")),
                force_detail=bool(body.get("force_detail")),
                max_pages=int(body.get("max_pages", 0) or 0),
            )
            start_job(str(job["id"]), list_origin=DEFAULT_LIST_ORIGIN)
            self._send_json({"ok": True, "job": store.get_job(str(job["id"]))})
        except (ManjuCollectError, TypeError, ValueError, sqlite3.Error) as exc:
            self._send_json({"error": str(exc)}, 400)

    def _handle_manju_collect_jobs_action(self) -> None:
        try:
            body = self._read_json_body(4 * 1024)
            action = str(body.get("action") or "").strip().lower()
            job_id = str(body.get("id") or "").strip()
            if not job_id:
                raise ManjuCollectError("job id is required")
            store = manju_collect_store()
            if action == "cancel":
                cancel_job(job_id)
                self._send_json({"ok": True, "job": store.get_job(job_id)})
                return
            if action == "get":
                self._send_json({"ok": True, "job": store.get_job(job_id)})
                return
            raise ManjuCollectError("unsupported collect action")
        except (ManjuCollectError, TypeError, ValueError, sqlite3.Error) as exc:
            self._send_json({"error": str(exc)}, 400)
