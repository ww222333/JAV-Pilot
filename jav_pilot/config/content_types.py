"""Shared content-type routing for search sites and metadata scrape."""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

CONTENT_TYPES: tuple[str, ...] = ("jav", "domestic", "tv")
CONTENT_TYPE_SET = frozenset(CONTENT_TYPES)
DEFAULT_CONTENT_TYPE = "jav"
DEFAULT_CONTENT_TYPES: tuple[str, ...] = (DEFAULT_CONTENT_TYPE,)

CONTENT_TYPE_LABELS: dict[str, str] = {
    "jav": "JAV",
    "domestic": "国产",
    "tv": "电视剧",
}


def normalize_content_type(value: object, *, default: str = DEFAULT_CONTENT_TYPE) -> str:
    clean = str(value or "").strip().lower()
    if clean in CONTENT_TYPE_SET:
        return clean
    return default if default in CONTENT_TYPE_SET else DEFAULT_CONTENT_TYPE


def normalize_content_types(
    value: object,
    *,
    default: Sequence[str] = DEFAULT_CONTENT_TYPES,
) -> list[str]:
    raw: Iterable[object]
    if value is None:
        raw = default
    elif isinstance(value, str):
        raw = [part.strip() for part in value.split(",") if part.strip()]
    elif isinstance(value, (list, tuple, set)):
        raw = value
    else:
        raw = default
    ordered: list[str] = []
    seen: set[str] = set()
    for item in raw:
        clean = str(item or "").strip().lower()
        if clean not in CONTENT_TYPE_SET or clean in seen:
            continue
        seen.add(clean)
        ordered.append(clean)
    if not ordered:
        for item in default:
            clean = normalize_content_type(item)
            if clean not in seen:
                seen.add(clean)
                ordered.append(clean)
    return ordered or [DEFAULT_CONTENT_TYPE]


def site_content_types(site: Mapping[str, object] | None) -> list[str]:
    if not isinstance(site, Mapping):
        return list(DEFAULT_CONTENT_TYPES)
    return normalize_content_types(site.get("content_types"))


def site_matches_content_types(
    site: Mapping[str, object] | None,
    selected: object,
    *,
    require_any: bool = True,
) -> bool:
    """True when the site shares at least one content type with ``selected``.

    Empty ``selected`` means "all types" when ``require_any`` is False; when
    ``require_any`` is True an empty selection matches nothing.
    """
    wanted = normalize_content_types(selected, default=())
    if not wanted:
        return not require_any
    have = set(site_content_types(site))
    return bool(have.intersection(wanted))


def empty_priority_by_type() -> dict[str, list[str]]:
    return {item: [] for item in CONTENT_TYPES}


def normalize_priority_by_type(
    value: object,
    *,
    legacy: object = None,
) -> dict[str, list[str]]:
    result = empty_priority_by_type()
    if isinstance(value, dict):
        for key in CONTENT_TYPES:
            raw = value.get(key)
            if isinstance(raw, list):
                result[key] = [
                    str(item).strip()
                    for item in raw
                    if isinstance(item, str) and str(item).strip()
                ]
    if legacy is not None and isinstance(legacy, list) and not result[DEFAULT_CONTENT_TYPE]:
        result[DEFAULT_CONTENT_TYPE] = [
            str(item).strip()
            for item in legacy
            if isinstance(item, str) and str(item).strip()
        ]
    return result


__all__ = [
    "CONTENT_TYPES",
    "CONTENT_TYPE_LABELS",
    "CONTENT_TYPE_SET",
    "DEFAULT_CONTENT_TYPE",
    "DEFAULT_CONTENT_TYPES",
    "empty_priority_by_type",
    "normalize_content_type",
    "normalize_content_types",
    "normalize_priority_by_type",
    "site_content_types",
    "site_matches_content_types",
]
