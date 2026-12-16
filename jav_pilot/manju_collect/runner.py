"""Background runner for manju list/detail collection jobs."""

from __future__ import annotations

import json
import logging
import random
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ..config.settings import site_use_proxy
from ..indexers.manju_cover_crypto import (
    image_content_type,
    looks_like_image,
    maybe_decrypt_manju_cover,
)
from ..net.proxy_policy import urllib_proxy_handler
from ..translation.chinese import to_simplified
from . import forum98
from .parser import (
    DEFAULT_LIST_ORIGIN,
    list_page_url,
    merge_detail_with_api,
    parse_detail_html,
    parse_list_html,
)
from .sites import SIMPLIFY_TEXT_SITE_IDS, SKIP_DESCRIPTION_SITE_IDS
from .store import ManjuCollectError, ManjuCollectStore, manju_collect_store

LOGGER = logging.getLogger(__name__)
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
_LOCK = threading.Lock()
_ACTIVE: dict[str, ManjuCollectRunner] = {}


class ManjuCollectRunner:
    def __init__(
        self,
        job_id: str,
        *,
        store: ManjuCollectStore | None = None,
        list_origin: str = DEFAULT_LIST_ORIGIN,
    ) -> None:
        self.job_id = job_id
        self.store = store or manju_collect_store()
        self.list_origin = list_origin.rstrip("/")
        self._cancel = threading.Event()
        self._hold = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._hold.clear()
        self._thread = threading.Thread(
            target=self._run_safe, name=f"manju-collect-{self.job_id[:8]}", daemon=True
        )
        self._thread.start()

    def cancel(self) -> None:
        self._hold.clear()
        self._cancel.set()

    def pause(self) -> None:
        self._hold.set()

    def resume_hold(self) -> None:
        self._hold.clear()

    def _wait_hold(self) -> None:
        if not self._hold.is_set() or self._cancel.is_set():
            return
        self.store.update_job(
            self.job_id, status="paused", progress_message="用户暂停"
        )
        while self._hold.is_set() and not self._cancel.is_set():
            self._cancel.wait(0.4)
        if not self._cancel.is_set():
            self.store.update_job(
                self.job_id, status="running", progress_message="继续采集"
            )

    def _run_safe(self) -> None:
        try:
            self._run()
        except Exception as exc:  # noqa: BLE001 - surface any worker failure
            LOGGER.exception("manju collect job %s failed", self.job_id)
            try:
                self.store.update_job(
                    self.job_id, status="failed", error=str(exc)[:400]
                )
            except ManjuCollectError:
                pass
        finally:
            with _LOCK:
                _ACTIVE.pop(self.job_id, None)

    def _run(self) -> None:
        job = self.store.update_job(self.job_id, status="running", progress_message="启动中")
        request_count = 0
        if job["mode"] == "list":
            request_count = self._run_list(job, request_count)
        else:
            request_count = self._run_detail(job, request_count)
        if self._cancel.is_set():
            self.store.update_job(
                self.job_id,
                status="cancelled",
                progress_message=f"已取消（请求 {request_count} 次）",
            )
            return
        self.store.update_job(
            self.job_id,
            status="completed",
            progress_message=f"完成（请求 {request_count} 次）",
        )

    def _run_list(self, job: dict[str, object], request_count: int) -> int:
        channels = list(job["channels"])  # type: ignore[arg-type]
        max_pages = int(job["max_pages"] or 0)
        done = 0
        # Unknown total: estimate one page per channel until we learn more.
        total_estimate = max(1, len(channels))
        self.store.update_job(self.job_id, progress_total=total_estimate, progress_done=0)
        for channel in channels:
            if self._cancel.is_set():
                break
            page = 1
            seen_ids: set[str] = set()
            while True:
                self._wait_hold()
                if self._cancel.is_set():
                    break
                job = self.store.get_job(self.job_id)
                max_pages = int(job["max_pages"] or 0)
                if max_pages and page > max_pages:
                    break
                site_id = str(job.get("site_id") or "")
                url = list_page_url(
                    channel, page, origin=self.list_origin, site_id=site_id
                )
                self.store.update_job(
                    self.job_id,
                    progress_message=f"列表 {channel} 第 {page} 页",
                    progress_total=max(total_estimate, done + 1),
                )
                html = self._fetch_text(url)
                request_count = self._after_request(job, request_count)
                parsed = parse_list_html(
                    html,
                    channel=channel,
                    origin=self.list_origin,
                    site_id=site_id,
                )
                items = list(parsed["items"])
                if not items:
                    break
                new_on_page = 0
                for item in items:
                    external_id = str(item.get("external_id") or "")
                    if not external_id or external_id in seen_ids:
                        continue
                    seen_ids.add(external_id)
                    new_on_page += 1
                    cover_local = ""
                    if bool(job["save_images"]) and item.get("cover_url"):
                        cover_local = self._save_cover(
                            str(job["site_id"]),
                            channel,
                            external_id,
                            str(item["cover_url"]),
                        )
                        request_count = self._after_request(job, request_count)
                    title = str(item.get("title") or "")
                    episode_text = str(item.get("episode_text") or "")
                    tags = [str(tag) for tag in list(item.get("tags") or ())]
                    if site_id in SIMPLIFY_TEXT_SITE_IDS:
                        title = to_simplified(title)
                        episode_text = to_simplified(episode_text)
                        tags = [to_simplified(tag) for tag in tags]
                    self.store.upsert_title(
                        site_id=str(job["site_id"]),
                        content_type=forum98.TYPES[channel] if site_id == "98tang" else str(job.get("content_type") or "tv"),
                        content_kind=channel,
                        external_id=external_id,
                        title=title,
                        cover_url=str(item.get("cover_url") or ""),
                        cover_local_path=cover_local,
                        score=str(item.get("score") or ""),
                        episode_text=episode_text,
                        views=str(item.get("views") or ""),
                        tags=tags,
                        detail_url=str(item.get("detail_url") or ""),
                        list_payload=dict(item),
                    )
                    done += 1
                    self.store.update_job(self.job_id, progress_done=done)
                next_hint = parsed.get("next_page")
                if site_id == "98tang" and next_hint is None:
                    break
                if new_on_page == 0:
                    break
                page += 1
                if max_pages and page > max_pages:
                    break
                if isinstance(next_hint, int) and page > int(next_hint):
                    break
                total_estimate = max(total_estimate, done + len(channels))
        self.store.update_job(self.job_id, progress_done=done, progress_total=max(done, 1))
        return request_count

    def _run_detail(self, job: dict[str, object], request_count: int) -> int:
        channels = list(job["channels"])  # type: ignore[arg-type]
        rows = self.store.titles_for_detail(
            site_id=str(job["site_id"]),
            channels=channels,
            content_type="" if job["site_id"] == "98tang" else str(job.get("content_type") or ""),
            force=bool(job["force_detail"]),
        )
        total = len(rows)
        self.store.update_job(
            self.job_id,
            progress_total=total,
            progress_done=0,
            progress_message=f"详情待采 {total} 条",
        )
        done = 0
        for row in rows:
            self._wait_hold()
            if self._cancel.is_set():
                break
            job = self.store.get_job(self.job_id)
            detail_url = str(row.get("detail_url") or "")
            if not detail_url:
                continue
            self.store.update_job(
                self.job_id,
                progress_message=f"详情 {row.get('title') or row.get('external_id')}",
            )
            # Prefer the job's site origin so detail stays on the same brand domain.
            forum = job["site_id"] == "98tang"
            fetch_url = forum98.thread_url(str(row["external_id"])) if forum else detail_url
            path = urlsplit(detail_url).path
            if not forum and path.startswith(
                (
                    "/video/",
                    "/drama/",
                    "/drama-library/",
                    "/duanju/",
                    "/manju/",
                    "/detail/",
                    "/videos/",
                )
            ):
                fetch_url = f"{self.list_origin}{path}"
            html = self._fetch_text(fetch_url)
            request_count = self._after_request(job, request_count)
            if forum:
                detail = forum98.parse_detail(html, str(row["content_kind"]))
            else:
                detail = parse_detail_html(html, detail_url=fetch_url)
            # Manju sites expose per-episode titles on /api/videos/{id}; HTML often
            # only has numbered buttons.
            video_id = str(detail.get("external_id") or row.get("external_id") or "")
            if not forum and video_id.isdigit():
                api_data = self._fetch_video_api(video_id)
                request_count = self._after_request(job, request_count)
                if api_data:
                    detail = merge_detail_with_api(detail, api_data)
            cover_local = str(row.get("cover_local_path") or "")
            cover_url = str(detail.get("cover_url") or row.get("cover_url") or "")
            if bool(job["save_images"]) and cover_url and not cover_local:
                cover_local = self._save_cover(
                    str(job["site_id"]),
                    str(row["content_kind"]),
                    str(row["external_id"]),
                    cover_url,
                )
                request_count = self._after_request(job, request_count)
            site_id = str(job["site_id"])
            title = str(detail.get("title") or row.get("title") or "")
            description = str(detail.get("description") or "")
            # JAVDAY has no real plot; do not keep og:description chrome.
            if site_id in SKIP_DESCRIPTION_SITE_IDS:
                description = ""
                detail = {**detail, "description": ""}
            episode_text = str(
                detail.get("episode_text") or row.get("episode_text") or ""
            )
            tags = [str(tag) for tag in list(detail.get("tags") or row.get("tags") or [])]
            episodes = list(detail.get("episodes") or [])
            if site_id in SIMPLIFY_TEXT_SITE_IDS:
                title = to_simplified(title)
                description = to_simplified(description)
                episode_text = to_simplified(episode_text)
                tags = [to_simplified(tag) for tag in tags]
                episodes = [
                    {
                        **dict(item),
                        "title": to_simplified(str(item.get("title") or "")),
                    }
                    if isinstance(item, dict)
                    else item
                    for item in episodes
                ]
                detail = {**detail, "episodes": episodes, "episode_text": episode_text}
            self.store.upsert_title(
                site_id=site_id,
                content_type=forum98.TYPES[str(row["content_kind"])] if forum else str(
                    job.get("content_type") or row.get("content_type") or "tv"
                ),
                content_kind=str(row["content_kind"]),
                external_id=str(row["external_id"]),
                title=title,
                cover_url=cover_url,
                cover_local_path=cover_local,
                episode_text=episode_text,
                tags=tags,
                detail_url=fetch_url,
                description=description,
                detail_payload=dict(detail),
                mark_detail=True,
            )
            done += 1
            self.store.update_job(self.job_id, progress_done=done)
        return request_count

    def _after_request(self, job: dict[str, object], request_count: int) -> int:
        request_count += 1
        self._wait_hold()
        if self._cancel.is_set():
            return request_count
        latest = self.store.get_job(self.job_id)
        low = float(latest["interval_min"])
        high = float(latest["interval_max"])
        delay = random.uniform(low, high) if high > 0 else 0.0
        if delay > 0 and not self._cancel.wait(delay):
            pass
        self._wait_hold()
        pause_every = int(latest["pause_every"] or 0)
        pause_seconds = float(latest["pause_seconds"] or 0)
        if (
            pause_every > 0
            and pause_seconds > 0
            and request_count % pause_every == 0
            and not self._cancel.is_set()
            and not self._hold.is_set()
        ):
            self.store.update_job(
                self.job_id,
                status="paused",
                progress_message=f"限速暂停 {pause_seconds:.0f}s（已请求 {request_count}）",
            )
            self._cancel.wait(pause_seconds)
            if not self._cancel.is_set() and not self._hold.is_set():
                self.store.update_job(self.job_id, status="running")
        return request_count

    def _opener_for_site(self, site_id: str) -> urllib.request.OpenerDirector:
        return urllib.request.build_opener(
            urllib_proxy_handler(use_proxy=site_use_proxy(site_id))
        )

    def _fetch_text(self, url: str) -> str:
        if self.store.get_job(self.job_id)["site_id"] == "98tang":
            from ..net.site_fetch import fetch_browser_text
            return fetch_browser_text(
                url, timeout=40, max_bytes=8 * 1024 * 1024, allowed_origins=(forum98.ORIGIN,)
            )
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": _UA,
                "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
                "Referer": f"{self.list_origin}/",
            },
        )
        job = self.store.get_job(self.job_id)
        opener = self._opener_for_site(str(job.get("site_id") or ""))
        try:
            with opener.open(request, timeout=30) as response:
                raw = response.read(8 * 1024 * 1024)
                charset = response.headers.get_content_charset() or "utf-8"
        except urllib.error.HTTPError as exc:
            raise ManjuCollectError(f"upstream HTTP {exc.code} for {url}") from exc
        except urllib.error.URLError as exc:
            raise ManjuCollectError(f"upstream request failed: {exc.reason}") from exc
        return raw.decode(charset, errors="replace")

    def _fetch_video_api(self, video_id: str) -> dict[str, object] | None:
        """Best-effort JSON detail; empty on miss so HTML episodes still apply."""
        url = f"{self.list_origin}/api/videos/{video_id}"
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": _UA,
                "Accept": "application/json",
                "Referer": f"{self.list_origin}/",
            },
        )
        job = self.store.get_job(self.job_id)
        opener = self._opener_for_site(str(job.get("site_id") or ""))
        try:
            with opener.open(request, timeout=30) as response:
                raw = response.read(2 * 1024 * 1024)
                charset = response.headers.get_content_charset() or "utf-8"
            payload = json.loads(raw.decode(charset, errors="replace"))
        except (
            urllib.error.HTTPError,
            urllib.error.URLError,
            TimeoutError,
            OSError,
            ValueError,
            TypeError,
        ):
            return None
        if not isinstance(payload, dict) or payload.get("status") != 1:
            return None
        data = payload.get("data")
        return data if isinstance(data, dict) else None

    def _save_cover(
        self, site_id: str, channel: str, external_id: str, cover_url: str
    ) -> str:
        if site_id == "98tang":
            from ..search.cover_proxy import CoverRequestError, CoverUpstreamError, fetch_cover

            try:
                body = fetch_cover(site_id, cover_url, max_bytes=6 * 1024 * 1024).body
            except (CoverRequestError, CoverUpstreamError):
                return ""
        else:
            request = urllib.request.Request(
                cover_url,
                headers={
                    "User-Agent": _UA,
                    "Accept": "image/*,*/*;q=0.8",
                    "Referer": f"{self.list_origin}/",
                },
            )
            opener = self._opener_for_site(site_id)
            try:
                with opener.open(request, timeout=30) as response:
                    body = response.read(6 * 1024 * 1024)
            except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError):
                return ""
        if not body:
            return ""
        host = urlsplit(cover_url).hostname or ""
        decrypted = maybe_decrypt_manju_cover(body, host=host)
        if decrypted is not None:
            body, content_type = decrypted
        elif looks_like_image(body):
            content_type = image_content_type(body)
        else:
            # Ciphertext that failed to decrypt — do not persist unusable bytes.
            return ""
        suffix = ".jpg"
        if "png" in content_type:
            suffix = ".png"
        elif "webp" in content_type:
            suffix = ".webp"
        folder = self.store.covers_dir / site_id / channel
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{external_id}{suffix}"
        path.write_bytes(body)
        return str(path)


def start_job(job_id: str, *, list_origin: str = DEFAULT_LIST_ORIGIN) -> ManjuCollectRunner:
    with _LOCK:
        existing = _ACTIVE.get(job_id)
        if existing is not None:
            return existing
        runner = ManjuCollectRunner(job_id, list_origin=list_origin)
        _ACTIVE[job_id] = runner
    runner.start()
    return runner


def cancel_job(job_id: str) -> bool:
    with _LOCK:
        runner = _ACTIVE.get(job_id)
    if runner is None:
        store = manju_collect_store()
        job = store.get_job(job_id)
        if job["status"] in {"pending", "running", "paused"}:
            store.update_job(job_id, status="cancelled", progress_message="已取消")
            return True
        return False
    runner.cancel()
    return True


def pause_job(job_id: str) -> bool:
    store = manju_collect_store()
    job = store.get_job(job_id)
    with _LOCK:
        runner = _ACTIVE.get(job_id)
    if runner is not None and runner._thread and runner._thread.is_alive():
        runner.pause()
        store.update_job(job_id, status="paused", progress_message="用户暂停")
        return True
    if job["status"] == "running":
        store.update_job(job_id, status="paused", progress_message="用户暂停")
        return True
    raise ManjuCollectError("只有运行中的任务可以暂停")


def resume_job(job_id: str, *, list_origin: str = DEFAULT_LIST_ORIGIN) -> bool:
    store = manju_collect_store()
    job = store.get_job(job_id)
    with _LOCK:
        runner = _ACTIVE.get(job_id)
    if runner is not None and runner._thread and runner._thread.is_alive():
        runner.resume_hold()
        store.update_job(job_id, status="running", progress_message="继续采集")
        return True
    if job["status"] not in {"paused", "pending", "failed", "cancelled", "completed"}:
        raise ManjuCollectError("当前状态无法继续或重跑")
    store.update_job(job_id, status="pending", progress_message="准备继续", error="")
    start_job(job_id, list_origin=list_origin)
    return True


def delete_job(job_id: str) -> bool:
    cancel_job(job_id)
    with _LOCK:
        runner = _ACTIVE.pop(job_id, None)
    if runner is not None:
        runner.cancel()
    manju_collect_store().delete_job(job_id)
    return True


def get_runner(job_id: str) -> ManjuCollectRunner | None:
    with _LOCK:
        return _ACTIVE.get(job_id)


__all__ = [
    "ManjuCollectRunner",
    "cancel_job",
    "delete_job",
    "get_runner",
    "pause_job",
    "resume_job",
    "start_job",
]
