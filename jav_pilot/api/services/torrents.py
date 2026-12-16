"""qBittorrent submission helpers and torrent history caching."""

from __future__ import annotations

import hmac
import sqlite3
from collections.abc import Callable
from dataclasses import replace

from ...config.app_config import AppConfig, QbittorrentConfig
from ...config.settings import load_settings
from ...core.catalog_code import canonical_catalog_code
from ...media_metadata.manager import MediaMetadataConfig, MediaMetadataError
from ...media_metadata.store import MediaMetadataStoreError
from ...torrent.inputs import (
    DownloadInputError,
    ParsedDownloadBatch,
    ParsedDownloadInput,
    enrich_download_inputs_from_probe,
)
from ...torrent.magnet import parse_magnet
from ...torrent.magnet_probe import MagnetProbeConflictError
from ...torrent.organizer import apply_organizer
from ...torrent.pt_import import (
    PtImportError,
    expand_pt_import_urls,
    import_pt_torrent_url,
    merge_pt_tags,
    parse_pt_download_urls,
)
from ...torrent.pt_lane import PT_TAG
from ...torrent.qbittorrent import (
    TORRENT_HISTORY_MAX_TASKS,
    AddDownloadRequest,
    DownloaderError,
    QbittorrentClient,
)
from .. import state
from .media import media_metadata_manager


def history_categories(config: QbittorrentConfig) -> tuple[str, ...]:
    """Categories Pilot owns: every media-library profile, falling back to primary."""
    profiles = list(config.libraries) if config.libraries else [config.primary()]
    categories: list[str] = []
    seen: set[str] = set()
    for profile in profiles:
        category = str(profile.category or "").strip()
        if not category or category in seen:
            continue
        seen.add(category)
        categories.append(category)
    if not categories:
        primary = str(config.category or "").strip()
        if primary:
            categories.append(primary)
    return tuple(categories)


def _torrent_history_cache_key(
    config: QbittorrentConfig,
) -> tuple[str, ...]:
    public = config.public_dict()
    credential_fingerprint = hmac.digest(
        state.TORRENT_HISTORY_CACHE_CREDENTIAL_SALT,
        f"{config.username}\0{config.password}".encode("utf-8"),
        "sha256",
    ).hex()
    return (
        "qb-history",
        str(public.get("url") or ""),
        str(public.get("username") or ""),
        ",".join(history_categories(config)),
        credential_fingerprint,
    )


def torrent_history_snapshot(
    config: QbittorrentConfig,
) -> tuple[dict[str, object], ...]:
    key = _torrent_history_cache_key(config)
    cached = state.TORRENT_HISTORY_CACHE.get(key)
    if cached is not None:
        return cached
    with state.TORRENT_HISTORY_CACHE_LOCK:
        cached = state.TORRENT_HISTORY_CACHE.get(key)
        if cached is not None:
            return cached
        categories = history_categories(config)
        if not categories:
            raise DownloaderError(
                "qBittorrent category must be configured before listing downloads"
            )
        client = QbittorrentClient(config)
        # Cap each category so multi-library installs stay within the global budget.
        per_category = max(1, TORRENT_HISTORY_MAX_TASKS // len(categories))
        merged: list[dict[str, object]] = []
        seen_hashes: set[str] = set()
        for category in categories:
            page = client.list_torrent_history(
                category=category,
                max_tasks=per_category,
            )
            for task in page:
                info_hash = str(task.get("hash") or "").strip().lower()
                if not info_hash or info_hash in seen_hashes:
                    continue
                seen_hashes.add(info_hash)
                merged.append(task)
        tasks = tuple(merged)
        state.TORRENT_HISTORY_CACHE.set(key, tasks)
        return tasks


def invalidate_torrent_history_cache() -> None:
    with state.TORRENT_HISTORY_CACHE_LOCK:
        state.TORRENT_HISTORY_CACHE.clear()


def download_metadata_code(result: dict[str, object]) -> object | None:
    for key in ("code", "canonical_code"):
        value = result.get(key)
        if canonical_catalog_code(value, max_length=40) is not None:
            return value
    return None


def import_download_request(
    item: ParsedDownloadInput,
    *,
    library_id: str = "",
) -> AddDownloadRequest:
    display_name = (
        item.torrent_name
        or item.magnet.display_name
        or item.catalog_code
        or item.magnet.info_hash
    )
    result: dict[str, object] = {
        "title": display_name,
        "sources": [],
    }
    if item.catalog_code is not None:
        result["code"] = item.catalog_code
        result["canonical_code"] = item.catalog_code
    magnet_info = item.magnet.to_dict()
    magnet_info["source_id"] = "manual-import"
    return AddDownloadRequest(
        magnet=item.magnet.uri,
        name=display_name,
        library_id=str(library_id or "").strip().lower(),
        auto_organize=True,
        result=result,
        magnet_info=magnet_info,
    )


def enrich_import_batch_from_probe(
    batch: ParsedDownloadBatch,
    probe: dict[str, object],
) -> ParsedDownloadBatch:
    if probe.get("purpose") != "metadata":
        raise DownloadInputError("probe does not belong to a metadata inspection")
    status = str(probe.get("status") or "")
    if status in {"queued", "running", "cleaning", "cancelling"}:
        raise MagnetProbeConflictError("metadata inspection is not finished")
    if status not in {"complete", "failed", "cancelled"}:
        raise DownloadInputError("metadata inspection status is invalid")
    probe_items = probe.get("items")
    if not isinstance(probe_items, list):
        raise DownloadInputError("metadata inspection result is invalid")
    batch_hashes = {item.magnet.info_hash for item in batch.items}
    probe_hashes = {
        str(item.get("info_hash") or "").strip().lower()
        for item in probe_items
        if isinstance(item, dict)
    }
    if probe_hashes != batch_hashes:
        raise DownloadInputError(
            "metadata inspection does not match the download input"
        )
    cleanup = probe.get("cleanup")
    if not isinstance(cleanup, dict) or not isinstance(cleanup.get("status"), str):
        raise DownloadInputError("metadata inspection cleanup result is invalid")
    if cleanup["status"] not in {"complete", "not_required"}:
        raise MagnetProbeConflictError("metadata inspection cleanup is incomplete")
    return enrich_download_inputs_from_probe(batch, probe_items)


def submit_qb_download(
    request: AddDownloadRequest,
    *,
    client: QbittorrentClient | None = None,
    settings: dict[str, object] | None = None,
    register_metadata: bool = True,
) -> dict[str, object]:
    organize_match = None
    if request.auto_organize:
        request, organize_match = apply_organizer(
            request,
            load_settings() if settings is None else settings,
        )
    metadata_code = download_metadata_code(request.result)
    before_submit: Callable[[str], None] | None = None
    metadata_registered: bool | None = None
    if metadata_code is not None and register_metadata:

        def persist_metadata(info_hash: str) -> None:
            nonlocal metadata_registered
            metadata_registered = enqueue_qb_metadata(info_hash, metadata_code)

        before_submit = persist_metadata
    downloader = client or QbittorrentClient(AppConfig.from_env().qbittorrent)
    parsed_magnet = parse_magnet(request.magnet)
    thread_ids = parsed_magnet.params.get("x.98tang")
    if thread_ids is not None or request.magnet_info.get("source_id") == "98tang":
        # Fail closed, including stale search results, rejected files and qB errors.
        if not thread_ids or len(thread_ids) != 1:
            raise DownloaderError("98堂帖子标识丢失，请刷新搜索结果后重试")
        from ...indexers.forum98 import download_torrent

        torrent = download_torrent(thread_ids[0], parsed_magnet.info_hash)
        result = downloader.add_torrent_file(
            torrent.body, request, before_submit=before_submit, filename=torrent.filename
        )
        result["mode"] = "torrent_file"
        if torrent.video is not None:
            result["torrent_video"] = torrent.video.to_dict()
    else:
        result = None
        try:
            from ...torrent.private_cache import load_torrent

            listing_values = parsed_magnet.params.get("x.ptlisting") or []
            listing_id = str(listing_values[0] or "").strip() if listing_values else None
            cached = load_torrent(parsed_magnet.info_hash, listing_id=listing_id)
            if cached:
                tagged = replace(request, tags=merge_pt_tags(request.tags or downloader.config.tags))
                result = downloader.add_torrent_file(
                    cached, tagged, before_submit=before_submit
                )
        except Exception:
            result = None
        if result is None:
            result = downloader.add_magnet(request, before_submit=before_submit)
    invalidate_torrent_history_cache()
    if organize_match:
        result["organize"] = organize_match
    if (
        metadata_code is not None
        and register_metadata
        and metadata_registered is not True
    ):
        result["metadata_warning"] = (
            "Automatic metadata registration failed; scan the media library "
            "after the download completes"
        )
    return result


def enqueue_qb_metadata(info_hash: str, code: object) -> bool:
    try:
        media_metadata_manager().enqueue_qb(info_hash, code)
    except (
        MediaMetadataError,
        MediaMetadataStoreError,
        OSError,
        sqlite3.Error,
    ):
        return False
    return True


def discard_incomplete_qb_metadata(info_hash: str) -> bool:
    try:
        config = MediaMetadataConfig.from_env()
        if not config.enabled:
            return True
        media_metadata_manager(config).discard_qb(
            (info_hash,),
            delete_files=False,
        )
    except (
        MediaMetadataError,
        MediaMetadataStoreError,
        OSError,
        sqlite3.Error,
    ):
        return False
    return True


def delete_qb_with_metadata(
    client: QbittorrentClient,
    info_hashes: tuple[str, ...],
    *,
    delete_files: bool,
) -> tuple[dict[str, object], int | None]:
    try:
        config = MediaMetadataConfig.from_env()
        if not config.enabled:
            return (
                client.torrent_action(
                    "delete",
                    info_hashes,
                    delete_files=delete_files,
                ),
                0,
            )
        manager = media_metadata_manager(config)
    except (
        MediaMetadataError,
        MediaMetadataStoreError,
        OSError,
        sqlite3.Error,
    ):
        return (
            client.torrent_action(
                "delete",
                info_hashes,
                delete_files=delete_files,
            ),
            None,
        )
    return manager.delete_qb(
        client,
        info_hashes,
        delete_files=delete_files,
    )


def preview_pt_url_imports(text: object) -> dict[str, object]:
    """Expand RSS / torrent URLs and parse torrents without adding to qB."""
    urls = expand_pt_import_urls(text)
    items: list[dict[str, object]] = []
    ready = 0
    failed = 0
    for url in urls:
        try:
            parsed = import_pt_torrent_url(url)
            ready += 1
            items.append(
                {
                    "url": url,
                    "info_hash": parsed["info_hash"],
                    "display_name": parsed["display_name"],
                    "exact_length": parsed.get("exact_length"),
                    "status": "ready",
                }
            )
        except (PtImportError, ValueError) as exc:
            failed += 1
            items.append(
                {
                    "url": url,
                    "status": "failed",
                    "error": str(exc),
                }
            )
    return {
        "ok": failed == 0 and ready > 0,
        "tag": PT_TAG,
        "count": ready,
        "failed": failed,
        "items": items,
    }


def submit_pt_url_imports(
    text: object = None,
    *,
    urls: object = None,
    items: object = None,
    library_id: str | None = None,
    client: QbittorrentClient | None = None,
    settings: dict[str, object] | None = None,
) -> dict[str, object]:
    selected = _selected_pt_import_targets(text=text, urls=urls, items=items)
    downloader = client or QbittorrentClient(AppConfig.from_env().qbittorrent)
    profile = downloader.config.library(library_id=library_id)
    loaded_settings = load_settings() if settings is None else settings
    results: list[dict[str, object]] = []
    added = 0
    failed = 0
    for target in selected:
        url = target["url"]
        try:
            parsed = import_pt_torrent_url(url, info_hash=target.get("info_hash"))
            request = AddDownloadRequest(
                magnet=str(parsed["magnet"]),
                name=str(parsed["display_name"]),
                library_id=profile.id,
                tags=merge_pt_tags(profile.tags),
                auto_organize=True,
                result={
                    "title": parsed["display_name"],
                    "sources": [{"source_id": "pt-import", "uri": url}],
                },
                magnet_info={
                    "info_hash": parsed["info_hash"],
                    "display_name": parsed["display_name"],
                    "source_id": "pt-import",
                    "uri": parsed["magnet"],
                },
            )
            outcome = submit_qb_download(
                request,
                client=downloader,
                settings=loaded_settings,
            )
            added += 1
            results.append(
                {
                    "url": url,
                    "info_hash": parsed["info_hash"],
                    "display_name": parsed["display_name"],
                    "status": "added",
                    "tags": merge_pt_tags(downloader.config.tags),
                    "mode": outcome.get("mode"),
                }
            )
        except (PtImportError, DownloaderError, ValueError) as exc:
            failed += 1
            results.append(
                {
                    "url": url,
                    "status": "failed",
                    "error": str(exc),
                }
            )
    return {
        "ok": failed == 0,
        "tag": PT_TAG,
        "added": added,
        "failed": failed,
        "items": results,
    }


def _selected_pt_import_targets(
    *,
    text: object = None,
    urls: object = None,
    items: object = None,
) -> list[dict[str, str]]:
    if items is not None:
        if not isinstance(items, list) or not items:
            raise PtImportError("No PT download items were selected")
        selected: list[dict[str, str]] = []
        seen: set[str] = set()
        for raw in items:
            if not isinstance(raw, dict):
                raise PtImportError("PT download item is invalid")
            url = str(raw.get("url") or "").strip()
            if not url:
                raise PtImportError("PT download URL is invalid")
            parse_pt_download_urls(url)
            if url in seen:
                continue
            seen.add(url)
            info_hash = str(raw.get("info_hash") or "").strip().lower()
            entry = {"url": url}
            if info_hash:
                entry["info_hash"] = info_hash
            selected.append(entry)
        if not selected:
            raise PtImportError("No PT download items were selected")
        return selected
    if urls is None:
        return [{"url": url} for url in expand_pt_import_urls(text)]
    if not isinstance(urls, list) or not urls:
        raise PtImportError("No PT download URLs were selected")
    lines: list[str] = []
    for raw in urls:
        if not isinstance(raw, str):
            raise PtImportError("PT download URL is invalid")
        line = raw.strip()
        if line:
            lines.append(line)
    return [{"url": url} for url in parse_pt_download_urls("\n".join(lines))]
