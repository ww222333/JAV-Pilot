"""Chinese script helpers (Traditional ↔ Simplified) via OpenCC."""

from __future__ import annotations

from functools import lru_cache

from opencc import OpenCC


@lru_cache(maxsize=2)
def _converter(config: str) -> OpenCC:
    return OpenCC(config)


def to_simplified(value: object) -> str:
    """Convert Traditional Chinese text to Simplified; leave other scripts as-is."""
    text = str(value or "")
    if not text:
        return ""
    return _converter("t2s").convert(text)


def to_traditional(value: object) -> str:
    """Convert Simplified Chinese text to Traditional; leave other scripts as-is."""
    text = str(value or "")
    if not text:
        return ""
    return _converter("s2t").convert(text)


__all__ = ["to_simplified", "to_traditional"]
