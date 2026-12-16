"""Shared online-watch / web-download capture for manju API sites.

huangguoai / aihuangdou / crdj91 expose the same playback contract:
``POST /api/videos/{id}/episodes/{ep}/playback`` (empty JSON body) returns an
HLS manifest under ``streams.main`` on rotating CDNs (``*.tjyyjk.cn``,
``*.elcvgx.com``, ``*.qnlycc.cn``).
"""

from __future__ import annotations

import base64
import json
import re
from urllib.parse import quote, urljoin, urlsplit

from bs4 import BeautifulSoup

from ..config.settings import site_use_proxy
from ..net.network_guard import PublicHostResolver
from ..web_download.media import media_provider_scope, require_allowed_media_url
from ..web_download.providers import (
    ProviderManifest,
    WebDownloadProviderError,
    _bounded_get,
    _bounded_page,
    _session,
)


def _absolute_https_cover(cover: object, origin: str = "") -> str:
    """Normalize API/HTML cover URLs so the cover proxy can fetch them."""
    value = str(cover or "").strip()
    if not value:
        return ""
    if value.startswith("//"):
        value = f"https:{value}"
    elif value.startswith("/") and origin:
        value = urljoin(origin.rstrip("/") + "/", value.lstrip("/"))
    if not value.startswith("https://"):
        return ""
    return value

# Keep in sync with indexers.manju_common.title_key (avoid importing indexers).
_TITLE_KEY_RE = re.compile(
    r"[\s\-_.·•‧・:：、,，;；!！?？\"'“”‘’【】\[\]()（）]+"
)

MANJU_WEB_SITE_IDS = ("huangguoai", "aihuangdou", "crdj91")
MANJU_WEB_SITE_ID_SET = frozenset(MANJU_WEB_SITE_IDS)
MAX_EPISODES = 120

_DETAIL_PATH = {
    "huangguoai": re.compile(r"^/video/(?P<id>\d+)/?$", re.I),
    "aihuangdou": re.compile(r"^/drama/(?P<id>\d+)/?$", re.I),
    "crdj91": re.compile(
        r"^/(?P<kind>duanju|manju)/(?P<slug>(?P<id>\d+)(?:-[^/]+)?)/?$", re.I
    ),
}
_SEARCH_PATH = {
    "huangguoai": "/api/search?q={query}",
    "aihuangdou": "/api/search?q={query}",
    "crdj91": "/search/{query}/",
}
_DOWNLOAD_CODE_PREFIX = {
    "crdj91": "CRDJ",
    "huangguoai": "HGAI",
    "aihuangdou": "AHD",
}
_EPISODE_CODE_RE = re.compile(r"^(?P<base>.+)-E(?P<ep>\d{1,3})$", re.I)
_DOWNLOAD_ID_CODE_RE = {
    "crdj91": re.compile(r"^CRDJ(?P<id>\d+)$", re.I),
    "huangguoai": re.compile(r"^HGAI(?P<id>\d+)$", re.I),
    "aihuangdou": re.compile(r"^AHD(?P<id>\d+)$", re.I),
}


# Dead / alias page hosts that still redirect into the live apex.
_CRDJ91_PAGE_HOSTS = frozenset(
    {
        "91crdjai.com",
        "www.91crdjai.com",
        "crdj91.com",
        "www.crdj91.com",
        # Publish / mirror boards linked from the official FAQ and listings.
        "ak29x31k.cc",
        "www.ak29x31k.cc",
        "tbunwhl.xyz",
        "www.tbunwhl.xyz",
    }
)
_CRDJ91_PAGE_SUFFIXES = (".ak29x31k.cc",)


def page_allowed_hosts(origin: str, *, source: str = "") -> set[str]:
    """Hosts allowed for manju HTML/API fetches (www ↔ apex + known aliases).

    Sites often 301 ``www`` to the bare domain (or the reverse). A single-host
    allowlist then raises ``host_policy`` on the redirect hop.
    """
    host = (urlsplit(str(origin or "").strip()).hostname or "").lower()
    hosts: set[str] = set()
    if host:
        hosts.add(host)
        if host.startswith("www."):
            hosts.add(host[4:])
        else:
            hosts.add(f"www.{host}")
        if source == "crdj91":
            for suffix in _CRDJ91_PAGE_SUFFIXES:
                if host.endswith(suffix) or host == suffix[1:]:
                    hosts.add(host)
                    if host.startswith("www."):
                        hosts.add(host[4:])
                    else:
                        hosts.add(f"www.{host}")
    if source == "crdj91":
        hosts.update(_CRDJ91_PAGE_HOSTS)
    return {item for item in hosts if item}


def normalize_page_origin(origin: str, *, source: str = "") -> str:
    """Prefer a stable https apex so list/detail requests avoid host redirects."""
    host = (urlsplit(str(origin or "").strip()).hostname or "").lower()
    if source == "crdj91" and (not host or host in _CRDJ91_PAGE_HOSTS):
        return "https://91crdjai.com"
    if host.startswith("www."):
        host = host[4:]
    if not host:
        return str(origin or "").strip().rstrip("/") or origin
    return f"https://{host}"


def detail_path_allowed(source: str, path: str) -> bool:
    pattern = _DETAIL_PATH.get(source)
    return bool(pattern and pattern.fullmatch(path or ""))


def video_id_from_url(source: str, url: str) -> str:
    parsed = urlsplit(url)
    match = _DETAIL_PATH[source].fullmatch(parsed.path)
    if match is None:
        raise WebDownloadProviderError("作品地址无效", code="response_invalid")
    return match.group("id")


def split_download_code(code: object) -> tuple[str, int]:
    """Return (base_code, zero-based episode index) from ``BASE-E{n}`` codes."""
    raw = str(code or "").strip()
    match = _EPISODE_CODE_RE.fullmatch(raw)
    if match is None:
        return raw, 0
    episode = int(match.group("ep"))
    if episode < 1:
        return match.group("base"), 0
    return match.group("base"), min(episode, MAX_EPISODES) - 1


def page_url_from_download_code(source: str, origin: str, base_code: str) -> str | None:
    """Build a detail page URL from ``CRDJ{id}`` / ``HGAI{id}`` / ``AHD{id}`` codes."""
    pattern = _DOWNLOAD_ID_CODE_RE.get(source)
    if pattern is None:
        return None
    match = pattern.fullmatch(str(base_code or "").strip())
    if match is None:
        return None
    video_id = match.group("id")
    root = origin.rstrip("/")
    if source == "crdj91":
        return f"{root}/duanju/{video_id}/"
    if source == "huangguoai":
        return f"{root}/video/{video_id}/"
    if source == "aihuangdou":
        return f"{root}/drama/{video_id}/"
    return None


def download_code_for_url(
    source: str,
    page_url: str,
    episode_one_based: int = 1,
    *,
    title: object = "",
) -> str:
    """Stable web-download code for one manju episode.

    Prefer the drama title (番号 = 名称). Fall back to ``HGAI{id}-E{n}`` only when
    no usable title is provided.
    """
    episode = max(1, min(int(episode_one_based), MAX_EPISODES))
    clean_title = re.sub(r"\s+", " ", str(title or "").strip())[:60]
    if clean_title:
        return f"{clean_title}-E{episode}"
    prefix = _DOWNLOAD_CODE_PREFIX.get(source)
    if not prefix:
        raise WebDownloadProviderError("不支持的漫剧站点", code="configuration")
    video_id = video_id_from_url(source, page_url)
    return f"{prefix}{video_id}-E{episode}"


def search_url(source: str, origin: str, query: str) -> str:
    template = _SEARCH_PATH[source]
    return origin.rstrip("/") + template.format(query=quote(query, safe=""))


def channel_options(source: str) -> list[dict[str, str]]:
    channels = [("duanju", "短剧"), ("manju", "漫剧")]
    if source == "huangguoai":
        channels.append(("original", "黄果原创"))
    channels.append(("ranking", "排行榜"))
    return [{"id": key, "label": label} for key, label in channels]


def channel_path(source: str, section: str, page: int) -> str:
    channel = section.removesuffix("-hot")
    if channel not in {item["id"] for item in channel_options(source)}:
        raise ValueError("频道无效")
    hot = section.endswith("-hot")
    if channel == "ranking":
        path = {"crdj91": "/paihang/", "aihuangdou": "/rankings/", "huangguoai": "/ranks/hot/"}[source]
    elif channel == "original":
        path = "/original/"
    elif source == "huangguoai":
        path = f"/ai-{channel}/"
        if hot and page > 1:
            path += "hot/"
    elif hot:
        scope = "category" if source == "crdj91" else "ninechannel"
        key = "dongman-sm" if channel == "manju" else "duanju"
        return f"/api/list/fragment?scope={scope}&key={key}&sort=hot&page={page}"
    else:
        path = f"/{channel}/" if source == "crdj91" else f"/ai-{channel}/"
    if page == 1:
        return path
    return path + (f"page/{page}/" if source == "crdj91" else f"{page}/")


def parse_channel(source: str, origin: str, document: str, section: str, page: int) -> dict:
    soup = BeautifulSoup(document, "html.parser")
    if source == "huangguoai" and section != "ranking":
        panel = "hot" if section.endswith("-hot") else "latest"
        if section == "original":
            panel = "drama"
        cards = soup.select_one(f'.hg-card-grid[data-channel-panel="{panel}"]')
        if not cards or not cards.select_one("img"):
            cards = soup.select_one(f'template[data-panel-cards="{panel}"]')
    else:
        cards = soup.select_one("main") or soup
    selectors = {
        "crdj91": "a.card[href]",
        "aihuangdou": 'a[href^="/drama/"]',
        "huangguoai": 'a[href^="/video/"]',
    }
    items = {}
    for anchor in cards.select(selectors[source]) if cards else []:
        path = urlsplit(anchor["href"]).path
        image = anchor.select_one("img")
        if image is None or not detail_path_allowed(source, path):
            continue
        title = str(anchor.get("data-track-item-name") or image.get("alt") or "").strip()
        if not title or path in items:
            continue
        cover = image.get("data-src") or image.get("src")
        items[path] = {
            "source": source, "url": urljoin(origin, path), "title": title[:200],
            "code": title[:200], "editions": ["原片"], "preview": "",
            "cover": _absolute_https_cover(cover, origin),
        }
    next_path = channel_path(source, section, page + 1)
    more = soup.find("a", href=next_path) is not None
    if section.endswith("-hot") and source != "huangguoai":
        pager = soup.select_one("[data-pages]")
        more = bool(pager and str(pager["data-pages"]).isdigit() and int(pager["data-pages"]) > page)
    return {"items": list(items.values()), "page": page, "has_more": bool(items) and more}


def catalog_url(source: str, origin: str, *, query: str = "", page: int = 1) -> str:
    """Watch-catalog URL: title search, or site home / list feed."""
    clean_query = str(query or "").strip()
    if clean_query:
        return search_url(source, origin, clean_query)
    page_number = max(1, int(page or 1))
    root = origin.rstrip("/")
    if source == "huangguoai":
        return f"{root}/api/videos?page={page_number}"
    if source == "aihuangdou":
        return f"{root}/"
    if page_number <= 1:
        return f"{root}/duanju/"
    return f"{root}/duanju/page/{page_number}/"


def empty_catalog(*, page: int = 1) -> dict:
    return {"items": [], "has_more": False, "page": page}


def parse_search(
    source: str,
    origin: str,
    document: str,
    *,
    query: str = "",
    page: int = 1,
    match: str = "exact",
) -> dict:
    """Return watch-catalog entries for a browse page or title query.

    ``match``:
    - ``exact``: web-download title resolve (default)
    - ``contains``: online-watch keyword filter
    - ``any``: home / list feed with no title filter
    """
    items: list[dict] = []
    seen: set[str] = set()
    want = _title_key(query)
    page_number = max(1, int(page or 1))
    mode = str(match or "exact").strip().casefold()
    if mode not in {"exact", "contains", "any"}:
        mode = "exact"

    def title_allowed(clean_title: str) -> bool:
        if mode == "any" or not want:
            return True
        key = _title_key(clean_title)
        if mode == "contains":
            return want in key
        return key == want

    def append(url: str, title: str, cover: str = "") -> None:
        if len(items) >= 40:
            return
        clean_title = re.sub(r"\s+", " ", str(title or "").strip())[:200]
        if not clean_title or not title_allowed(clean_title):
            return
        if not detail_path_allowed(source, urlsplit(url).path):
            return
        if url in seen:
            return
        seen.add(url)
        items.append(
            {
                "source": source,
                "url": url,
                "title": clean_title,
                "code": clean_title,
                "editions": ["原片"],
                "cover": _absolute_https_cover(cover, origin),
                "preview": "",
            }
        )

    stripped = str(document or "").lstrip()
    if stripped.startswith("{") or stripped.startswith("["):
        try:
            payload = json.loads(document)
        except (TypeError, ValueError) as exc:
            raise WebDownloadProviderError("搜索结果无效", code="response_invalid") from exc
        data = payload.get("data") if isinstance(payload, dict) else None
        rows = data.get("items") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            raise WebDownloadProviderError("搜索结果无效", code="response_invalid")
        for row in rows:
            if not isinstance(row, dict):
                continue
            try:
                site_id = int(row["id"])
            except (KeyError, TypeError, ValueError):
                continue
            title = str(row.get("title") or "").strip()
            cover = str(row.get("cover") or "").strip()
            if source == "aihuangdou":
                append(f"{origin.rstrip('/')}/drama/{site_id}/", title, cover)
            else:
                append(f"{origin.rstrip('/')}/video/{site_id}/", title, cover)
        has_more = False
        pagination = data.get("pagination") if isinstance(data, dict) else None
        if isinstance(pagination, dict):
            try:
                current = int(pagination.get("page") or page_number)
                pages = int(pagination.get("pages") or current)
                has_more = current < pages
            except (TypeError, ValueError):
                has_more = False
        return {"items": items, "has_more": has_more, "page": page_number}

    soup = BeautifulSoup(document or "", "html.parser")
    if source == "aihuangdou":
        for anchor in soup.select('a[href*="/drama/"]'):
            href = str(anchor.get("href") or "")
            path_match = _DETAIL_PATH["aihuangdou"].search(urlsplit(href).path)
            if path_match is None:
                continue
            title = (
                str(anchor.get("data-track-item-name") or "").strip()
                or anchor.get_text(" ", strip=True)
            )
            image = anchor.select_one("img")
            cover = str(
                (image.get("data-src") if image else "")
                or (image.get("src") if image else "")
                or ""
            )
            append(
                f"{origin.rstrip('/')}/drama/{path_match.group('id')}/",
                title,
                cover,
            )
        # Homepage has no stable page cursor; only page 1 is listed.
        return {"items": items, "has_more": False, "page": page_number}

    # crdj91 list / search HTML
    for anchor in soup.select('a.card[href], a[href*="/duanju/"], a[href*="/manju/"]'):
        href = str(anchor.get("href") or "")
        path_match = _DETAIL_PATH["crdj91"].search(urlsplit(href).path)
        if path_match is None:
            continue
        title = (
            str(anchor.get("data-track-item-name") or "").strip()
            or anchor.get_text(" ", strip=True)
        )
        image = anchor.select_one("img")
        cover = str(
            (image.get("data-src") if image else "")
            or (image.get("src") if image else "")
            or ""
        )
        append(
            f"{origin.rstrip('/')}/{path_match.group('kind').lower()}/{path_match.group('slug')}/",
            title,
            cover,
        )
    has_more = False
    if source == "crdj91" and not want:
        has_more = bool(
            soup.select_one(f'a[href*="/duanju/page/{page_number + 1}/"]')
            or soup.select_one(f'a[href*="/duanju/page/{page_number + 1}"]')
        )
    return {"items": items, "has_more": has_more, "page": page_number}


def list_episodes(session, source: str, page_url: str, origin: str) -> list[dict[str, str]]:
    video_id = video_id_from_url(source, page_url)
    detail = _video_detail(session, origin, video_id, source=source)
    items = _episodes_from_detail(detail)
    if items:
        return items
    # crdj91 / aihuangdou detail JSON often omits ``episodes``; HTML schema still
    # exposes ``numberOfEpisodes`` for the player picker.
    try:
        document = _bounded_page(
            session,
            page_url,
            40,
            allowed_hosts=page_allowed_hosts(origin, source=source),
        )
    except WebDownloadProviderError:
        document = ""
    items = _episodes_from_html(document)
    if items:
        return items
    return [{"id": "0", "name": "第1集", "ep": "1"}]


def _episode_items(numbers: list[int], *, titles: dict[int, str] | None = None) -> list[dict[str, str]]:
    labels = titles or {}
    items: list[dict[str, str]] = []
    for ep_num in numbers:
        if ep_num < 1 or ep_num > MAX_EPISODES:
            continue
        name = labels.get(ep_num) or f"第{ep_num}集"
        items.append({"id": str(ep_num - 1), "name": name[:80], "ep": str(ep_num)})
    return items


def _episodes_from_detail(detail: object) -> list[dict[str, str]]:
    if not isinstance(detail, dict):
        return []
    episodes = detail.get("episodes")
    items: list[dict[str, str]] = []
    if isinstance(episodes, list):
        for row in episodes[:MAX_EPISODES]:
            if not isinstance(row, dict):
                continue
            try:
                ep_num = int(row.get("ep_num") or row.get("episode") or 0)
            except (TypeError, ValueError):
                continue
            if ep_num < 1:
                continue
            name = str(row.get("title") or f"第{ep_num}集").strip()[:80] or f"第{ep_num}集"
            items.append({"id": str(ep_num - 1), "name": name, "ep": str(ep_num)})
    if items:
        return items
    for key in ("episode_count", "total_episodes", "numberOfEpisodes"):
        raw = detail.get(key)
        try:
            count = int(raw)
        except (TypeError, ValueError):
            continue
        if count >= 1:
            return _episode_items(list(range(1, min(count, MAX_EPISODES) + 1)))
    return []


_NUMBER_OF_EPISODES_RE = re.compile(r'"numberOfEpisodes"\s*:\s*(\d+)', re.I)
_EPISODE_BUTTON_RE = re.compile(r'title="第\s*(\d+)\s*集"')
_EPISODE_COUNT_TEXT_RE = re.compile(r"(?:更新至|全)\s*(\d+)\s*集")


def _episodes_from_html(document: object) -> list[dict[str, str]]:
    html = str(document or "")
    if not html:
        return []
    button_nums = sorted(
        {
            int(match.group(1))
            for match in _EPISODE_BUTTON_RE.finditer(html)
            if 1 <= int(match.group(1)) <= MAX_EPISODES
        }
    )
    if button_nums:
        return _episode_items(button_nums)
    for pattern in (_NUMBER_OF_EPISODES_RE, _EPISODE_COUNT_TEXT_RE):
        match = pattern.search(html)
        if match is None:
            continue
        count = int(match.group(1))
        if count >= 1:
            return _episode_items(list(range(1, min(count, MAX_EPISODES) + 1)))
    return []


def capture(
    source: str,
    page_url: str,
    *,
    episode_index: int = 0,
    session=None,
) -> ProviderManifest:
    if source not in MANJU_WEB_SITE_ID_SET:
        raise WebDownloadProviderError("不支持的漫剧站点", code="configuration")
    origin = f"{urlsplit(page_url).scheme}://{urlsplit(page_url).netloc}"
    client = session or _session(use_proxy=site_use_proxy(source))
    video_id = video_id_from_url(source, page_url)
    episodes = list_episodes(client, source, page_url, origin)
    index = max(0, min(int(episode_index), len(episodes) - 1))
    ep = int(episodes[index].get("ep") or (index + 1))
    payload = _playback(client, origin, video_id, ep)
    streams = payload.get("streams") if isinstance(payload, dict) else None
    if not isinstance(streams, dict):
        raise WebDownloadProviderError("播放源无效", code="response_invalid")
    manifest = str(streams.get("main") or streams.get("hevc") or "").strip()
    if not manifest.startswith("https://") or ".m3u8" not in manifest.lower():
        raise WebDownloadProviderError("暂无可用播放线路", code="not_found")
    host = (urlsplit(manifest).hostname or "").lower()
    cdn = payload.get("cdn") if isinstance(payload.get("cdn"), dict) else {}
    headers = {
        "Referer": f"{origin}/",
        "Origin": origin,
    }
    auth_key = str(cdn.get("authKey") or "").strip()
    auth_value = str(cdn.get("authValue") or "").strip()
    if auth_key and auth_value and len(auth_key) <= 64 and len(auth_value) <= 128:
        headers[auth_key] = auth_value
    key_hosts: tuple[str, ...] = (host,)
    with media_provider_scope(source, allowed_hosts=(host,)):
        require_allowed_media_url(manifest, resolver=PublicHostResolver(max_hosts=1))
        # Prefetch is best-effort: some CDN edges reject probe clients but still
        # serve the same-origin player session used by WatchPlayer.
        try:
            body = _bounded_get(
                client,
                manifest,
                20,
                allowed_hosts={host},
                headers=headers,
                max_bytes=1024 * 1024,
            )
            if str(body).lstrip().startswith("#EXTM3U"):
                key_hosts = _media_hosts_from_playlist(manifest, str(body), host)
        except WebDownloadProviderError:
            key_hosts = (host,)
    return ProviderManifest(
        source,
        manifest,
        headers,
        page_url,
        allowed_media_hosts=key_hosts,
    )


def describe(source: str, page_url: str) -> dict:
    site_origin = f"{urlsplit(page_url).scheme}://{urlsplit(page_url).netloc}"
    session = _session(use_proxy=site_use_proxy(source))
    video_id = video_id_from_url(source, page_url)
    detail: dict = {}
    try:
        detail = _video_detail(session, site_origin, video_id, source=source)
    except WebDownloadProviderError:
        detail = {}
    title = str((detail or {}).get("title") or "").strip()
    cover = str((detail or {}).get("cover") or "").strip()
    plot = str((detail or {}).get("description") or "").strip()[:3000]
    document = ""
    if not title or not cover:
        document = _bounded_page(
            session,
            page_url,
            40,
            allowed_hosts=page_allowed_hosts(site_origin, source=source),
        )
        soup = BeautifulSoup(document, "html.parser")
        heading = soup.select_one("h1")
        meta_title = soup.select_one('meta[property="og:title"]')
        meta_image = soup.select_one('meta[property="og:image"]')
        meta_desc = soup.select_one('meta[property="og:description"]')
        if not title:
            title = (
                (heading.get_text(" ", strip=True) if heading else "")
                or str((meta_title.get("content") if meta_title else "") or "")
            ).strip()
        if not cover:
            cover = str((meta_image.get("content") if meta_image else "") or "").strip()
        if not plot:
            plot = str((meta_desc.get("content") if meta_desc else "") or "").strip()[:3000]
    if not title:
        raise WebDownloadProviderError("站点作品暂时无法解析", code="response_invalid")
    cover = _absolute_https_cover(cover, site_origin)
    try:
        episodes = [
            {"id": item["id"], "name": item["name"]}
            for item in list_episodes(session, source, page_url, site_origin)
        ]
    except WebDownloadProviderError:
        episodes = [{"id": "0", "name": "第1集"}]
    return {
        "source": source,
        "url": page_url,
        "title": title[:500],
        "code": title[:200],
        "recommendations": [],
        "cover": cover,
        "editions": ["原片"],
        "description": plot,
        "episodes": episodes,
    }


def _video_detail(session, origin: str, video_id: str, *, source: str = "") -> dict:
    raw = _bounded_get(
        session,
        f"{origin.rstrip('/')}/api/videos/{quote(video_id, safe='')}",
        20,
        allowed_hosts=page_allowed_hosts(origin, source=source),
        headers={"Referer": f"{origin}/", "Accept": "application/json"},
        max_bytes=2 * 1024 * 1024,
    )
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise WebDownloadProviderError("详情无效", code="response_invalid") from exc
    if not isinstance(payload, dict) or payload.get("status") != 1:
        raise WebDownloadProviderError("详情不可用", code="not_found")
    data = payload.get("data")
    return data if isinstance(data, dict) else {}


def _title_key(value: object) -> str:
    return _TITLE_KEY_RE.sub("", str(value or "").strip()).casefold()


def _playback(session, origin: str, video_id: str, ep: int) -> dict:
    # Episode 1 uses ``/playback``; later episodes use ``/episodes/{n}/playback``.
    path = (
        f"/api/videos/{quote(video_id, safe='')}/episodes/{int(ep)}/playback"
        if ep > 1
        else f"/api/videos/{quote(video_id, safe='')}/playback"
    )
    headers = {
        "Content-Type": "application/json",
        "Referer": f"{origin}/",
        "Origin": origin,
        "Accept": "application/json",
        "User-Agent": "Mozilla/5.0",
    }
    response = session.post(
        origin.rstrip("/") + path,
        data=b"{}",
        headers=headers,
        timeout=20,
        allow_redirects=False,
    )
    # aihuangdou (and similar CloudFront edges) may 404 direct POSTs and require
    # the browser edge bridge at ``/api/edge/request``.
    if int(getattr(response, "status_code", 0) or 0) == 404:
        response = _playback_via_edge(session, origin, path, headers)
    if int(response.status_code) != 200 or len(response.content) > 1024 * 1024:
        raise WebDownloadProviderError("播放接口不可用", code="upstream")
    try:
        payload = response.json()
    except ValueError as exc:
        raise WebDownloadProviderError("播放接口无效", code="response_invalid") from exc
    if not isinstance(payload, dict) or payload.get("status") != 1:
        raise WebDownloadProviderError("播放源不可用", code="not_found")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise WebDownloadProviderError("播放源无效", code="response_invalid")
    return data


def _playback_via_edge(session, origin: str, path: str, headers: dict[str, str]):
    """POST through ``/api/edge/request`` using the site's browser bridge shape."""
    body = {
        "method": "POST",
        "path": path,
        "body": base64.b64encode(b"{}").decode("ascii"),
        "content_type": "application/json",
    }
    edge_headers = {
        "Content-Type": "application/json",
        "Referer": headers.get("Referer") or f"{origin}/",
        "Origin": headers.get("Origin") or origin,
        "Accept": "application/json",
        "User-Agent": headers.get("User-Agent") or "Mozilla/5.0",
    }
    return session.post(
        origin.rstrip("/") + "/api/edge/request",
        data=json.dumps(body, separators=(",", ":")).encode("utf-8"),
        headers=edge_headers,
        timeout=20,
        allow_redirects=False,
    )


def _media_hosts_from_playlist(
    manifest_url: str, body: str, primary_host: str
) -> tuple[str, ...]:
    hosts = {primary_host}
    for line in body.splitlines():
        line = line.strip()
        if not line:
            continue
        urls = re.findall(r'URI="([^"]+)"', line) if line.startswith("#") else [line]
        for raw in urls:
            host = urlsplit(urljoin(manifest_url, raw)).hostname
            if host:
                hosts.add(host)
            if len(hosts) > 32:
                raise WebDownloadProviderError("Too many media hosts", code="host_policy")
    return tuple(sorted(hosts))


__all__ = [
    "MANJU_WEB_SITE_IDS",
    "MANJU_WEB_SITE_ID_SET",
    "capture",
    "catalog_url",
    "describe",
    "detail_path_allowed",
    "download_code_for_url",
    "empty_catalog",
    "list_episodes",
    "page_url_from_download_code",
    "parse_search",
    "search_url",
    "split_download_code",
    "video_id_from_url",
]
