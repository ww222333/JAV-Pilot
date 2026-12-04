"""User-defined JSON metadata, imported only through review.

Public sources stay on HTTPS:443. Private LAN literals may use HTTP/HTTPS on
any port so a local Amane (or similar) export can be consumed without a domain.
"""

from __future__ import annotations

import ipaddress
import json
import re
import time
from collections.abc import Sequence
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from ..core.catalog_code import normalize_catalog_code
from ..net.http_client import FetchError, fetch_bytes
from ..watching.store import connection
from .review.models import LIST_FIELDS, METADATA_FIELDS

_FIELD_PATH_RE = re.compile(r"[\w-]+(?:\.[\w-]+){0,12}")
_PRIVATE_FETCH_TIMEOUT = 12.0
_PRIVATE_FETCH_MAX_BYTES = 1024 * 1024
_AMANE_DEFAULT_FIELDS: dict[str, str] = {
    "code": "code",
    "title": "title",
    "release_date": "release",
    "duration_minutes": "runtime",
    "rating": "scores.dmm",
    "makers": "studio",
    "publishers": "publisher",
    "series": "series",
    "actors": "actors",
    "directors": "directors",
    "tags": "tags",
    "description": "plot",
}


def _is_private_literal_host(hostname: object) -> bool:
    try:
        address = ipaddress.ip_address(str(hostname or "").strip())
    except ValueError:
        return False
    return bool(
        address.is_private or address.is_loopback or address.is_link_local
    )


def _normalize_source_url(url: str) -> str:
    text = (
        url.strip()
        .strip("\ufeff")
        .replace("\u200b", "")
        .replace("｛", "{")
        .replace("｝", "}")
    )
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {'"', "'", "`"}:
        text = text[1:-1].strip()
    return text


def _validate_source_url(url: str) -> None:
    if url.count("{code}") != 1:
        raise ValueError(
            "接口地址必须原样包含英文占位符 {code}，"
            "例如 http://192.168.1.4:8787/amane/{code}.json"
        )
    parts = urlsplit(url)
    if (
        not parts.hostname
        or parts.username
        or parts.password
        or parts.fragment
        or "{" in parts.netloc
    ):
        raise ValueError("资料接口地址无效")
    if _is_private_literal_host(parts.hostname):
        if parts.scheme not in {"http", "https"}:
            raise ValueError("局域网资料源仅支持 http 或 https")
        port = parts.port
        if port is not None and not (1 <= int(port) <= 65535):
            raise ValueError("资料接口端口无效")
        return
    if parts.scheme != "https" or parts.port not in (None, 443):
        raise ValueError(
            "公网资料源请使用 HTTPS（443）；"
            "局域网请写字面量内网 IP（不要用域名），"
            "例如 http://192.168.1.4:8787/amane/{code}.json"
        )


def _fetch_private_json(url: str) -> bytes:
    """Fetch from an explicitly configured private literal host (LAN SSRF-safe)."""
    origin = urlsplit(url)
    if not _is_private_literal_host(origin.hostname):
        raise FetchError("request host must be a private literal address")
    request = Request(
        url,
        headers={
            "User-Agent": "jav-pilot-custom-metadata",
            "Accept": "application/json,text/plain,*/*;q=0.8",
        },
    )
    opener = build_opener(ProxyHandler({}))
    deadline = time.monotonic() + _PRIVATE_FETCH_TIMEOUT
    try:
        with opener.open(request, timeout=_PRIVATE_FETCH_TIMEOUT) as response:
            final = urlsplit(response.geturl() or url)
            if (
                final.scheme != origin.scheme
                or final.hostname != origin.hostname
                or final.port != origin.port
            ):
                raise FetchError("cross-origin redirect was rejected")
            if not _is_private_literal_host(final.hostname):
                raise FetchError("redirect left the private host")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise FetchError("request timed out")
            raw = response.read(_PRIVATE_FETCH_MAX_BYTES + 1)
            if len(raw) > _PRIVATE_FETCH_MAX_BYTES:
                raise FetchError(f"response exceeded {_PRIVATE_FETCH_MAX_BYTES} bytes")
            return raw
    except HTTPError as exc:
        status = exc.code
        exc.close()
        raise FetchError(f"HTTP {status}") from exc
    except URLError as exc:
        raise FetchError("request failed") from exc
    except TimeoutError as exc:
        raise FetchError("request timed out") from exc


def _coerce_mapped_value(field_name: str, value: object) -> object:
    """Amane-style exports often send studio/publisher/series as a bare string."""

    if field_name not in LIST_FIELDS:
        return value
    if isinstance(value, str):
        clean = value.strip()
        return [clean] if clean else []
    if isinstance(value, (bytes, bytearray)):
        return value
    if isinstance(value, Sequence):
        return value
    return value


def settings(value=None):
    with connection() as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS custom_metadata (id INTEGER PRIMARY KEY CHECK(id=1), data TEXT NOT NULL)"
        )
        if value is not None:
            raw_url, fields = value.get("url"), value.get("fields")
            if not isinstance(raw_url, str) or len(raw_url) > 1000:
                raise ValueError("资料接口地址无效")
            url = _normalize_source_url(raw_url)
            if len(url) > 1000:
                raise ValueError("资料接口地址无效")
            if url:
                _validate_source_url(url)
            if not isinstance(fields, dict):
                raise ValueError("资料字段映射须为 JSON 对象，不能粘贴整份资料数据")
            if url and "code" not in fields:
                raise ValueError("字段映射必须包含 code")
            unknown = sorted(set(fields) - set(METADATA_FIELDS) - {"code"})
            if unknown:
                raise ValueError(
                    "字段映射含不支持的键："
                    + "、".join(unknown)
                    + "（勿填 cover/poster；可用 title/actors/makers 等）"
                )
            for name, path in fields.items():
                if (
                    not isinstance(path, str)
                    or not _FIELD_PATH_RE.fullmatch(path)
                    or len(path) > 160
                ):
                    raise ValueError(f"字段路径无效：{name} → {path!r}")
            db.execute(
                "INSERT OR REPLACE INTO custom_metadata VALUES(1,?)",
                (json.dumps({"url": url, "fields": fields}, ensure_ascii=False),),
            )
        row = db.execute("SELECT data FROM custom_metadata WHERE id=1").fetchone()
        return (
            json.loads(row[0])
            if row
            else {"url": "", "fields": dict(_AMANE_DEFAULT_FIELDS)}
        )


def fetch_fields(code):
    config = settings()
    if not config["url"]:
        raise ValueError("请先配置自定义资料源")
    identity = normalize_catalog_code(code)
    if not identity:
        raise ValueError("番号无效")
    url = config["url"].replace("{code}", quote(identity[0], safe=""))
    host = urlsplit(url).hostname
    try:
        if _is_private_literal_host(host):
            raw = _fetch_private_json(url)
        else:
            raw = fetch_bytes(
                url, timeout=12, max_bytes=1024 * 1024, allowed_origins=(url,)
            )
        data = json.loads(raw)
    except FetchError as exc:
        detail = str(exc).strip() or "request failed"
        raise ValueError(f"自定义资料源读取失败（{detail}），请检查 HTTPS/局域网接口") from exc
    except (TimeoutError, OSError, json.JSONDecodeError, TypeError) as exc:
        raise ValueError("自定义资料源读取失败，请检查接口与字段映射") from exc
    if not isinstance(data, dict):
        raise ValueError("资料源返回无效")
    result = {}
    for name, path in config["fields"].items():
        value = data
        for key in path.split("."):
            if isinstance(value, list) and key.isdigit() and int(key) < len(value):
                value = value[int(key)]
            elif isinstance(value, dict):
                value = value.get(key)
            else:
                value = None
        if value is not None:
            result[name] = _coerce_mapped_value(name, value)
    found = normalize_catalog_code(result.pop("code", None))
    if not found or found[1] != identity[1]:
        raise ValueError("资料源返回的番号不匹配")
    return result
