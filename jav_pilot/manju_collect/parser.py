"""Parse Huangguo CloudFront / drama-library list and detail HTML."""

from __future__ import annotations

import json
import re
from urllib.parse import urljoin, urlsplit

CHANNELS = frozenset({"ai-duanju", "ai-manju"})
DEFAULT_LIST_ORIGIN = "https://d2f1636icqru0f.cloudfront.net"

_COVER_BLOCK_RE = re.compile(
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
_TAG_RE = re.compile(
    r'href="/tag/[^"]+"[^>]*>(?P<tag>[^<]+)</a>', re.I
)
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


def list_page_url(channel: str, page: int = 1, *, origin: str = DEFAULT_LIST_ORIGIN) -> str:
    clean = str(channel or "").strip().lower()
    if clean not in CHANNELS:
        raise ValueError(f"unsupported collect channel: {channel}")
    base = str(origin or DEFAULT_LIST_ORIGIN).rstrip("/")
    page_number = max(1, int(page))
    if page_number <= 1:
        return f"{base}/{clean}/"
    return f"{base}/{clean}/hot/{page_number}/"


def parse_list_html(html: str, *, channel: str, origin: str = DEFAULT_LIST_ORIGIN) -> dict:
    text = str(html or "")
    items = _parse_cards(text, channel=channel, origin=origin)
    if not items:
        items = _parse_ld_json(text, channel=channel, origin=origin)
    next_page = _next_page(text, channel=channel)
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
    id_match = re.search(r"/video/(\d+)/?", path)
    if id_match:
        external_id = id_match.group(1)
    return {
        "external_id": external_id,
        "title": _clean_text(title, 200),
        "cover_url": cover,
        "description": _clean_text(description, 4000),
        "tags": tags,
        "detail_url": detail_url,
    }


def _parse_cards(html: str, *, channel: str, origin: str) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    seen: set[str] = set()
    for match in _COVER_BLOCK_RE.finditer(html):
        external_id = match.group("id")
        if external_id in seen:
            continue
        seen.add(external_id)
        block = match.group(0)
        meta = match.group("meta") or ""
        title = ""
        title_match = _TITLE_BODY_RE.search(meta) or _TITLE_ALT_RE.search(block)
        if title_match:
            title = title_match.group("title") if "title" in title_match.groupdict() else title_match.group(1)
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
                "score": _clean_text(score_match.group("score") if score_match else "", 40),
                "episode_text": _clean_text(
                    episode_match.group("episode") if episode_match else "", 80
                ),
                "views": _clean_text(views_match.group("views") if views_match else "", 40),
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


def _next_page(html: str, *, channel: str) -> int | None:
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
    # Prefer the smallest page greater than 1 as "next" hint for page 1 crawls;
    # callers track current page and just increment while this returns a value.
    return max(pages)


def _clean_text(value: object, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit]


__all__ = [
    "CHANNELS",
    "DEFAULT_LIST_ORIGIN",
    "list_page_url",
    "parse_detail_html",
    "parse_list_html",
]
