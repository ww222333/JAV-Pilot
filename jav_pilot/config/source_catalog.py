"""The concrete source adapters shipped by this application."""

from .bundled_jackett import bundled_jackett_site
from .content_types import DEFAULT_CONTENT_TYPES

METADATA_CATALOG = {
    "fanza": ("FANZA", "https://video.dmm.co.jp", True),
    "mgs": ("MGS", "https://www.mgstage.com", True),
    "avbase": ("AVBase", "https://www.avbase.net", True),
    "fc2db": ("FC2DB", "https://fc2db.net", False),
    "huangguoai": ("黄果短剧", "https://huangguoai.com", True),
    "huangguodrama": ("黄果短剧库", "https://huangguodrama.ai", True),
    # crdj91.com TLS is dead; current public origin is 91crdjai.com.
    "crdj91": ("91成人短剧", "https://91crdjai.com", True),
    "aihuangdou": ("黄豆短剧", "https://aihuangdou.com", True),
    "javday-manju": ("JAVDAY漫剧", "https://javday.app", True),
}
# Manju / short-drama scrapers route under the TV content type (电视剧).
MANJU_METADATA_IDS = frozenset(
    {"huangguoai", "huangguodrama", "crdj91", "aihuangdou", "javday-manju"}
)
# Subset that also exposes online watch + web download via the shared playback API.
MANJU_WEB_SITE_IDS = ("huangguoai", "aihuangdou", "crdj91")
MANJU_WEB_SITE_ID_SET = frozenset(MANJU_WEB_SITE_IDS)
# Cover CDN hosts (AES ciphertext on pic.*); editable per site as image_cdn_hosts.
DEFAULT_MANJU_PIC_CDN_HOSTS = (
    "pic.qnlycc.cn",
    "pic.elcvgx.com",
    "pic.adjykj.com",
    "pic.hfdqcn.cn",
    "pic.drleao.cn",
    "pic.gwvoos.com",
)
DEFAULT_IMAGE_CDN_HOSTS: dict[str, tuple[str, ...]] = {
    "huangguoai": DEFAULT_MANJU_PIC_CDN_HOSTS,
    "crdj91": DEFAULT_MANJU_PIC_CDN_HOSTS,
    "aihuangdou": DEFAULT_MANJU_PIC_CDN_HOSTS,
    "javday-manju": ("img.javday.app",),
    "huangguodrama": (),
}
TORRENT_CATALOG = {
    "sukebei": ("Sukebei", "https://sukebei.nyaa.si"),
    "tokyotoshokan": ("Tokyo Toshokan", "https://www.tokyotosho.se"),
}
# Separate from official public Torznab (Sukebei / Tokyo). Always needs an
# explicit Jackett/Prowlarr endpoint + API key — never uses bundled Jackett.
PRIVATE_TORRENT_CATALOG = {
    "private-pt": ("私有PT索引", "http://127.0.0.1:9117"),
}
WEB_CATALOG = {
    "jable": ("JableTV", "https://fs1.app"),
    "missav": ("MissAV", "https://missav.ai"),
    "av123": ("123AV", "https://123av.com"),
    "javday": ("JAVDAY", "https://javday.app"),
}
SUBTITLE_CATALOG = {
    "xunlei": ("迅雷字幕", "https://api-shoulei-ssl.xunlei.com"),
    "subtitlecat": ("SubtitleCat", "https://www.subtitlecat.com"),
}
METADATA_PROFILES = frozenset({"javbus", "javdb", "fc2", *METADATA_CATALOG})
TORZNAB_PROFILES = frozenset({"torznab", "torznab-private"})
SEARCH_PROFILES = METADATA_PROFILES | TORZNAB_PROFILES | {"98tang"}
MAX_SEARCH_SOURCES = 128


def is_torznab_profile(profile: object) -> bool:
    return str(profile or "").strip() in TORZNAB_PROFILES


def additional_sites() -> list[dict]:
    sites = []
    for source_id, (name, origin, keywords) in METADATA_CATALOG.items():
        capabilities = (
            ["metadata_search", "metadata_detail"] if keywords else ["metadata_detail"]
        )
        if source_id in MANJU_WEB_SITE_ID_SET:
            capabilities = [
                *capabilities,
                "resource_search",
                "web_download",
                "online_watch",
            ]
        if source_id in MANJU_METADATA_IDS:
            capabilities = [*capabilities, "collection"]
        site = {
            "id": source_id, "name": name, "base_url": origin,
            "parser_profile": source_id, "enabled": False,
            "capabilities": capabilities,
            "content_types": (
                ["tv"] if source_id in MANJU_METADATA_IDS
                else list(DEFAULT_CONTENT_TYPES)
            ),
            "search": {"url_template": "{base_url}/"}, "filters": [],
        }
        if source_id in MANJU_METADATA_IDS:
            site["image_cdn_hosts"] = list(DEFAULT_IMAGE_CDN_HOSTS.get(source_id, ()))
            site["use_proxy"] = True
        sites.append(site)
    for source_id, (name, origin) in TORRENT_CATALOG.items():
        sites.append({
            "id": source_id, "name": name, "base_url": origin,
            # On by default only where the bundled Jackett serves them.
            "parser_profile": "torznab", "enabled": bundled_jackett_site(source_id),
            "capabilities": ["torrent_search"],
            "content_types": list(DEFAULT_CONTENT_TYPES),
            "search": {"url_template": "{base_url}/"}, "filters": [],
            "torznab": {
                "endpoint": "",
                "api_key": "",
                "pinned_addresses": [],
                "categories": [],
                "rss_url": "",
            },
        })
    for source_id, (name, origin) in PRIVATE_TORRENT_CATALOG.items():
        sites.append({
            "id": source_id, "name": name, "base_url": origin,
            "parser_profile": "torznab-private", "enabled": False,
            "capabilities": ["torrent_search"],
            "content_types": list(DEFAULT_CONTENT_TYPES),
            "search": {"url_template": "{base_url}/"}, "filters": [],
            "torznab": {
                "endpoint": "",
                "api_key": "",
                "pinned_addresses": [],
                "categories": [],
                "rss_url": "",
            },
        })
    for source_id, (name, origin) in SUBTITLE_CATALOG.items():
        sites.append({
            "id": source_id, "name": name, "base_url": origin,
            "parser_profile": source_id, "enabled": True,
            "capabilities": ["subtitle"],
            "content_types": list(DEFAULT_CONTENT_TYPES),
            "search": {"url_template": "{base_url}/"}, "filters": [],
        })
    sites.append({
        "id": "98tang", "name": "98堂", "base_url": "https://ianx.t5zcq.com",
        "parser_profile": "98tang", "enabled": True,
        "capabilities": ["torrent_search", "collection"],
        "content_types": ["domestic", "jav"],
        "search": {"url_template": "{base_url}/search.php"}, "filters": [],
    })
    return sites
