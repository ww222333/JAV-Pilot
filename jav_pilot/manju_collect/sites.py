"""Per-site collect origins and channel ids (list path segments)."""

from __future__ import annotations

from urllib.parse import urlsplit

_HUANGGUOAI_LIST_ORIGIN = "https://huangguoai.com"
_HUANGGUOAI_HOSTS = frozenset(
    {
        "huangguoai.com",
        "www.huangguoai.com",
        "d2f1636icqru0f.cloudfront.net",
    }
)

# Channel ids match each site's list path segment.
COLLECT_CHANNELS_BY_SITE: dict[str, tuple[str, ...]] = {
    "98tang": ("cn-original", "asia-uncensored"),
    "huangguoai": ("ai-duanju", "ai-manju"),
    "aihuangdou": ("ai-duanju", "ai-manju"),
    "crdj91": ("duanju", "manju"),
    "huangguodrama": ("library",),
    # Site spelling is ``fiter`` (not filter); list lives under /fiter/by/hits/id/{channel}/.
    "javday-manju": ("aiav",),
}
ALL_COLLECT_CHANNELS = frozenset(
    channel for channels in COLLECT_CHANNELS_BY_SITE.values() for channel in channels
)
# JAVDAY pages are Traditional Chinese; store / show Simplified for the UI.
SIMPLIFY_TEXT_SITE_IDS = frozenset({"javday-manju"})
# JAVDAY detail pages have no real plot text; og:description is site chrome.
SKIP_DESCRIPTION_SITE_IDS = frozenset({"javday-manju"})

_CRDJ91_HOSTS = frozenset(
    {"91crdjai.com", "www.91crdjai.com", "crdj91.com", "www.crdj91.com"}
)


def channels_for_site(site_id: str) -> tuple[str, ...]:
    return COLLECT_CHANNELS_BY_SITE.get(str(site_id or "").strip(), ())


def resolve_collect_origin(site_id: str, base_url: str = "") -> str:
    """Use each site's own list origin; never cross-wire another brand's domain."""
    profile = str(site_id or "").strip()
    raw = str(base_url or "").strip().rstrip("/")
    host = (urlsplit(raw).hostname or "").lower() if raw else ""
    if profile == "98tang":
        from .forum98 import ORIGIN
        return ORIGIN
    if profile == "crdj91":
        if host in _CRDJ91_HOSTS or not host:
            return "https://91crdjai.com"
        return f"https://{host[4:] if host.startswith('www.') else host}"
    if profile == "aihuangdou":
        if not host or host in {"aihuangdou.com", "www.aihuangdou.com"}:
            return "https://aihuangdou.com"
        return f"https://{host[4:] if host.startswith('www.') else host}"
    if profile == "huangguodrama":
        if not host or host in {"huangguodrama.ai", "www.huangguodrama.ai"}:
            return "https://huangguodrama.ai"
        return f"https://{host[4:] if host.startswith('www.') else host}"
    if profile == "huangguoai":
        if not host or host in _HUANGGUOAI_HOSTS:
            return _HUANGGUOAI_LIST_ORIGIN
        return f"https://{host[4:] if host.startswith('www.') else host}"
    if profile == "javday-manju":
        if not host or host in {"javday.app", "www.javday.app"}:
            return "https://javday.app"
        return f"https://{host[4:] if host.startswith('www.') else host}"
    return raw or _HUANGGUOAI_LIST_ORIGIN


__all__ = [
    "ALL_COLLECT_CHANNELS",
    "COLLECT_CHANNELS_BY_SITE",
    "SIMPLIFY_TEXT_SITE_IDS",
    "SKIP_DESCRIPTION_SITE_IDS",
    "channels_for_site",
    "resolve_collect_origin",
]
