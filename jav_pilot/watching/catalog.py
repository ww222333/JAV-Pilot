"""Read site catalogs while retaining each edition's actual destination."""
from __future__ import annotations

import hashlib
import hmac
import re
import threading
import time
import uuid
from typing import Any
from urllib.parse import quote, urljoin, urlsplit

from bs4 import BeautifulSoup

from ..config.settings import (
    BUILTIN_WEB_DOWNLOAD_SITE_IDS,
    load_settings,
    site_has_capability,
    site_use_proxy,
)
from ..core.catalog_code import canonical_catalog_code, normalize_catalog_code
from ..net.challenges import is_challenge
from ..web_download.providers import (
    ProviderManifest, WebDownloadProviderError, _bounded_get, _bounded_page,
    _extract_missav_manifest, _origin, _safe_origin, _session,
)

PROVIDERS = BUILTIN_WEB_DOWNLOAD_SITE_IDS
_RECOMMENDATION_VISITOR = str(uuid.uuid4())
_CODE = re.compile(r"(?<![a-z0-9])(?:fc2[-_ ]*(?:ppv[-_ ]*)?\d{2,9}|[a-z]{2,12}[-_]\d{2,8})(?![a-z0-9])", re.I)
_EDITION_SUFFIX = re.compile(r"(?:-(?:chinese-subtitle|english-subtitle|uncensored(?:-leak(?:ed)?)?|leak))+$", re.I)
_BROWSE_CACHE: dict[tuple[str, str, int, str, str], tuple[float, dict[str, Any]]] = {}
_BROWSE_CACHE_LOCK = threading.Lock()
_DEFAULT_BROWSE_CACHE_SECONDS = 1800


def _browse_cache_seconds() -> int:
    try:
        value = load_settings()["workflow_defaults"]["resource_search"][
            "catalog_cache_seconds"
        ]
        seconds = int(value)
    except Exception:  # noqa: BLE001 - settings may be partial during startup
        return _DEFAULT_BROWSE_CACHE_SECONDS
    return max(0, min(seconds, 604800))


def sites() -> list[dict]:
    from .manju import MANJU_WEB_SITE_ID_SET, channel_options

    rows = []
    for site in load_settings()["sites"]:
        if site["id"] not in PROVIDERS:
            continue
        if not (site_has_capability(site, "resource_search") or site_has_capability(site, "online_watch")):
            continue
        row = {
            "id": site["id"],
            "name": site["name"],
            "enabled": bool(site["enabled"]),
            "base_url": site["base_url"],
        }
        if site["id"] == "javday":
            from .javday import DEFAULT_SECTION, section_options

            row["sections"] = section_options()
            row["default_section"] = DEFAULT_SECTION
        elif site["id"] in MANJU_WEB_SITE_ID_SET:
            row["sections"] = channel_options(site["id"])
            row["default_section"] = "duanju"
        rows.append(row)
    return rows


def enabled_site(source: object) -> dict:
    site = next((item for item in sites() if item["id"] == source and item["enabled"]), None)
    if site is None:
        raise ValueError("此在线观看站点未启用，请在站点设置中启用后重试")
    site["base_url"] = _safe_origin(site["base_url"], expected_profile=site["id"])
    return site


def detail_url(source: str, origin: str, value: object) -> str:
    raw = str(value or "")
    if len(raw) > 2048 or any(c in raw for c in "\r\n\0\\"):
        raise ValueError("站点作品地址无效")
    parsed = urlsplit(raw)
    from .manju import MANJU_WEB_SITE_ID_SET, detail_path_allowed

    patterns = {
        "jable": r"/videos/[a-z0-9][a-z0-9._-]{1,150}/?",
        "javday": r"/videos/[a-z0-9][a-z0-9._-]{1,150}/?",
        "av123": r"/cn/v/[a-z0-9][a-z0-9_-]{1,120}",
        "missav": r"/(?:dm\d*/)?(?:cn/)?[a-z0-9][a-z0-9._-]{1,150}",
    }
    path_ok = (
        detail_path_allowed(source, parsed.path)
        if source in MANJU_WEB_SITE_ID_SET
        else bool(re.fullmatch(patterns.get(source, r"(?!)"), parsed.path, re.I))
    )
    if (parsed.scheme != "https" or parsed.netloc != urlsplit(origin).netloc
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or not path_ok):
        raise ValueError("作品地址不属于当前站点或地址格式不受支持")
    if source == "missav" and not identity(parsed.path.rsplit("/", 1)[-1])[0]:
        raise ValueError("作品地址没有可识别的番号")
    return raw


def identity(value: str) -> tuple[str, list[str]]:
    text = value.lower()
    editions = []
    if re.search(r"chinese[-_ ]subtitle|中文字幕|中字", text):
        editions.append("中文字幕")
    if re.search(r"uncensored[-_ ]leak|无码流出|無碼流出|流出", text):
        editions.append("无码流出")
    elif re.search(r"uncensored|无码|無碼", text):
        editions.append("无码")
    if re.search(r"english[-_ ]subtitle|英文字幕", text):
        editions.append("英文字幕")
    matches = _CODE.findall(_EDITION_SUFFIX.sub("", value))
    normalized = normalize_catalog_code(matches[0]) if matches else None
    return (normalized[0] if normalized else "", editions or ["原片"])


def parse_catalog(source: str, origin: str, document: str, query: str = "", page: int = 1) -> dict:
    if is_challenge(document):
        raise WebDownloadProviderError("站点验证尚未完成", code="challenge_active")
    from .manju import MANJU_WEB_SITE_ID_SET, parse_search

    if source in MANJU_WEB_SITE_ID_SET:
        return parse_search(source, origin, document, query=query)
    soup = BeautifulSoup(document, "html.parser")
    selectors = {
        "jable": ".video-img-box",
        "javday": "a.videoBox",
        "missav": ".thumbnail",
        "av123": ".card",
    }
    preview_selector, preview_attr = {
        "jable": ("img[data-preview]", "data-preview"),
        "javday": ("img[data-preview]", "data-preview"),
        "missav": ("video[data-src]", "data-src"),
        "av123": (".card__poster[data-preview]", "data-preview"),
    }[source]
    cards = soup.select(selectors[source])
    entries, seen = [], set()
    valid_cards = 0
    exact = canonical_catalog_code(query)
    for card in cards:
        anchors = card.select(".detail a[href], h3 a[href], a.text-secondary[href], a[href]")
        if getattr(card, "name", "") == "a" and card.get("href"):
            anchors = [card, *anchors]
        for anchor in anchors:
            target = urljoin(origin + "/", str(anchor.get("href") or ""))
            try:
                target = detail_url(source, origin, target)
            except ValueError:
                continue
            if target in seen:
                continue
            image = card.select_one("img")
            title = str(anchor.get("title") or anchor.get_text(" ", strip=True)
                        or (image.get("alt") if image else "") or "")[:500]
            title_anchor = card.select_one(".detail a, h3 a, a.text-secondary, .card__title a")
            if title_anchor is not None:
                title = title_anchor.get_text(" ", strip=True)[:500] or title
            slug = urlsplit(target).path.rstrip("/").rsplit("/", 1)[-1]
            code, editions = identity(f"{slug} {title} {card.get_text(' ', strip=True)}")
            valid_cards += 1
            if exact and canonical_catalog_code(code) != exact:
                continue
            cover = str((image.get("data-original") or image.get("data-src") or image.get("data-lazy-src") or image.get("src") or "") if image else "")
            if source == "javday":
                title_node = card.select_one(".videoBox-info .title")
                if title_node is not None:
                    title = title_node.get_text(" ", strip=True)[:500] or title
                if not cover:
                    from .javday import extract_cover

                    cover_node = card.select_one(".videoBox-cover")
                    cover = extract_cover(str(cover_node.get("style") or "")) if cover_node else ""
                from ..translation.chinese import to_simplified

                title = to_simplified(title)
            preview_node = card.select_one(preview_selector)
            preview = urljoin(origin, str(preview_node[preview_attr])) if preview_node and preview_node.get(preview_attr) else ""
            if source == "av123" and not cover:
                cover = preview
            cover = urljoin(origin, cover) if cover else ""
            if urlsplit(cover).scheme != "https":
                cover = ""
            seen.add(target)
            entries.append({"source": source, "url": target, "code": code,
                            "title": title or code, "editions": editions, "cover": cover, "preview": preview})
            break
    empty = soup.select_one(".no-results, .no-result, .search-no-results, h5.inactive-color")
    if not cards and empty is None and not re.search(
        r"no results|nothing found|暂无|暫無|没有找到|沒有找到|找不到", soup.get_text(" "), re.I
    ):
        raise WebDownloadProviderError("站点页面结构已变化，请稍后重试", code="response_invalid")
    if cards and not valid_cards:
        raise WebDownloadProviderError("站点作品暂时无法解析", code="response_invalid")
    has_more = bool(soup.select_one(
        '.pagination a.next, .pagination .next a, a[rel="next"], a[aria-label="Next"], '
        'a.layui-laypage-next'
    )) or any(a.get_text(strip=True).isdigit() and int(a.get_text(strip=True)) > page
              for a in soup.select(".pagination a[href], .layui-laypage a[href]"))
    if source == "javday" and not has_more and entries:
        # Category pages often expose only numbered page links under /page/N/.
        page_numbers = []
        for anchor in soup.select("a[href]"):
            match = re.search(r"/page/(\d+)/?", str(anchor.get("href") or ""))
            if match:
                page_numbers.append(int(match.group(1)))
        has_more = any(number > page for number in page_numbers) or len(entries) >= 20
    return {"items": entries[:48], "has_more": has_more, "source": source}


def browse(source: str, query: str, page: int, section: str = "") -> dict:
    site = enabled_site(source)
    origin = site["base_url"]
    encoded = quote(query, safe="")
    from .manju import MANJU_WEB_SITE_ID_SET

    ttl = _browse_cache_seconds()
    cache_key = (source, str(query or ""), int(page or 1), str(section or ""), origin)
    now = time.time()
    if ttl > 0:
        with _BROWSE_CACHE_LOCK:
            cached = _BROWSE_CACHE.get(cache_key)
            if cached is not None and now - cached[0] < ttl:
                return cached[1]

    if source in MANJU_WEB_SITE_ID_SET:
        from .manju import (
            catalog_url, channel_path, parse_channel,
            empty_catalog,
            normalize_page_origin,
            page_allowed_hosts,
            parse_search,
        )

        # Huangdou home has no page cursor beyond the first HTML shell.
        if not section and not query.strip() and source == "aihuangdou" and page > 1:
            result = {**empty_catalog(page=page), "source": source}
        else:
            # Prefer apex; for 黄果 keep CloudFront as a last-resort fallback.
            preferred = normalize_page_origin(origin, source=source)
            fetch_origins = [preferred]
            if preferred != origin:
                fetch_origins.append(origin)
            if source == "huangguoai" and "cloudfront.net" not in preferred.lower():
                fetch_origins.append("https://d2f1636icqru0f.cloudfront.net")
            document = ""
            used_origin = preferred
            last_error: Exception | None = None
            for fetch_origin in fetch_origins:
                host = urlsplit(fetch_origin).hostname or ""
                if not host:
                    continue
                try:
                    if section and not query.strip():
                        target = fetch_origin.rstrip("/") + channel_path(source, section, page)
                    else:
                        target = catalog_url(source, fetch_origin, query=query, page=page)
                    document = _bounded_page(
                        _session(use_proxy=site_use_proxy(source)),
                        target,
                        40,
                        allowed_hosts=page_allowed_hosts(
                            fetch_origin, source=source
                        ),
                    )
                    used_origin = fetch_origin
                    last_error = None
                    break
                except Exception as exc:  # noqa: BLE001 - try next origin
                    last_error = exc
            if last_error is not None and not document:
                raise last_error
            if section and not query.strip():
                result = parse_channel(source, used_origin, document, section, page)
            else:
                result = parse_search(
                    source, used_origin, document, query=query, page=page,
                    match="contains" if query.strip() else "any",
                )
            result["source"] = source
    else:
        if source == "jable":
            path = (f"/search/{encoded}/" if query else "/latest-updates/") + (f"{page}/" if page > 1 else "")
        elif source == "javday":
            if query:
                path = f"/search/?wd={encoded}" + (f"&page={page}" if page > 1 else "")
            else:
                from .javday import browse_path, normalize_section

                path = browse_path(normalize_section(section), page)
        elif source == "av123":
            path = (f"/cn/search?keyword={encoded}&sort=relevant&" if query else "/cn/recent?") + f"page={page}"
        else:
            path = (f"/cn/search/{encoded}" if query else "/cn/new") + f"?page={page}"
        document = _bounded_page(_session(), origin + path, 40, allowed_hosts={urlsplit(origin).hostname})
        result = {**parse_catalog(source, origin, document, query, page), "page": page}
        if source == "javday" and not query:
            from .javday import normalize_section

            result["section"] = normalize_section(section)
            if result["section"] in {"home", "new", "new-hot"}:
                result["has_more"] = False

    if ttl > 0:
        with _BROWSE_CACHE_LOCK:
            _BROWSE_CACHE[cache_key] = (now, result)
            retention = max(ttl * 4, _DEFAULT_BROWSE_CACHE_SECONDS * 4)
            for stale in [
                key for key, (at, _) in _BROWSE_CACHE.items() if now - at > retention
            ]:
                _BROWSE_CACHE.pop(stale, None)
    return result


def capture(source: str, url: str, *, episode_index: int = 0) -> ProviderManifest:
    site = enabled_site(source)
    origin = site["base_url"]
    url = detail_url(source, origin, url)
    session = _session(use_proxy=site_use_proxy(source))
    from .manju import MANJU_WEB_SITE_ID_SET, capture as capture_manju

    if source in MANJU_WEB_SITE_ID_SET:
        return capture_manju(source, url, episode_index=episode_index, session=session)
    document = _bounded_page(session, url, 40, allowed_hosts={urlsplit(origin).hostname})
    if source == "av123":
        from .av123 import capture as capture_av123
        return capture_av123(session, document, url)
    if source == "javday":
        from .javday import capture as capture_javday
        return capture_javday(document, url, episode_index=episode_index)
    if source == "missav":
        manifest = _extract_missav_manifest(document)
    else:
        match = re.search(r"\bhlsUrl\s*=\s*['\"](https://[^'\"\s]+)['\"]", document)
        if match is None:
            raise WebDownloadProviderError("此作品暂无可用播放线路", code="not_found")
        manifest = match.group(1)
    # The common media transport enforces provider CDN allowlists and public DNS.
    from ..net.network_guard import PublicHostResolver
    from ..web_download.media import media_provider_scope, require_allowed_media_url
    with media_provider_scope(source):
        require_allowed_media_url(manifest, resolver=PublicHostResolver(max_hosts=1))
    headers = {"Referer": url, "Origin": _origin(url)}
    master = _bounded_get(session, manifest, 20, allowed_hosts={urlsplit(manifest).hostname}, headers=headers)
    if not master.lstrip().startswith("#EXTM3U"):
        raise WebDownloadProviderError("播放清单无效", code="manifest_invalid")
    return ProviderManifest(source, manifest, headers, url)


def describe(source: str, url: str) -> dict:
    site = enabled_site(source)
    origin = site["base_url"]
    url = detail_url(source, origin, url)
    from .manju import MANJU_WEB_SITE_ID_SET, describe as describe_manju

    if source in MANJU_WEB_SITE_ID_SET:
        return describe_manju(source, url)
    document = _bounded_page(_session(), url, 40, allowed_hosts={urlsplit(origin).hostname})
    soup = BeautifulSoup(document, "html.parser")
    meta = soup.select_one('meta[property="og:title"]')
    heading = soup.select_one(".video-info h4, .archive-title h1, h1")
    title = str((meta.get("content") if meta else heading.get_text(" ", strip=True) if heading else "") or "")[:500]
    if not title:
        raise WebDownloadProviderError("站点作品暂时无法解析", code="response_invalid")
    image = soup.select_one('meta[property="og:image"]')
    cover = urljoin(origin, str(image.get("content") or "")) if image else ""
    if source == "av123":
        from .av123 import artwork_url, poster
        cover = poster(document) or artwork_url(urlsplit(url).path.rsplit("/", 1)[-1], preview=True)
    if not cover:
        image = soup.select_one("img.img, .video-info img, .post-content img")
        if image:
            cover = urljoin(origin, str(image.get("data-original") or image.get("data-src") or image.get("src") or ""))
    labels = " ".join(item.get_text(" ", strip=True) for item in soup.select(".post-meta .cats, .video-info .tags"))
    code, editions = identity(urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1] + " " + title + " " + labels)
    description = soup.select_one(".video-info .desc, .watch__desc-text, .video-description")
    try:
        recommendations = [entry for entry in parse_catalog(source, origin, document)["items"] if entry["url"].rstrip('/') != url.rstrip('/')]
    except WebDownloadProviderError:
        recommendations = []
    if source == "av123":
        from .av123 import related
        recommendations = related(document, url) or recommendations
    episodes: list[dict[str, str]] = []
    if source == "javday":
        from .javday import extract_episodes

        # Public episode metadata only — stream hosts stay behind resolve/capture.
        episodes = [
            {"id": item["id"], "name": item["name"]}
            for item in extract_episodes(document)
        ]
    return {"source": source, "url": url, "title": title, "code": code,
            "recommendations": recommendations,
            "cover": cover if urlsplit(cover).scheme == "https" else "", "editions": editions,
            "description": description.get_text(" ", strip=True)[:3000] if description else "",
            "episodes": episodes}


def recommendations(source: str, url: str) -> list[dict]:
    site = enabled_site(source)
    origin = site['base_url']
    url = detail_url(source, origin, url)
    if source != 'missav':
        return describe(source, url)['recommendations']
    session = _session()
    document = _bounded_page(session, url, 15, allowed_hosts={urlsplit(origin).hostname})
    soup = BeautifulSoup(document, 'html.parser')
    script = next((urljoin(origin, str(tag['src'])) for tag in soup.select('script[src]')
                   if urlsplit(urljoin(origin, str(tag['src']))).netloc == urlsplit(origin).netloc
                   and re.fullmatch(r'/build/assets/app[.\w-]+\.js', urlsplit(str(tag['src'])).path)), None)
    if not script:
        raise WebDownloadProviderError('Recommendation client not found', code='response_invalid')
    client = _bounded_get(session, script, 10, allowed_hosts={urlsplit(origin).hostname})
    match = re.search(r'new [\w.]+\.ApiClient\("([\w-]+)","([\w]+)",\{baseUri:"(client-rapi-missav\.recombee\.com)"', client)
    if not match:
        raise WebDownloadProviderError('Recommendation client changed', code='response_invalid')
    database, public_token, host = match.groups()
    from ..net.network_guard import PublicHostResolver
    if not PublicHostResolver(max_hosts=1).is_public(host):
        raise ValueError('推荐服务地址无效')
    slug = urlsplit(url).path.rstrip('/').rsplit('/', 1)[-1]
    path = f'/{database}/recomms/items/{quote(slug, safe="")}/items/?frontend_timestamp={int(time.time())}'
    signature = hmac.new(public_token.encode(), path.encode(), hashlib.sha1).hexdigest()
    response = session.post('https://' + host + path + '&frontend_sign=' + signature,
        json={'targetUserId': _RECOMMENDATION_VISITOR, 'cascadeCreate': True, 'count': 16,
              'scenario': 'desktop-watch-next-bottom', 'returnProperties': True,
              'includedProperties': ['title_zh', 'has_chinese_subtitle', 'has_english_subtitle', 'is_uncensored_leak']},
        headers={'Origin': origin, 'Referer': url}, timeout=12, allow_redirects=False)
    if response.status_code != 200 or len(response.content) > 1024 * 1024:
        raise WebDownloadProviderError('Recommendation service unavailable', code='upstream_unavailable')
    image = soup.select_one('meta[property="og:image"]')
    image_origin = _origin(str(image.get('content') or '')) if image else ''
    entries = []
    for item in response.json().get('recomms', [])[:16]:
        target_slug = str(item.get('id') or '')
        try:
            target = detail_url(source, origin, origin + '/cn/' + target_slug)
        except ValueError:
            continue
        values = item.get('values') or {}
        code, editions = identity(target_slug)
        if values.get('has_chinese_subtitle') and '中文字幕' not in editions:
            editions = ['中文字幕'] + [value for value in editions if value != '原片']
        entries.append({'source': source, 'url': target, 'code': code,
                        'title': str(values.get('title_zh') or code)[:500], 'editions': editions,
                        'cover': image_origin + '/' + target_slug + '/cover-t.jpg' if image_origin.startswith('https://') else '',
                        'preview': image_origin + '/' + target_slug + '/preview.mp4' if image_origin == 'https://fourhoi.com' else ''})
    return entries
