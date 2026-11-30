"""JAVDAY detail pages expose a direct HLS source in the player markup."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from ..net.network_guard import PublicHostResolver
from ..web_download.media import media_provider_scope, require_allowed_media_url
from ..web_download.providers import ProviderManifest, WebDownloadProviderError

SITE_ID = "javday"
MEDIA_HOSTS = frozenset({"javday.homes"})
_M3U8 = re.compile(
    r"https://javday\.homes/[^\s\"'<>]+\.m3u8(?:\?[^\s\"'<>]*)?",
    re.IGNORECASE,
)
_COVER = re.compile(
    r"url\(\s*['\"]?(https://img\.javday\.app/[^)'\"\s]+)['\"]?\s*\)",
    re.IGNORECASE,
)


def extract_manifest(document: str) -> str:
    matches = list(dict.fromkeys(_M3U8.findall(document or "")))
    if not matches:
        raise WebDownloadProviderError("JAVDAY has no playback source", code="not_found")
    if len(matches) > 8:
        raise WebDownloadProviderError("JAVDAY player data is invalid", code="response_invalid")
    return matches[0]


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
    return ProviderManifest(
        SITE_ID,
        manifest,
        {"Referer": page_url, "Origin": origin},
        page_url,
    )
