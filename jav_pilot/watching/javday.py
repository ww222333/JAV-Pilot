"""JAVDAY detail pages expose HLS sources and optional multi-episode panels."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from ..net.network_guard import PublicHostResolver
from ..web_download.media import media_provider_scope, require_allowed_media_url
from ..web_download.providers import (
    ProviderManifest,
    WebDownloadProviderError,
    _bounded_get,
    _session,
)

SITE_ID = "javday"
MEDIA_HOSTS = frozenset({"javday.homes"})
MAX_EPISODES = 120
# Site nav categories → browse paths. Default section is "new".
SECTIONS: tuple[tuple[str, str, str], ...] = (
    ("home", "首页", "/"),
    ("new", "全部", "/label/new/"),
    ("censored", "有码", "/category/censored/"),
    ("new-release", "新作上市", "/category/new-release/"),
    ("uncensored-leaked", "无码流出", "/category/uncensored-leaked/"),
    ("chinese-av", "国产AV", "/category/chinese-av/"),
    ("aiav", "AI 短剧", "/category/aiav/"),
    ("hot-issue", "热门事件", "/category/hot-issue/"),
    ("realhshorts", "色情短片", "/category/realhshorts/"),
)
DEFAULT_SECTION = "new"
_SECTION_IDS = frozenset(item[0] for item in SECTIONS)
# Playlists may sit on the apex host while TS segments use rotating CDN subdomains.
_M3U8 = re.compile(
    r"https://(?:[a-z0-9-]+\.)?javday\.homes/[^\s\"'<>#]+\.m3u8(?:\?[^\s\"'<>#]*)?",
    re.IGNORECASE,
)
_SOURCE_EPISODE = re.compile(
    r"([^#$]{1,120}?)\$(https://(?:[a-z0-9-]+\.)?javday\.homes/[^\s\"'<>#]+\.m3u8(?:\?[^\s\"'<>#]*)?)",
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
    if section.endswith("-hot") and section[:-4] in _SECTION_IDS - {"home"}:
        return section
    return section if section in _SECTION_IDS else DEFAULT_SECTION


def browse_path(section: object, page: int) -> str:
    section_id = normalize_section(section)
    channel = section_id.removesuffix("-hot")
    path = next(item[2] for item in SECTIONS if item[0] == channel)
    if channel == "new" and section_id.endswith("-hot"):
        path = "/label/hot/"
    elif path.startswith("/category/"):
        # The site spells its sorting route "fiter".
        sort = "hits" if section_id.endswith("-hot") else "time"
        path = f"/fiter/by/{sort}/id/{channel}/"
    if path == "/":
        return "/" if page <= 1 else f"/?page={page}"
    if page <= 1:
        return path
    return f"{path.rstrip('/')}/page/{page}/"


def is_javday_media_host(hostname: object) -> bool:
    host = str(hostname or "").strip().lower()
    return host == "javday.homes" or host.endswith(".javday.homes")


def _clean_manifest(url: str) -> str | None:
    clean = str(url or "").strip()
    if not clean:
        return None
    # Drop CDN gate query (`?line=...`) that often returns 403.
    if "?" in clean:
        clean = clean.split("?", 1)[0]
    if not _M3U8.fullmatch(clean):
        return None
    host = (urlsplit(clean).hostname or "").lower()
    if not is_javday_media_host(host):
        return None
    return clean


def extract_episodes(document: str) -> list[dict[str, str]]:
    """Parse episode buttons / embedded source playlists into ordered choices."""
    html = document or ""
    items: list[dict[str, str]] = []
    seen: set[str] = set()

    def append(name: str, raw_url: str) -> None:
        if len(items) >= MAX_EPISODES:
            return
        url = _clean_manifest(raw_url)
        if not url or url in seen:
            return
        label = re.sub(r"\s+", " ", str(name or "").strip())[:80] or f"Ep{len(items) + 1}"
        seen.add(url)
        items.append({"id": str(len(items)), "name": label, "url": url})

    soup = BeautifulSoup(html, "html.parser")
    for button in soup.select(".episode-btn[data-url]"):
        append(
            str(button.get("data-name") or button.get_text(" ", strip=True) or ""),
            str(button.get("data-url") or ""),
        )
        if len(items) >= MAX_EPISODES:
            return items

    if items:
        return items

    # Fallback: player <source> / config strings encode "Name$url#Name$url".
    for match in _SOURCE_EPISODE.finditer(html):
        append(match.group(1), match.group(2))
        if len(items) >= MAX_EPISODES:
            break
    return items


def extract_manifest(document: str, *, episode_index: int = 0) -> str:
    episodes = extract_episodes(document)
    if episodes:
        index = max(0, min(int(episode_index), len(episodes) - 1))
        return episodes[index]["url"]

    matches = []
    for candidate in _M3U8.findall(document or ""):
        clean = _clean_manifest(candidate)
        if clean and clean not in matches:
            matches.append(clean)
    if not matches:
        raise WebDownloadProviderError("JAVDAY has no playback source", code="not_found")
    if len(matches) > 8:
        # Single-title pages should not expose a huge unstructured URL dump.
        raise WebDownloadProviderError("JAVDAY player data is invalid", code="response_invalid")
    return matches[0]


def extract_cover(style: str) -> str:
    match = _COVER.search(style or "")
    return match.group(1) if match else ""


def _media_hosts_from_playlist(manifest_url: str, body: str, primary_host: str) -> tuple[str, ...]:
    hosts = {primary_host, "javday.homes"}
    for match in re.finditer(r"https://([^/\"'\s]+)/", body or "", re.I):
        host = match.group(1).lower()
        if is_javday_media_host(host):
            hosts.add(host)
    manifest_host = (urlsplit(manifest_url).hostname or "").lower()
    if is_javday_media_host(manifest_host):
        hosts.add(manifest_host)
    return tuple(sorted(hosts))


def capture(
    document: str, page_url: str, *, episode_index: int = 0
) -> ProviderManifest:
    manifest = extract_manifest(document, episode_index=episode_index)
    host = (urlsplit(manifest).hostname or "").lower()
    if not is_javday_media_host(host):
        raise WebDownloadProviderError("JAVDAY media host was rejected", code="host_policy")
    origin = f"{urlsplit(page_url).scheme}://{urlsplit(page_url).netloc}"
    headers = {"Referer": f"{origin}/", "Origin": origin}
    key_hosts: tuple[str, ...] = tuple(
        sorted({host, "javday.homes"} - {""})
    )
    with media_provider_scope(SITE_ID, allowed_hosts=key_hosts):
        require_allowed_media_url(manifest, resolver=PublicHostResolver(max_hosts=1))
        # Prefetch so rotating CDN segment hosts are allowlisted before HLS.js starts.
        try:
            body = _bounded_get(
                _session(),
                manifest,
                20,
                allowed_hosts={host},
                headers=headers,
                max_bytes=1024 * 1024,
            )
            if str(body).lstrip().startswith("#EXTM3U"):
                key_hosts = _media_hosts_from_playlist(manifest, str(body), host)
        except WebDownloadProviderError:
            key_hosts = tuple(sorted({host, "javday.homes"} - {""}))
    return ProviderManifest(
        SITE_ID,
        manifest,
        headers,
        page_url,
        allowed_media_hosts=key_hosts,
    )
