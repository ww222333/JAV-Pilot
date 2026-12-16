"""Parse manju / short-drama list and detail HTML for each collect site."""

from __future__ import annotations

import json
import re
from urllib.parse import urljoin, urlsplit

# Default huangguoai apex; callers may still pass CloudFront as an override.
DEFAULT_LIST_ORIGIN = "https://huangguoai.com"

# Channel ids used as content_kind; include each site's list path key.
CHANNELS = frozenset(
    {"ai-duanju", "ai-manju", "duanju", "manju", "library", "aiav"}
)

_HG_COVER_BLOCK_RE = re.compile(
    r'<a class="hg-drama-card__cover-link" href="(?P<href>/video/(?P<id>\d+)/?)"'
    r'[\s\S]*?</a>'
    r'(?P<meta>[\s\S]{0,1200}?)'
    r'(?=<a class="hg-drama-card__cover-link"|</section>|</main>|$)',
    re.I,
)
_DATA_SRC_RE = re.compile(r'data-src="(https?://[^"]+)"', re.I)
_SCORE_RE = re.compile(
    r'class="hg-drama-card__score"[^>]*>(?P<score>[^<]+)</span>', re.I
)
_EPISODE_RE = re.compile(
    r'class="hg-drama-card__episode"[^>]*>(?P<episode>[^<]+)</span>', re.I
)
_VIEWS_RE = re.compile(
    r'class="hg-drama-card__views"[^>]*>[\s\S]*?(?:</svg>|/>)\s*(?P<views>[0-9.]+w?)',
    re.I,
)
_TITLE_ALT_RE = re.compile(r'\salt="([^"]+)"', re.I)
_TITLE_BODY_RE = re.compile(
    r'class="hg-drama-card__title[^"]*"[^>]*>(?P<title>[^<]+)</', re.I
)
_TAG_RE = re.compile(r'href="/tag/[^"]+"[^>]*>(?P<tag>[^<]+)</a>', re.I)
_NEXT_HOT_RE = re.compile(
    r'href="(?:https?://[^"/]+)?/(?P<channel>ai-duanju|ai-manju)/hot/(?P<page>\d+)/?"',
    re.I,
)
_NEXT_PLAIN_RE = re.compile(
    r'href="(?:https?://[^"/]+)?/(?P<channel>ai-duanju|ai-manju)/(?P<page>\d+)/?"',
    re.I,
)
_LD_JSON_RE = re.compile(
    r'<script type="application/ld\+json">(?P<body>.*?)</script>', re.I | re.S
)
_DETAIL_DESC_RE = re.compile(
    r'property="og:description"\s+content="([^"]+)"|'
    r'name="description"\s+content="([^"]+)"',
    re.I,
)
_DETAIL_TITLE_RE = re.compile(
    r'property="og:title"\s+content="([^"]+)"|'
    r"<title>([^<]+)</title>",
    re.I,
)
_DETAIL_IMAGE_RE = re.compile(
    r'property="og:image"\s+content="([^"]+)"', re.I
)
# Episode picker / schema on manju detail pages (shared across HG / 91 / 黄豆).
_MAX_EPISODES = 120
_NUMBER_OF_EPISODES_RE = re.compile(r'"numberOfEpisodes"\s*:\s*(\d+)', re.I)
_EPISODE_BUTTON_RE = re.compile(r'title="第\s*(\d+)\s*集"')
_EPISODE_COUNT_TEXT_RE = re.compile(r"(?:更新至|全)\s*(\d+)\s*集")
_EPISODE_FINISHED_RE = re.compile(r"全\s*\d+\s*集")

_CRDJ_CARD_RE = re.compile(
    r'<a class="card"[^>]*href="(?P<href>/(?P<kind>duanju|manju)/'
    r'(?P<slug>(?P<id>\d+)(?:-[^"/]*)?)/?)"[^>]*>'
    r'(?P<body>[\s\S]*?)</a>',
    re.I,
)
_CRDJ_NEXT_RE = re.compile(
    r'href="(?:https?://[^"/]+)?/(?P<channel>duanju|manju)/page/(?P<page>\d+)/?"',
    re.I,
)

_AHD_CARD_RE = re.compile(
    r'<a class="poster-link"[^>]*href="(?P<href>/drama/(?P<id>\d+)/?)"[^>]*>'
    r'(?P<body>[\s\S]*?)</a>',
    re.I,
)
_AHD_NAME_RE = re.compile(r'data-track-item-name="([^"]*)"', re.I)
_AHD_NEXT_RE = re.compile(
    r'href="(?:https?://[^"/]+)?/(?P<channel>ai-duanju|ai-manju)/(?P<page>\d+)/?"',
    re.I,
)

_LIBRARY_CARD_RE = re.compile(
    r'<article[^>]*data-drama-card="(?P<id>\d+)"[^>]*>'
    r'(?P<body>[\s\S]*?)</article>',
    re.I,
)
_LIBRARY_TITLE_RE = re.compile(
    r'aria-label="(?P<title>[^"]+)"[^>]*href="/video/\d+/"|'
    r'class="hg-poster__title"[^>]*>\s*<a[^>]*>(?P<title2>[^<]+)</a>',
    re.I,
)
_LIBRARY_COVER_RE = re.compile(
    r'/covers/d/(?P<id>\d+)\.jpe?g|'
    r'(https://huangguo\.chat/motion/localized-covers/[a-f0-9]+\.webp)',
    re.I,
)
_LIBRARY_EPS_RE = re.compile(
    r'class="hg-poster__caption"[^>]*>(?P<episode>[^<]+)</', re.I
)
_LIBRARY_TAG_RE = re.compile(
    r'class="hg-tag"[^>]*>(?P<tag>[^<]+)</a>', re.I
)
_LIBRARY_NEXT_RE = re.compile(
    r'href="(?:https?://[^"/]+)?/library/\?page=(?P<page>\d+)"', re.I
)

_JAVDAY_BOX_RE = re.compile(
    r'<a(?=[^>]*\bclass="[^"]*\bvideoBox\b)[^>]*\bhref="'
    r'(?P<href>/videos/(?P<slug>[A-Za-z0-9._-]+)/?)"[^>]*>'
    r'(?P<body>[\s\S]*?)</a>',
    re.I,
)
_JAVDAY_TITLE_RE = re.compile(
    r'class="[^"]*\btitle\b[^"]*"[^>]*>(?P<title>[^<]+)<', re.I
)
_JAVDAY_COVER_STYLE_RE = re.compile(
    r'url\(\s*(?:[\'"]|&quot;)?(https://img\.javday\.app/[^)\'"\s&]+)',
    re.I,
)
_JAVDAY_IMG_RE = re.compile(
    r'<img[^>]+(?:data-original|data-src|data-lazy-src|src)="(https?://[^"]+)"',
    re.I,
)
_JAVDAY_NEXT_RE = re.compile(
    r'href="(?:https?://[^"/]+)?/fiter/by/hits/id/(?P<channel>[A-Za-z0-9_-]+)'
    r'/page/(?P<page>\d+)/?"',
    re.I,
)


def list_page_url(
    channel: str,
    page: int = 1,
    *,
    origin: str = DEFAULT_LIST_ORIGIN,
    site_id: str = "",
) -> str:
    clean = str(channel or "").strip().lower()
    base = str(origin or DEFAULT_LIST_ORIGIN).rstrip("/")
    page_number = max(1, int(page))
    profile = str(site_id or "").strip()

    if profile == "98tang":
        from .forum98 import BOARDS, ORIGIN
        return f"{ORIGIN}/forum-{BOARDS[clean]}-{page_number}.html"
    if profile == "javday-manju" or clean == "aiav":
        if clean != "aiav":
            raise ValueError(f"unsupported collect channel: {channel}")
        # Site path uses the misspelling ``fiter``.
        root = f"{base}/fiter/by/hits/id/{clean}"
        if page_number <= 1:
            return f"{root}/"
        return f"{root}/page/{page_number}/"

    if profile == "crdj91" or clean in {"duanju", "manju"}:
        if clean not in {"duanju", "manju"}:
            raise ValueError(f"unsupported collect channel: {channel}")
        if page_number <= 1:
            return f"{base}/{clean}/"
        return f"{base}/{clean}/page/{page_number}/"

    if profile == "huangguodrama" or clean == "library":
        if clean != "library":
            raise ValueError(f"unsupported collect channel: {channel}")
        if page_number <= 1:
            return f"{base}/library/"
        return f"{base}/library/?page={page_number}"

    if clean not in {"ai-duanju", "ai-manju"}:
        raise ValueError(f"unsupported collect channel: {channel}")

    if profile == "aihuangdou":
        if page_number <= 1:
            return f"{base}/{clean}/"
        return f"{base}/{clean}/{page_number}/"

    # huangguoai apex (and default)
    if page_number <= 1:
        return f"{base}/{clean}/"
    return f"{base}/{clean}/hot/{page_number}/"


def parse_list_html(
    html: str,
    *,
    channel: str,
    origin: str = DEFAULT_LIST_ORIGIN,
    site_id: str = "",
) -> dict:
    text = str(html or "")
    profile = str(site_id or "").strip()
    if profile == "98tang":
        from .forum98 import parse_list
        return parse_list(text, channel)
    if profile == "javday-manju" or channel == "aiav":
        items = _parse_javday_cards(text, channel=channel, origin=origin)
        next_page = _next_page_javday(text, channel=channel)
    elif profile == "crdj91" or channel in {"duanju", "manju"}:
        items = _parse_crdj91_cards(text, channel=channel, origin=origin)
        next_page = _next_page_crdj91(text, channel=channel)
    elif profile == "huangguodrama" or channel == "library":
        items = _parse_library_cards(text, channel=channel, origin=origin)
        next_page = _next_page_library(text)
    elif profile == "aihuangdou":
        items = _parse_aihuangdou_cards(text, channel=channel, origin=origin)
        next_page = _next_page_aihuangdou(text, channel=channel)
    else:
        items = _parse_huangguoai_cards(text, channel=channel, origin=origin)
        if not items:
            items = _parse_ld_json(text, channel=channel, origin=origin)
        next_page = _next_page_huangguoai(text, channel=channel)
    return {
        "channel": channel,
        "items": items,
        "next_page": next_page,
        "count": len(items),
    }


def parse_detail_html(html: str, *, detail_url: str = "") -> dict:
    text = str(html or "")
    title = ""
    title_match = _DETAIL_TITLE_RE.search(text)
    if title_match:
        title = (title_match.group(1) or title_match.group(2) or "").strip()
        title = re.sub(r"\s*[-|].*$", "", title).strip()
    description = ""
    desc_match = _DETAIL_DESC_RE.search(text)
    if desc_match:
        description = (desc_match.group(1) or desc_match.group(2) or "").strip()
    cover = ""
    image_match = _DETAIL_IMAGE_RE.search(text)
    if image_match:
        cover = image_match.group(1).strip()
    tags = tuple(
        dict.fromkeys(
            _clean_text(match.group("tag"), 40)
            for match in _TAG_RE.finditer(text)
            if _clean_text(match.group("tag"), 40)
        )
    )[:20]
    external_id = ""
    path = urlsplit(detail_url).path if detail_url else ""
    for pattern in (
        r"/video/(\d+)/?",
        r"/drama/(\d+)/?",
        r"/drama-library/(\d+)/?",
        r"/(?:duanju|manju)/(\d+)(?:-[^/]*)?/?",
        r"/detail/(\d+)/?",
        r"/videos/([A-Za-z0-9._-]+)/?",
    ):
        id_match = re.search(pattern, path, re.I)
        if id_match:
            external_id = id_match.group(1)
            break
    finished = bool(_EPISODE_FINISHED_RE.search(text))
    episodes = episodes_from_html(text)
    episode_count = len(episodes)
    return {
        "external_id": external_id,
        "title": _clean_text(title, 200),
        "cover_url": cover,
        "description": _clean_text(description, 4000),
        "tags": tags,
        "detail_url": detail_url,
        "episodes": episodes,
        "episode_count": episode_count,
        "is_finished": finished if episode_count else False,
        "episode_text": episode_summary_text(
            episode_count, is_finished=finished if episode_count else False
        ),
    }


def episodes_from_html(html: str) -> list[dict[str, object]]:
    """Build episode rows from detail HTML (picker buttons / schema / 更新至文案)."""
    text = str(html or "")
    if not text:
        return []
    button_nums = sorted(
        {
            int(match.group(1))
            for match in _EPISODE_BUTTON_RE.finditer(text)
            if 1 <= int(match.group(1)) <= _MAX_EPISODES
        }
    )
    if button_nums:
        return _episode_rows(button_nums)
    for pattern in (_NUMBER_OF_EPISODES_RE, _EPISODE_COUNT_TEXT_RE):
        match = pattern.search(text)
        if match is None:
            continue
        count = int(match.group(1))
        if count >= 1:
            return _episode_rows(list(range(1, min(count, _MAX_EPISODES) + 1)))
    return []


def episodes_from_api_detail(detail: object) -> list[dict[str, object]]:
    """Normalize ``/api/videos/{id}`` episode list (titles when present)."""
    if not isinstance(detail, dict):
        return []
    rows = detail.get("episodes")
    items: list[dict[str, object]] = []
    if isinstance(rows, list):
        for row in rows[:_MAX_EPISODES]:
            if not isinstance(row, dict):
                continue
            try:
                ep_num = int(row.get("ep_num") or row.get("episode") or 0)
            except (TypeError, ValueError):
                continue
            if ep_num < 1 or ep_num > _MAX_EPISODES:
                continue
            title = _clean_text(row.get("title") or f"第{ep_num}集", 200) or f"第{ep_num}集"
            item: dict[str, object] = {"ep": ep_num, "title": title}
            try:
                duration = int(row.get("duration") or 0)
            except (TypeError, ValueError):
                duration = 0
            if duration > 0:
                item["duration"] = duration
            items.append(item)
    if items:
        return items
    for key in ("episode_count", "total_episodes", "numberOfEpisodes"):
        raw = detail.get(key)
        try:
            count = int(raw)
        except (TypeError, ValueError):
            continue
        if count >= 1:
            return _episode_rows(list(range(1, min(count, _MAX_EPISODES) + 1)))
    return []


def merge_detail_with_api(
    detail: dict[str, object], api_data: dict[str, object] | None
) -> dict[str, object]:
    """Prefer API episode titles / counts; keep HTML fields as fallback."""
    merged = dict(detail)
    if not isinstance(api_data, dict) or not api_data:
        return merged
    api_title = _clean_text(api_data.get("title"), 200)
    if api_title and not str(merged.get("title") or "").strip():
        merged["title"] = api_title
    api_desc = _clean_text(api_data.get("description"), 4000)
    if api_desc:
        merged["description"] = api_desc
    api_cover = str(api_data.get("cover") or "").strip()
    if api_cover.startswith("https://"):
        merged["cover_url"] = api_cover
    api_tags = api_data.get("tags")
    if isinstance(api_tags, list):
        cleaned = [
            _clean_text(tag, 40)
            for tag in api_tags
            if _clean_text(tag, 40)
        ][:20]
        if cleaned:
            merged["tags"] = tuple(cleaned)
    episodes = episodes_from_api_detail(api_data)
    if not episodes:
        episodes = list(merged.get("episodes") or [])
    episode_count = len(episodes)
    if not episode_count:
        for key in ("episode_count", "total_episodes"):
            try:
                episode_count = int(api_data.get(key) or 0)
            except (TypeError, ValueError):
                episode_count = 0
            if episode_count >= 1:
                episodes = _episode_rows(
                    list(range(1, min(episode_count, _MAX_EPISODES) + 1))
                )
                episode_count = len(episodes)
                break
    finished = bool(api_data.get("is_finished"))
    if not finished and not episodes:
        finished = bool(merged.get("is_finished"))
    merged["episodes"] = episodes
    merged["episode_count"] = episode_count
    merged["is_finished"] = finished
    merged["episode_text"] = episode_summary_text(
        episode_count, is_finished=finished
    )
    return merged


def episode_summary_text(count: int, *, is_finished: bool = False) -> str:
    if count < 1:
        return ""
    return f"全{count}集" if is_finished else f"更新至{count}集"


def _episode_rows(numbers: list[int]) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    for ep_num in numbers:
        if ep_num < 1 or ep_num > _MAX_EPISODES:
            continue
        items.append({"ep": ep_num, "title": f"第{ep_num}集"})
    return items


def _parse_huangguoai_cards(
    html: str, *, channel: str, origin: str
) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    seen: set[str] = set()
    for match in _HG_COVER_BLOCK_RE.finditer(html):
        external_id = match.group("id")
        if external_id in seen:
            continue
        seen.add(external_id)
        block = match.group(0)
        meta = match.group("meta") or ""
        title = ""
        title_match = _TITLE_BODY_RE.search(meta) or _TITLE_ALT_RE.search(block)
        if title_match:
            title = (
                title_match.group("title")
                if "title" in title_match.groupdict() and title_match.group("title")
                else title_match.group(1)
            )
        cover = ""
        cover_match = _DATA_SRC_RE.search(block)
        if cover_match:
            cover = cover_match.group(1)
        score_match = _SCORE_RE.search(block)
        episode_match = _EPISODE_RE.search(block)
        views_match = _VIEWS_RE.search(block)
        tags = tuple(
            dict.fromkeys(
                _clean_text(tag.group("tag"), 40)
                for tag in _TAG_RE.finditer(meta)
                if _clean_text(tag.group("tag"), 40)
            )
        )[:12]
        detail_url = urljoin(origin.rstrip("/") + "/", f"video/{external_id}/")
        items.append(
            {
                "external_id": external_id,
                "content_kind": channel,
                "title": _clean_text(title, 200),
                "cover_url": cover,
                "score": _clean_text(
                    score_match.group("score") if score_match else "", 40
                ),
                "episode_text": _clean_text(
                    episode_match.group("episode") if episode_match else "", 80
                ),
                "views": _clean_text(
                    views_match.group("views") if views_match else "", 40
                ),
                "tags": tags,
                "detail_url": detail_url,
            }
        )
    return items


def _parse_crdj91_cards(
    html: str, *, channel: str, origin: str
) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    seen: set[str] = set()
    want = str(channel or "").strip().lower()
    for match in _CRDJ_CARD_RE.finditer(html):
        kind = match.group("kind").lower()
        if want in {"duanju", "manju"} and kind != want:
            continue
        external_id = match.group("id")
        if external_id in seen:
            continue
        seen.add(external_id)
        body = match.group("body") or ""
        title = ""
        name_match = _AHD_NAME_RE.search(match.group(0))
        if name_match:
            title = name_match.group(1)
        if not title:
            h3 = re.search(r"<h3[^>]*>([^<]+)</h3>", body, re.I)
            title = h3.group(1) if h3 else ""
        cover = ""
        cover_match = _DATA_SRC_RE.search(body)
        if cover_match:
            cover = cover_match.group(1)
        score = ""
        score_match = re.search(r'class="score"[^>]*>\s*★?\s*([^<]+)</', body, re.I)
        if score_match:
            score = score_match.group(1)
        episode = ""
        eps_match = re.search(r'class="eps-flag"[^>]*>([^<]+)</', body, re.I)
        if eps_match:
            episode = eps_match.group(1)
        views = ""
        meta_match = re.search(r'class="meta"[^>]*>\s*<span>([^<]+)</span>', body, re.I)
        if meta_match:
            views = meta_match.group(1)
        href = match.group("href")
        detail_url = urljoin(origin.rstrip("/") + "/", href.lstrip("/"))
        items.append(
            {
                "external_id": external_id,
                "content_kind": kind,
                "title": _clean_text(title, 200),
                "cover_url": cover,
                "score": _clean_text(score, 40),
                "episode_text": _clean_text(episode, 80),
                "views": _clean_text(views, 40),
                "tags": (),
                "detail_url": detail_url,
            }
        )
    return items


def _parse_aihuangdou_cards(
    html: str, *, channel: str, origin: str
) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    seen: set[str] = set()
    for match in _AHD_CARD_RE.finditer(html):
        external_id = match.group("id")
        if external_id in seen:
            continue
        seen.add(external_id)
        body = match.group("body") or ""
        title = ""
        name_match = _AHD_NAME_RE.search(match.group(0))
        if name_match:
            title = name_match.group(1)
        if not title:
            alt = _TITLE_ALT_RE.search(body)
            title = alt.group(1) if alt else ""
        cover = ""
        cover_match = _DATA_SRC_RE.search(body)
        if cover_match:
            cover = cover_match.group(1)
        score = ""
        score_match = re.search(
            r'class="card-score"[^>]*>\s*_?\s*([^<_<]+)', body, re.I
        )
        if score_match:
            score = score_match.group(1)
        episode = ""
        eps_match = re.search(r"更新中\s*·\s*(\d+集)|完结\s*·\s*(\d+集)", body)
        if eps_match:
            episode = eps_match.group(1) or eps_match.group(2) or ""
        href = match.group("href")
        detail_url = urljoin(origin.rstrip("/") + "/", href.lstrip("/"))
        items.append(
            {
                "external_id": external_id,
                "content_kind": channel,
                "title": _clean_text(title, 200),
                "cover_url": cover,
                "score": _clean_text(score, 40),
                "episode_text": _clean_text(episode, 80),
                "views": "",
                "tags": (),
                "detail_url": detail_url,
            }
        )
    return items


def _parse_library_cards(
    html: str, *, channel: str, origin: str
) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    seen: set[str] = set()
    for match in _LIBRARY_CARD_RE.finditer(html):
        external_id = match.group("id")
        if external_id in seen:
            continue
        seen.add(external_id)
        body = match.group("body") or ""
        title = ""
        title_match = _LIBRARY_TITLE_RE.search(body)
        if title_match:
            title = title_match.group("title") or title_match.group("title2") or ""
        cover = ""
        cover_match = _LIBRARY_COVER_RE.search(body)
        if cover_match:
            if cover_match.group("id"):
                cover = urljoin(
                    origin.rstrip("/") + "/", f"covers/d/{cover_match.group('id')}.jpg"
                )
            else:
                cover = cover_match.group(2) or ""
        if not cover:
            cover = urljoin(origin.rstrip("/") + "/", f"covers/d/{external_id}.jpg")
        episode = ""
        eps_match = _LIBRARY_EPS_RE.search(body)
        if eps_match:
            episode = eps_match.group("episode")
        tags = tuple(
            dict.fromkeys(
                _clean_text(tag.group("tag"), 40)
                for tag in _LIBRARY_TAG_RE.finditer(body)
                if _clean_text(tag.group("tag"), 40)
            )
        )[:12]
        detail_url = urljoin(origin.rstrip("/") + "/", f"video/{external_id}/")
        items.append(
            {
                "external_id": external_id,
                "content_kind": channel or "library",
                "title": _clean_text(title, 200),
                "cover_url": cover,
                "score": "",
                "episode_text": _clean_text(episode, 80),
                "views": "",
                "tags": tags,
                "detail_url": detail_url,
            }
        )
    return items


def _parse_ld_json(html: str, *, channel: str, origin: str) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    seen: set[str] = set()
    for match in _LD_JSON_RE.finditer(html):
        try:
            payload = json.loads(match.group("body"))
        except json.JSONDecodeError:
            continue
        nodes = payload.get("@graph") if isinstance(payload, dict) else None
        candidates = nodes if isinstance(nodes, list) else [payload]
        for node in candidates:
            if not isinstance(node, dict):
                continue
            elements = node.get("itemListElement")
            if not isinstance(elements, list):
                continue
            node_type = str(node.get("@type") or "")
            node_id = str(node.get("@id") or "")
            if "ItemList" not in node_type and "itemlist" not in node_id.lower():
                continue
            for element in elements:
                if not isinstance(element, dict):
                    continue
                url = str(element.get("url") or "")
                id_match = re.search(r"/video/(\d+)/?", url)
                if not id_match:
                    continue
                external_id = id_match.group(1)
                if external_id in seen:
                    continue
                seen.add(external_id)
                items.append(
                    {
                        "external_id": external_id,
                        "content_kind": channel,
                        "title": _clean_text(element.get("name"), 200),
                        "cover_url": "",
                        "score": "",
                        "episode_text": "",
                        "views": "",
                        "tags": (),
                        "detail_url": urljoin(
                            origin.rstrip("/") + "/", f"video/{external_id}/"
                        ),
                    }
                )
    return items


def _next_page_huangguoai(html: str, *, channel: str) -> int | None:
    pages: list[int] = []
    for match in _NEXT_HOT_RE.finditer(html):
        if match.group("channel").lower() != channel:
            continue
        pages.append(int(match.group("page")))
    if not pages:
        for match in _NEXT_PLAIN_RE.finditer(html):
            if match.group("channel").lower() != channel:
                continue
            pages.append(int(match.group("page")))
    if not pages:
        return None
    return max(pages)


def _next_page_crdj91(html: str, *, channel: str) -> int | None:
    pages = [
        int(match.group("page"))
        for match in _CRDJ_NEXT_RE.finditer(html)
        if match.group("channel").lower() == channel
    ]
    return max(pages) if pages else None


def _next_page_aihuangdou(html: str, *, channel: str) -> int | None:
    pages = [
        int(match.group("page"))
        for match in _AHD_NEXT_RE.finditer(html)
        if match.group("channel").lower() == channel
    ]
    return max(pages) if pages else None


def _next_page_library(html: str) -> int | None:
    pages = [int(match.group("page")) for match in _LIBRARY_NEXT_RE.finditer(html)]
    return max(pages) if pages else None


def _parse_javday_cards(
    html: str, *, channel: str, origin: str
) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    seen: set[str] = set()
    for match in _JAVDAY_BOX_RE.finditer(html):
        slug = match.group("slug")
        if slug.lower() in {"page", "search", "class", "actor", "tag"}:
            continue
        if slug in seen:
            continue
        seen.add(slug)
        body = match.group("body") or ""
        title = ""
        title_match = _JAVDAY_TITLE_RE.search(body)
        if title_match:
            title = title_match.group("title")
        if not title:
            alt = _TITLE_ALT_RE.search(body)
            title = alt.group(1) if alt else ""
        cover = ""
        style_match = _JAVDAY_COVER_STYLE_RE.search(body)
        if style_match:
            cover = style_match.group(1)
        if not cover:
            img_match = _JAVDAY_IMG_RE.search(body)
            if img_match:
                cover = img_match.group(1)
        detail_url = urljoin(origin.rstrip("/") + "/", f"videos/{slug}/")
        items.append(
            {
                "external_id": slug,
                "content_kind": channel or "aiav",
                # JAVDAY copy is Traditional; normalize to Simplified at ingest.
                "title": _to_simplified(_clean_text(title, 200)),
                "cover_url": cover,
                "score": "",
                "episode_text": "",
                "views": "",
                "tags": (),
                "detail_url": detail_url,
            }
        )
    return items


def _next_page_javday(html: str, *, channel: str) -> int | None:
    want = str(channel or "").strip().lower()
    pages = [
        int(match.group("page"))
        for match in _JAVDAY_NEXT_RE.finditer(html)
        if match.group("channel").lower() == want
    ]
    if pages:
        return max(pages)
    # Fallback: generic /page/N/ links on the same board.
    generic = [
        int(match.group(1))
        for match in re.finditer(r"/page/(\d+)/?", html, re.I)
    ]
    return max(generic) if generic else None


def _clean_text(value: object, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit]


def _to_simplified(value: str) -> str:
    if not value:
        return ""
    from ..translation.chinese import to_simplified

    return to_simplified(value)


__all__ = [
    "CHANNELS",
    "DEFAULT_LIST_ORIGIN",
    "episode_summary_text",
    "episodes_from_api_detail",
    "episodes_from_html",
    "list_page_url",
    "merge_detail_with_api",
    "parse_detail_html",
    "parse_list_html",
]
