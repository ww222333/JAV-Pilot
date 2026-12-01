"""Retry a single private Torznab listing that failed during search enrichment."""

from __future__ import annotations

from ...config.settings import load_settings
from ...core.models import MagnetGroup, MagnetInfo, MagnetSourceRef
from ...indexers.torznab_private import (
    PendingPrivateTorznabIndexer,
    PrivateTorznabIndexer,
    TorznabError,
)
from ...search.engine import default_indexers, sanitize_source_error


def _magnet_group(source_id: str, magnet: MagnetInfo) -> MagnetGroup:
    exact = magnet.exact_length if isinstance(magnet.exact_length, int) else None
    if exact is not None and exact <= 0:
        exact = None
    reported = (
        magnet.reported_size_bytes
        if isinstance(magnet.reported_size_bytes, int) and magnet.reported_size_bytes > 0
        else None
    )
    return MagnetGroup(
        info_hash=magnet.info_hash,
        display_name=magnet.display_name,
        size_bytes=exact or reported,
        size_is_exact=exact is not None,
        source_refs=(
            MagnetSourceRef(
                source_id=source_id,
                uri=magnet.uri,
                display_name=magnet.display_name,
                reported_size_text=magnet.reported_size_text,
                reported_size_bytes=magnet.reported_size_bytes,
                badges=tuple(magnet.badges),
                trackers=tuple(magnet.trackers),
                reported_seeders=magnet.reported_seeders,
                reported_leechers=magnet.reported_leechers,
                reported_at=magnet.reported_at,
            ),
        ),
    )


def retry_pt_listing(
    *,
    source_id: str,
    code: str,
    listing_id: str,
) -> dict[str, object]:
    clean_source = str(source_id or "").strip()
    clean_code = str(code or "").strip()
    clean_listing = str(listing_id or "").strip()
    if not clean_source:
        raise ValueError("source_id is required")
    if not clean_code:
        raise ValueError("code is required")
    if not clean_listing:
        raise ValueError("listing_id is required")

    registry = default_indexers(load_settings())
    indexer = registry.get(clean_source)
    if isinstance(indexer, PendingPrivateTorznabIndexer):
        raise ValueError(indexer.reason or "私有 PT 索引暂不可用")
    if not isinstance(indexer, PrivateTorznabIndexer):
        raise ValueError("该来源不是可用的私有 PT 索引")

    try:
        result = indexer.retry_listing(clean_code, clean_listing)
    except TorznabError as exc:
        cleaned = sanitize_source_error(exc) or "重新解析失败"
        raise ValueError(cleaned) from None
    except Exception as exc:  # noqa: BLE001 - keep credentials out of API errors
        cleaned = sanitize_source_error(exc) or "重新解析失败，请稍后重试"
        raise ValueError(cleaned) from None

    metadata = result.metadata if isinstance(result.metadata, dict) else {}
    if result.magnets:
        magnet = _magnet_group(clean_source, result.magnets[0])
        return {
            "ok": True,
            "magnet": magnet.to_dict(),
            "excluded": None,
            "error": None,
        }

    excluded_raw = metadata.get("excluded_torrent")
    excluded: dict[str, object] | None = None
    if isinstance(excluded_raw, dict):
        excluded = {
            "source_id": clean_source,
            "title": str(excluded_raw.get("title") or result.title or "")[:500],
            "reason": str(
                excluded_raw.get("reason")
                or metadata.get("magnet_error")
                or "未能解析为可下载种子"
            )[:300],
            "listing_id": str(excluded_raw.get("listing_id") or clean_listing),
            "size_bytes": excluded_raw.get("size_bytes"),
            "seeders": excluded_raw.get("seeders"),
            "leechers": excluded_raw.get("leechers"),
            "published_at": excluded_raw.get("published_at"),
            "detail_url": excluded_raw.get("detail_url") or result.url,
        }
    reason = sanitize_source_error(metadata.get("magnet_error")) or (
        str(excluded["reason"]) if excluded else "未能解析为可下载种子"
    )
    return {
        "ok": False,
        "magnet": None,
        "excluded": excluded,
        "error": reason,
    }
