"""Shared title cleaning / exact-match helpers for manju (漫剧) metadata sites."""

from __future__ import annotations

import re
from collections.abc import Sequence
from urllib.parse import urljoin, urlsplit

from jav_pilot.config.source_catalog import DEFAULT_MANJU_PIC_CDN_HOSTS

from .manju_cover_crypto import is_manju_cdn_host

_EP_SUFFIX_RE = re.compile(
    r"(?i)[\s._\-]*(?:第?\d{1,4}\s*集|e(?:p(?:isode)?)?\s*\d{1,4}|s\d{1,2}e\d{1,4}|全\d{1,4}集)$"
)
_JUNK_RE = re.compile(
    r"(?i)[\s._\-]*(?:1080p|720p|2160p|4k|8k|web-?dl|webrip|bluray|x264|x265|hevc|aac|mp4|mkv|avi)+"
)
_NORM_RE = re.compile(
    r"[\s\-_.·•‧・:：、,，;；!！?？\"'“”‘’【】\[\]()（）]+"
)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_VIDEO_EXT_RE = re.compile(r"(?i)\.(?:mp4|mkv|avi|wmv|mov|flv|ts|m4v|webm)$")


def title_key(value: object) -> str:
    """Punctuation-stripped casefold key for exact title equality."""
    return _NORM_RE.sub("", str(value or "").strip()).casefold()


def cjk_title_key(value: object) -> str:
    """Lighter CJK key used by JAVDAY manju search."""
    return re.sub(r"[\s\-_.·・]+", "", str(value or "").strip()).casefold()


def has_cjk(value: object) -> bool:
    return bool(_CJK_RE.search(str(value or "")))


def clean_drama_title(raw: object) -> str:
    """Strip path, video extension, resolution junk, and episode suffixes."""
    text = str(raw or "").strip()
    if not text:
        return ""
    text = text.replace("\\", "/").rsplit("/", 1)[-1]
    text = _VIDEO_EXT_RE.sub("", text)
    text = _JUNK_RE.sub("", text)
    text = _EP_SUFFIX_RE.sub("", text)
    text = re.sub(r"[\(（\[【].*?[\)）\]】]", "", text)
    return text.strip(" ._-\t")


def query_titles(number: object, file_path: object = None) -> list[str]:
    """Unique cleaned drama titles; file path preferred over number."""
    out: list[str] = []
    if file_path:
        cleaned = clean_drama_title(file_path)
        if cleaned:
            out.append(cleaned)
    if number:
        cleaned = clean_drama_title(number)
        if cleaned:
            out.append(cleaned)
    seen: set[str] = set()
    unique: list[str] = []
    for item in out:
        key = title_key(item)
        if item and key and key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def titles_match(left: object, right: object, *, cjk: bool = False) -> bool:
    key = cjk_title_key if cjk else title_key
    want = key(left)
    got = key(right)
    return bool(want and got and want == got)


def pick_exact_title(
    items: list,
    hang_name: object,
    *,
    title_of,
    prefer=None,
    cjk: bool = False,
):
    """Return the first item whose title matches hang_name exactly after norm."""
    if not items:
        return None
    key_fn = cjk_title_key if cjk else title_key
    want = key_fn(hang_name)
    if not want:
        return None
    exact = [item for item in items if key_fn(title_of(item)) == want]
    if not exact:
        return None
    if prefer is not None:
        for item in exact:
            if prefer(item):
                return item
    return exact[0]


def absolute_url(base: str, url: object) -> str:
    value = str(url or "").strip()
    if not value:
        return ""
    if value.startswith("//"):
        return "https:" + value
    if value.startswith("http://") or value.startswith("https://"):
        return value
    return urljoin(base.rstrip("/") + "/", value.lstrip("/"))


_CDN_COVER_URL_RE = re.compile(
    r"https://([^/\"'\\\s<>]+)/upload_01/(?:upload|xiao)/\d{8}/[^\"'\\\s<>]+\.(?:jpe?g|png|webp)(?:\?[^\"'\\\s<>]*)?",
    re.I,
)
_CARD_DATA_SRC_RE = re.compile(
    r'data-src="(https://[^"]+/upload_01/[^"]+\.(?:jpe?g|png|webp)(?:\?[^"]*)?)"',
    re.I,
)


def _cdn_host_list(hosts: Sequence[str] | None) -> tuple[str, ...]:
    if hosts is None:
        return DEFAULT_MANJU_PIC_CDN_HOSTS
    return tuple(
        dict.fromkeys(
            str(item).strip().lower().rstrip(".")
            for item in hosts
            if str(item).strip()
        )
    )


def _cover_host_allowed(host: str, allowed: Sequence[str]) -> bool:
    clean = str(host or "").strip().lower().rstrip(".")
    if not clean:
        return False
    # pic.* rotates often; treat as allowed even when whitelist is stale.
    return is_manju_cdn_host(clean, allowed)


def card_lazy_cover(
    html_chunk: object, *, cdn_hosts: Sequence[str] | None = None
) -> str:
    """Cover URL from search-card lazy-load data-src."""
    match = _CARD_DATA_SRC_RE.search(str(html_chunk or ""))
    if not match:
        return ""
    url = match.group(1)
    host = (urlsplit(url).hostname or "").lower()
    allowed = _cdn_host_list(cdn_hosts)
    if allowed and not _cover_host_allowed(host, allowed):
        return ""
    return url


def pick_manju_cover(
    *candidates: object,
    html: str = "",
    cdn_hosts: Sequence[str] | None = None,
) -> str:
    """Prefer a signed CDN cover listed in ``cdn_hosts``; og:image is often empty."""
    allowed = _cdn_host_list(cdn_hosts)
    ordered: list[str] = []
    for candidate in candidates:
        value = str(candidate or "").strip().replace("&#34;", "").replace("&quot;", "")
        if value:
            ordered.append(value)
    lazy = card_lazy_cover(html, cdn_hosts=allowed)
    if lazy:
        ordered.insert(0, lazy)
    for match in _CDN_COVER_URL_RE.finditer(html or ""):
        host = (match.group(1) or "").lower()
        if not allowed or _cover_host_allowed(host, allowed):
            ordered.append(match.group(0))
    preferred = ""
    fallback = ""
    for value in ordered:
        host = (urlsplit(value).hostname or "").lower()
        if allowed and _cover_host_allowed(host, allowed) and not preferred:
            preferred = value
        elif value.startswith("http") and not fallback:
            fallback = value
    return preferred or fallback


__all__ = [
    "absolute_url",
    "card_lazy_cover",
    "clean_drama_title",
    "cjk_title_key",
    "has_cjk",
    "pick_exact_title",
    "pick_manju_cover",
    "query_titles",
    "title_key",
    "titles_match",
]
