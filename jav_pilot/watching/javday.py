"""JAVDAY detail pages expose a direct HLS source in the player markup."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from ..net.network_guard import PublicHostResolver
from ..web_download.media import media_provider_scope, require_allowed_media_url
from ..web_download.providers import ProviderManifest, WebDownloadProviderError

SITE_ID = "javday"
MEDIA_HOSTS = frozenset({"javday.homes"})
# Site nav categories → browse paths. Default section is "new".
SECTIONS: tuple[tuple[str, str, str], ...] = (
    ("home", "首页", "/"),
    ("new", "最新更新", "/label/new/"),
    ("censored", "有码", "/category/censored/"),
    ("uncensored-leaked", "无码流出", "/category/uncensored-leaked/"),
    ("chinese-av", "国产AV", "/category/chinese-av/"),
    ("aiav", "AI 换脸", "/category/aiav/"),
    ("realhshorts", "色情短片", "/category/realhshorts/"),
)
DEFAULT_SECTION = "new"
_SECTION_IDS = frozenset(item[0] for item in SECTIONS)
_M3U8 = re.compile(
    r"https://javday\.homes/[^\s\"'<>]+\.m3u8(?:\?[^\s\"'<>]*)?",
    re.IGNORECASE,
)
_COVER = re.compile(
    r"url\(\s*(?:['\"]|&quot;)?(https://img\.javday\.app/[^)'\"\s&]+)(?:['\"]|&quot;)?\s*\)",
    re.IGNORECASE,
)


def section_options() -> list[dict[str, str]]:
    return [{"id": item[0], "label": item[1]} for item in SECTIONS]


def normalize_section(value: object) -> str:
    section = str(value or "").strip().lower()
    return section if section in _SECTION_IDS else DEFAULT_SECTION


def browse_path(section: object, page: int) -> str:
    section_id = normalize_section(section)
    path = next(item[2] for item in SECTIONS if item[0] == section_id)
    if path == "/":
        return "/" if page <= 1 else f"/?page={page}"
    if page <= 1:
        return path
    return f"{path.rstrip('/')}/page/{page}/"


def extract_manifest(document: str) -> str:
    matches = list(dict.fromkeys(_M3U8.findall(document or "")))
    if not matches:
        raise WebDownloadProviderError("JAVDAY has no playback source", code="not_found")
    if len(matches) > 8:
        raise WebDownloadProviderError("JAVDAY player data is invalid", code="response_invalid")
    # HTML embeds both `index.m3u8?line=...` (CDN gate, often 403) and a clean
    # `index.m3u8` used by the player config. Prefer the clean playlist.
    clean = [url for url in matches if "?" not in url]
    return clean[0] if clean else matches[0].split("?", 1)[0]


def extract_cover(style: str) -> str:
    match = _COVER.search(style or "")
    return match.group(1) if match else ""


def capture(document: str, page_url: str) -> ProviderManifest:
    manifest = extract_manifest(document)
    host = (urlsplit(manifest).hostname or "").lower()
    if host not in MEDIA_HOSTS:
        raise WebDownloadProviderError("JAVDAY media host was rejected", code="host_policy")
    with media_provider_scope(SITE_ID):
        require_allowed_media_url(manifest, resolver=PublicHostResolver(max_hosts=1))
    origin = f"{urlsplit(page_url).scheme}://{urlsplit(page_url).netloc}"
    # CDN segments are on rotating *.javday.homes hosts and check site referer.
    return ProviderManifest(
        SITE_ID,
        manifest,
        {"Referer": f"{origin}/", "Origin": origin},
        page_url,
        allowed_media_hosts=tuple(MEDIA_HOSTS),
    )
