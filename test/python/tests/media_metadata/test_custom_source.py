from __future__ import annotations

import pytest

from jav_pilot.media_metadata.custom_source import (
    _coerce_mapped_value,
    _normalize_source_url,
    _validate_source_url,
)


@pytest.mark.parametrize(
    "url",
    [
        "http://192.168.1.4:8787/amane/{code}.json",
        "http://10.0.0.8:8000/meta/{code}",
        "https://example.com/meta/{code}",
    ],
)
def test_validate_source_url_accepts_lan_http_and_public_https(url: str) -> None:
    _validate_source_url(url)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ('  http://192.168.1.4:8787/amane/{code}.json  ', 'http://192.168.1.4:8787/amane/{code}.json'),
        ('"http://192.168.1.4:8787/amane/{code}.json"', 'http://192.168.1.4:8787/amane/{code}.json'),
        ('http://192.168.1.4:8787/amane/｛code｝.json', 'http://192.168.1.4:8787/amane/{code}.json'),
    ],
)
def test_normalize_source_url_strips_noise(raw: str, expected: str) -> None:
    cleaned = _normalize_source_url(raw)
    assert cleaned == expected
    _validate_source_url(cleaned)


@pytest.mark.parametrize(
    "url",
    [
        "http://nas.local:8787/amane/{code}.json",
        "http://example.com/meta/{code}",
        "https://example.com:8443/meta/{code}",
        "http://192.168.1.4/amane/SSIS-308.json",
        "",
    ],
)
def test_validate_source_url_rejects_hostname_http_and_bad_shapes(url: str) -> None:
    with pytest.raises(ValueError):
        _validate_source_url(url)


@pytest.mark.parametrize(
    ("field", "raw", "expected"),
    [
        ("makers", "エスワン", ["エスワン"]),
        ("publishers", "S1 NO.1 STYLE", ["S1 NO.1 STYLE"]),
        ("series", "交わる体液、濃密セックス", ["交わる体液、濃密セックス"]),
        ("actors", ["河北彩花"], ["河北彩花"]),
        ("title", "标题", "标题"),
        ("makers", "  ", []),
    ],
)
def test_coerce_mapped_value_wraps_scalar_list_fields(
    field: str, raw: object, expected: object
) -> None:
    assert _coerce_mapped_value(field, raw) == expected
