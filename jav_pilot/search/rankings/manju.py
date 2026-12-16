"""Manju / short-drama ranking boards.

Each provider is its own /rankings site under group ``manju`` so the toolbar
can show: 漫剧榜 → 站点 → 榜. JAVDAY AI face-swap lives here, not on the
adult JAVDAY board.
"""

from __future__ import annotations

import json
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from ...net.http_client import FetchError
from ...web_download.providers import WebDownloadProviderError
from ...watching.javday import normalize_section
from .common import (
    MAX_ITEMS,
    Item,
    RankingError,
    RankingRequest,
    fetch_page,
    https_url,
    work_item,
)

SOURCE_ID = "ranking-manju"
_MAX_PAGES = 5
_CRDJ91_DETAIL = (
    r"^/(?P<kind>duanju|manju)/(?P<slug>(?P<id>\d+)(?:-[^/]+)?)/?$"
)

# board_id, site label, provider id, ((category_id, label, path_or_section), ...)
MANJU_SITES: tuple[tuple[str, str, str, tuple[tuple[str, str, str], ...]], ...] = (
    (
        "manju_javday",
        "JAVDAY",
        "javday",
        (("aiav", "AI 换脸", "aiav"),),
    ),
    (
        "manju_huangdou",
        "黄豆",
        "aihuangdou",
        (
            ("hot", "热播", "/rankings/"),
            ("week", "精选", "/rankings/week/"),
            ("rising", "潜力", "/rankings/rising/"),
        ),
    ),
    (
        "manju_huangguo",
        "黄果",
        "huangguoai",
        (
            ("hot", "热播", "hot"),
            ("recommend", "推荐", "recommend"),
            ("potential", "飙升", "potential"),
        ),
    ),
    (
        "manju_crdj91",
        "91",
        "crdj91",
        (("hot", "热播", "/paihang/"),),
    ),
)

# Old single-board category ids → (board_id, category_id) for remembered views.
LEGACY_CATEGORIES: dict[str, tuple[str, str]] = {
    "aiav": ("manju_javday", "aiav"),
    "huangdou-hot": ("manju_huangdou", "hot"),
    "huangdou-week": ("manju_huangdou", "week"),
    "huangdou-rising": ("manju_huangdou", "rising"),
    "huangguo-hot": ("manju_huangguo", "hot"),
    "huangguo-recommend": ("manju_huangguo", "recommend"),
    "huangguo-potential": ("manju_huangguo", "potential"),
    "crdj91-hot": ("manju_crdj91", "hot"),
}


def manju_scope(provider: str | None = None) -> str:
    parts: list[str] = []
    wanted = {provider} if provider else {row[2] for row in MANJU_SITES}
    for site_id in wanted:
        try:
            from ...watching.catalog import enabled_site

            parts.append(f"{site_id}:{enabled_site(site_id)['base_url']}")
        except Exception:  # noqa: BLE001 - disabled or misconfigured site
            continue
    return "|".join(parts)


def works(request: RankingRequest) -> list[Item]:
    board_id = str(request.board or "").strip()
    category = str(request.category or "").strip()
    if board_id == "manju" and category in LEGACY_CATEGORIES:
        board_id, category = LEGACY_CATEGORIES[category]
    meta = next((row for row in MANJU_SITES if row[0] == board_id), None)
    if meta is None:
        raise RankingError("ranking request is invalid", code="invalid")
    _board_id, label_prefix, provider, categories = meta
    chart = next((row for row in categories if row[0] == category), None)
    if chart is None and len(categories) == 1 and not category:
        chart = categories[0]
    if chart is None:
        raise RankingError("ranking request is invalid", code="invalid")
    category_id, label, path = chart
    subtitle = f"{label_prefix} · {label}"
    if provider == "javday":
        return _javday_section(path, subtitle)
    if provider == "aihuangdou":
        return _aihuangdou_rankings(path, subtitle)
    if provider == "huangguoai":
        return _huangguoai_rankings(path, subtitle)
    if provider == "crdj91":
        return _crdj91_rankings(path, subtitle)
    raise RankingError("ranking request is invalid", code="invalid")


def _site_origin(site_id: str, *, disabled_message: str) -> str:
    from ...watching.catalog import enabled_site

    try:
        return str(enabled_site(site_id)["base_url"]).rstrip("/")
    except ValueError as exc:
        message = str(exc)
        if "未启用" in message:
            raise RankingError(disabled_message, code="source_disabled") from exc
        raise RankingError("漫剧榜暂时不可用", code="unavailable") from exc


def _javday_section(section: str, label: str) -> list[Item]:
    from ...watching.catalog import browse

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


def _aihuangdou_rankings(path: str, label: str) -> list[Item]:
    origin = _site_origin("aihuangdou", disabled_message="黄豆短剧站点未启用")
    url = urljoin(origin + "/", path.lstrip("/"))
    try:
        html = fetch_page(url)
    except FetchError as exc:
        raise RankingError("黄豆榜暂时不可用", code="unavailable") from exc

    soup = BeautifulSoup(html or "", "html.parser")
    items: list[Item] = []
    seen: set[str] = set()
    for anchor in soup.select("a[data-track-item-id][data-track-item-name]"):
        drama_id = str(anchor.get("data-track-item-id") or "").strip()
        title = str(anchor.get("data-track-item-name") or "").strip()
        if not drama_id.isdigit() or not title or drama_id in seen:
            continue
        seen.add(drama_id)
        detail_url = f"{origin}/drama/{drama_id}/"
        image = anchor.select_one("img[data-src], img[src]")
        cover = None
        if image is not None:
            cover = https_url(image.get("data-src") or image.get("src"), origin)
        items.append(
            work_item(
                len(items) + 1,
                source_id=SOURCE_ID,
                code=title,
                title=title[:300],
                detail_url=detail_url,
                cover=cover,
                subtitle=label,
            )
        )
        if len(items) >= MAX_ITEMS:
            break

    if not items:
        raise RankingError("黄豆榜没有作品", code="unavailable")
    return items


def _huangguoai_rankings(kind: str, label: str) -> list[Item]:
    origin = _site_origin("huangguoai", disabled_message="黄果短剧站点未启用")
    board = str(kind or "").strip().casefold()
    if board not in {"hot", "recommend", "potential"}:
        raise RankingError("ranking request is invalid", code="invalid")
    url = f"{origin}/api/ranks/{board}"
    try:
        raw = fetch_page(url)
    except FetchError as exc:
        raise RankingError("黄果榜暂时不可用", code="unavailable") from exc
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise RankingError("黄果榜暂时不可用", code="unavailable") from exc
    if not isinstance(payload, dict) or payload.get("status") != 1:
        raise RankingError("黄果榜暂时不可用", code="unavailable")
    data = payload.get("data")
    rows = data.get("items") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        raise RankingError("黄果榜没有作品", code="unavailable")

    items: list[Item] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            video_id = int(row.get("video_id"))
        except (TypeError, ValueError):
            continue
        title = str(row.get("title") or "").strip()
        if not title:
            continue
        detail_url = f"{origin}/video/{video_id}/"
        if detail_url in seen:
            continue
        seen.add(detail_url)
        cover = https_url(row.get("cover"), origin)
        score = row.get("score")
        rating: float | None
        try:
            rating = float(score) if score is not None else None
        except (TypeError, ValueError):
            rating = None
        items.append(
            work_item(
                len(items) + 1,
                source_id=SOURCE_ID,
                code=title,
                title=title[:300],
                detail_url=detail_url,
                cover=cover,
                subtitle=label,
                rating=rating,
            )
        )
        if len(items) >= MAX_ITEMS:
            break

    if not items:
        raise RankingError("黄果榜没有作品", code="unavailable")
    return items


def _crdj91_rankings(path: str, label: str) -> list[Item]:
    from ...config.settings import site_use_proxy
    from ...watching.manju import normalize_page_origin, page_allowed_hosts
    from ...web_download.providers import _bounded_page, _session

    origin = _site_origin("crdj91", disabled_message="91成人短剧站点未启用")
    preferred = normalize_page_origin(origin, source="crdj91")
    origins = tuple(dict.fromkeys((preferred, origin)))
    client = _session(use_proxy=site_use_proxy("crdj91"))
    detail_re = re.compile(_CRDJ91_DETAIL, re.I)
    items: list[Item] = []
    seen: set[str] = set()
    page = 1
    while len(items) < MAX_ITEMS and page <= _MAX_PAGES:
        page_path = path if page <= 1 else f"{path.rstrip('/')}/page/{page}/"
        for candidate in origins:
            url = urljoin(candidate + "/", page_path.lstrip("/"))
            try:
                html = _bounded_page(
                    client, url, 25,
                    allowed_hosts=page_allowed_hosts(candidate, source="crdj91"),
                )
            except WebDownloadProviderError as exc:
                if candidate != origins[-1]:
                    continue
                if page == 1:
                    raise RankingError("91热播榜暂时不可用", code="unavailable") from exc
                return items
            soup = BeautifulSoup(html or "", "html.parser")
            if soup.select_one("a.card[href]"):
                break
        page_hits = 0
        for anchor in soup.select("a.card[href]"):
            href = str(anchor.get("href") or "").strip()
            match = detail_re.search(urlsplit(href).path)
            if match is None:
                continue
            kind = match.group("kind").lower()
            slug = match.group("slug")
            detail_url = f"{origin}/{kind}/{slug}/"
            if detail_url in seen:
                continue
            title = (
                str(anchor.get("data-track-item-name") or "").strip()
                or anchor.get_text(" ", strip=True)
            )
            if not title:
                continue
            seen.add(detail_url)
            page_hits += 1
            image = anchor.select_one("img[data-src], img[src]")
            cover = None
            if image is not None:
                cover = https_url(image.get("data-src") or image.get("src"), origin)
            items.append(
                work_item(
                    len(items) + 1,
                    source_id=SOURCE_ID,
                    code=title,
                    title=title[:300],
                    detail_url=detail_url,
                    cover=cover,
                    subtitle=label,
                )
            )
            if len(items) >= MAX_ITEMS:
                break
        if page_hits == 0:
            break
        has_more = bool(
            soup.select_one(f'a[href*="/paihang/page/{page + 1}/"]')
            or soup.select_one(f'a[href*="/paihang/page/{page + 1}"]')
        )
        if not has_more:
            break
        page += 1

    if not items:
        raise RankingError("91热播榜没有作品", code="unavailable")
    return items
