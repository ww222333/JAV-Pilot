"""JAVDAY category boards from the configured online-watch site sections.

JAVDAY does not publish a separate hot chart; its category pages already order
works by site freshness. Expose those sections as ranking categories so the
/rankings page can browse them with the same work shortcuts as other boards.
"""

from __future__ import annotations

from ...web_download.providers import WebDownloadProviderError
from ...watching.javday import SECTIONS, normalize_section
from .common import MAX_ITEMS, Item, RankingError, RankingRequest, work_item

SOURCE_ID = "ranking-javday"
_MAX_PAGES = 5

# Skip the mixed homepage and manju-only AI face-swap (that feed lives on 漫剧榜).
CATEGORIES: tuple[tuple[str, str], ...] = tuple(
    (section_id, label)
    for section_id, label, _path in SECTIONS
    if section_id not in {"home", "aiav"}
)


def javday_scope() -> str:
    try:
        from ...watching.catalog import enabled_site

        return str(enabled_site("javday")["base_url"])
    except Exception:  # noqa: BLE001 - disabled or misconfigured site
        return ""


def works(request: RankingRequest) -> list[Item]:
    from ...watching.catalog import browse

    section = normalize_section(request.category)
    if section not in {item[0] for item in CATEGORIES}:
        raise RankingError("ranking request is invalid", code="invalid")
    section_label = next(label for section_id, label in CATEGORIES if section_id == section)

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
                        subtitle=section_label,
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
        raise RankingError("JAVDAY ranking is temporarily unavailable", code="unavailable") from exc
    except WebDownloadProviderError as exc:
        code = str(getattr(exc, "code", "") or "unavailable")
        if code == "challenge_active":
            raise RankingError("JAVDAY requires verification", code="unavailable") from exc
        raise RankingError("JAVDAY ranking is temporarily unavailable", code="unavailable") from exc

    if not items:
        raise RankingError("JAVDAY ranking page had no works", code="unavailable")
    return items
