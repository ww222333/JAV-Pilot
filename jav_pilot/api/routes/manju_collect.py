"""HTTP routes for manju / short-drama collection jobs and titles."""

from __future__ import annotations

import mimetypes
import sqlite3
from http import HTTPStatus
from urllib.parse import urlsplit

from ...config.settings import COLLECTION_CAPABILITY, load_settings, site_has_capability
from ...indexers.manju_cover_crypto import looks_like_image, maybe_decrypt_manju_cover
from ...manju_collect import (
    ManjuCollectError,
    cancel_job,
    delete_job,
    manju_collect_store,
    pause_job,
    resume_job,
    start_job,
)
from ...manju_collect.sites import channels_for_site, resolve_collect_origin
from ..base import BaseHandler
from ..request import int_param, query_params, single_param

_MAX_COVER_BYTES = 6 * 1024 * 1024


def _site_by_id(settings: dict, site_id: str) -> dict | None:
    if site_id == "98tang":
        return {"id": site_id, "enabled": True, "capabilities": ["collection"],
                "content_types": ["domestic", "jav"]}
    return next(
        (
            item
            for item in settings.get("sites", [])
            if isinstance(item, dict) and item.get("id") == site_id
        ),
        None,
    )


def _job_list_origin(site: dict, site_id: str) -> str:
    return resolve_collect_origin(site_id, str(site.get("base_url") or ""))


def _validate_job_channels(site_id: str, channels: list[str]) -> list[str]:
    allowed = set(channels_for_site(site_id))
    if not allowed:
        raise ManjuCollectError("该站点未配置采集频道")
    clean = [str(item).strip().lower() for item in channels if str(item).strip()]
    if not clean or any(item not in allowed for item in clean):
        raise ManjuCollectError(
            f"该站点频道须为: {', '.join(channels_for_site(site_id))}"
        )
    return clean


class ManjuCollectRoutes(BaseHandler):
    def _handle_manju_collect_cover_get(self, query_string: str) -> None:
        try:
            params = query_params(query_string)
            title_id = int_param(params, "id", 0)
            if title_id <= 0:
                raise ManjuCollectError("cover id is required")
            store = manju_collect_store()
            path = store.resolve_cover_path(title_id)
            size = path.stat().st_size
            if size <= 0 or size > _MAX_COVER_BYTES:
                raise ManjuCollectError("local cover file is invalid")
            body = path.read_bytes()
            content_type = mimetypes.guess_type(path.name)[0] or "image/jpeg"
            if not looks_like_image(body):
                title = store.get_title(title_id)
                cover_url = str(title.get("cover_url") or "")
                host = urlsplit(cover_url).hostname or "" if cover_url else ""
                decrypted = maybe_decrypt_manju_cover(body, host=host)
                if decrypted is None:
                    raise ManjuCollectError(
                        "local cover is encrypted and could not be decoded"
                    )
                body, content_type = decrypted
                try:
                    path.write_bytes(body)
                except OSError:
                    pass
            self._send_bytes(
                body,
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
                title=single_param(params, "title") or "",
                missing_detail=single_param(params, "missing_detail") in {"1", "true", "yes"},
                limit=int_param(params, "limit", 50),
                offset=int_param(params, "offset", 0),
            )
            self._send_json(payload)
        except (ManjuCollectError, TypeError, ValueError, sqlite3.Error) as exc:
            self._send_json({"error": str(exc)}, 400)

    def _handle_manju_collect_titles_action(self) -> None:
        try:
            body = self._read_json_body(16 * 1024)
            action = str(body.get("action") or "").strip().lower()
            if action != "clear":
                raise ManjuCollectError("unsupported collect titles action")
            site_id = str(body.get("site_id") or "").strip()
            settings = load_settings()
            site = _site_by_id(settings, site_id)
            if site is None:
                raise ManjuCollectError("请选择采集站点")
            if not site_has_capability(site, COLLECTION_CAPABILITY):
                raise ManjuCollectError("该站点未开启采集能力")
            channels_raw = body.get("channels")
            if channels_raw is None:
                channels_raw = []
            if not isinstance(channels_raw, list):
                raise ManjuCollectError("channels must be a list")
            allowed = set(channels_for_site(site_id))
            if not allowed:
                raise ManjuCollectError("该站点未配置采集频道")
            clean_channels = [
                str(item).strip().lower()
                for item in channels_raw
                if str(item).strip()
            ]
            if clean_channels and any(item not in allowed for item in clean_channels):
                raise ManjuCollectError(
                    f"该站点频道须为: {', '.join(channels_for_site(site_id))}"
                )
            configured = set(channels_for_site(site_id))
            store = manju_collect_store()
            # Selecting every configured channel (or none) wipes the whole site,
            # including legacy kinds left from older cross-wired collects.
            if not clean_channels or set(clean_channels) >= configured:
                result = store.delete_titles(site_id=site_id, channels=None)
            else:
                result = store.delete_titles(site_id=site_id, channels=clean_channels)
            self._send_json({"ok": True, **result})
        except (ManjuCollectError, TypeError, ValueError, sqlite3.Error) as exc:
            self._send_json({"error": str(exc)}, 400)

    def _handle_manju_collect_jobs_create(self) -> None:
        try:
            body = self._read_json_body(16 * 1024)
            site_id = str(body.get("site_id") or "").strip()
            settings = load_settings()
            site = _site_by_id(settings, site_id)
            if site is None or not site.get("enabled"):
                raise ManjuCollectError("请选择已启用的采集站点")
            if not site_has_capability(site, COLLECTION_CAPABILITY):
                raise ManjuCollectError("该站点未开启采集能力")
            channels = body.get("channels") or []
            if not isinstance(channels, list):
                raise ManjuCollectError("channels must be a list")
            clean_channels = _validate_job_channels(site_id, [str(item) for item in channels])
            store = manju_collect_store()
            site_types = (
                site.get("content_types") if isinstance(site.get("content_types"), list) else []
            )
            default_type = str(site_types[0]) if site_types else "tv"
            job = store.create_job(
                site_id=site_id,
                content_type=str(body.get("content_type") or default_type),
                mode=str(body.get("mode") or "list"),
                channels=clean_channels,
                interval_min=float(body.get("interval_min", 1)),
                interval_max=float(body.get("interval_max", 3)),
                pause_every=int(body.get("pause_every", 0) or 0),
                pause_seconds=float(body.get("pause_seconds", 30) or 0),
                save_images=bool(body.get("save_images")),
                force_detail=bool(body.get("force_detail")),
                max_pages=int(body.get("max_pages", 0) or 0),
            )
            start_job(str(job["id"]), list_origin=_job_list_origin(site, site_id))
            self._send_json({"ok": True, "job": store.get_job(str(job["id"]))})
        except (ManjuCollectError, TypeError, ValueError, sqlite3.Error) as exc:
            self._send_json({"error": str(exc)}, 400)

    def _handle_manju_collect_jobs_action(self) -> None:
        try:
            body = self._read_json_body(16 * 1024)
            action = str(body.get("action") or "").strip().lower()
            job_id = str(body.get("id") or "").strip()
            if not job_id:
                raise ManjuCollectError("job id is required")
            store = manju_collect_store()
            if action == "cancel":
                cancel_job(job_id)
                self._send_json({"ok": True, "job": store.get_job(job_id)})
                return
            if action == "pause":
                pause_job(job_id)
                self._send_json({"ok": True, "job": store.get_job(job_id)})
                return
            if action == "resume":
                existing = store.get_job(job_id)
                site_id = str(existing.get("site_id") or "")
                settings = load_settings()
                site = _site_by_id(settings, site_id)
                if site is None:
                    raise ManjuCollectError("采集站点不存在或已移除")
                resume_job(job_id, list_origin=_job_list_origin(site, site_id))
                self._send_json({"ok": True, "job": store.get_job(job_id)})
                return
            if action == "delete":
                delete_job(job_id)
                self._send_json({"ok": True, "deleted": True, "id": job_id})
                return
            if action == "update":
                channels = body.get("channels")
                if channels is not None and not isinstance(channels, list):
                    raise ManjuCollectError("channels must be a list")
                existing = store.get_job(job_id)
                clean_channels = None
                if channels is not None:
                    clean_channels = _validate_job_channels(
                        str(existing.get("site_id") or ""),
                        [str(item) for item in channels],
                    )
                job = store.update_job_settings(
                    job_id,
                    content_type=(
                        str(body["content_type"]) if "content_type" in body else None
                    ),
                    channels=clean_channels,
                    interval_min=(
                        float(body["interval_min"]) if "interval_min" in body else None
                    ),
                    interval_max=(
                        float(body["interval_max"]) if "interval_max" in body else None
                    ),
                    pause_every=(
                        int(body["pause_every"]) if "pause_every" in body else None
                    ),
                    pause_seconds=(
                        float(body["pause_seconds"]) if "pause_seconds" in body else None
                    ),
                    save_images=(
                        bool(body["save_images"]) if "save_images" in body else None
                    ),
                    force_detail=(
                        bool(body["force_detail"]) if "force_detail" in body else None
                    ),
                    max_pages=int(body["max_pages"]) if "max_pages" in body else None,
                )
                self._send_json({"ok": True, "job": job})
                return
            if action == "get":
                self._send_json({"ok": True, "job": store.get_job(job_id)})
                return
            raise ManjuCollectError("unsupported collect action")
        except (ManjuCollectError, TypeError, ValueError, sqlite3.Error) as exc:
            self._send_json({"error": str(exc)}, 400)
