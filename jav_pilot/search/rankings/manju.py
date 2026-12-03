"""Manju / short-drama ranking boards.

JAVDAY's AI face-swap category sits here with other short-drama feeds so the
/rankings page can keep adult JAVDAY boards separate from manju browsing.
"""

from __future__ import annotations

from ...web_download.providers import WebDownloadProviderError
from ...watching.javday import normalize_section
from .common import MAX_ITEMS, Item, RankingError, RankingRequest, work_item

SOURCE_ID = "ranking-manju"
_MAX_PAGES = 5

# (category_id, label, provider, section_or_empty)
# provider ``javday`` reuses the online-watch JAVDAY section browse.
CATEGORIES: tuple[tuple[str, str, str, str], ...] = (
    ("aiav", "AI 换脸", "javday", "aiav"),
)


def manju_scope() -> str:
    try:
        from ...watching.catalog import enabled_site

        # Prefer JAVDAY origin while the board's only feed is the AI category.
        return str(enabled_site("javday")["base_url"])
    except Exception:  # noqa: BLE001 - disabled or misconfigured site
        return ""


def works(request: RankingRequest) -> list[Item]:
    from ...watching.catalog import browse

    category = str(request.category or "").strip()
    meta = next((row for row in CATEGORIES if row[0] == category), None)
    if meta is None:
        raise RankingError("ranking request is invalid", code="invalid")
    _category_id, label, provider, section = meta
    if provider != "javday":
        raise RankingError("ranking request is invalid", code="invalid")
    section = normalize_section(section)
    if section != "aiav":
        raise RankingError("ranking request is invalid", code="invalid")

    items: list[Item] = []
    page = 1
    try:
        while len(items) < MAX_ITEMS and page <= _MAX_PAGES:
            result = browse("javday", "", page, section=section)
            entries = result.get("items") or []
            if not entries:
                break
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                code = str(entry.get("code") or "").strip() or None
                title = str(entry.get("title") or code or "")[:300]
                detail_url = str(entry.get("url") or "").strip() or None
                cover = str(entry.get("cover") or "").strip() or None
                if not title and not detail_url:
                    continue
                items.append(
                    work_item(
                        len(items) + 1,
                        source_id=SOURCE_ID,
                        code=code,
                        title=title,
                        detail_url=detail_url,
                        cover=cover,
                        subtitle=label,
                    )
                )
                if len(items) >= MAX_ITEMS:
                    break
            if not result.get("has_more"):
                break
            page += 1
    except RankingError:
        raise
    except ValueError as exc:
        message = str(exc)
        if "未启用" in message:
            raise RankingError("JAVDAY source is not enabled", code="source_disabled") from exc
        raise RankingError("漫剧榜暂时不可用", code="unavailable") from exc
    except WebDownloadProviderError as exc:
        code = str(getattr(exc, "code", "") or "unavailable")
        if code == "challenge_active":
            raise RankingError("JAVDAY requires verification", code="unavailable") from exc
        raise RankingError("漫剧榜暂时不可用", code="unavailable") from exc

    if not items:
        raise RankingError("漫剧榜没有作品", code="unavailable")
    return items
