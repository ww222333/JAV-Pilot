from __future__ import annotations

import pytest

from jav_pilot.indexers.manju_common import (
    clean_drama_title,
    pick_exact_title,
    pick_manju_cover,
    query_titles,
    title_key,
    titles_match,
)
from jav_pilot.indexers.metadata_catalog import image_url_allowed


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("高三爱情故事.S01E31.mp4", "高三爱情故事"),
        ("少妇白洁.第01集.mkv", "少妇白洁"),
        ("恋爱笔记 EP12 1080p", "恋爱笔记"),
        ("普通标题", "普通标题"),
        ("", ""),
        ("/media/国产/高三爱情故事.S01E02.mp4", "高三爱情故事"),
        ("少妇白洁 第12集", "少妇白洁"),
        ("Love Story EP3", "Love Story"),
    ],
)
def test_clean_drama_title(raw: str, expected: str) -> None:
    assert clean_drama_title(raw) == expected


@pytest.mark.parametrize(
    ("left", "right", "ok"),
    [
        ("高三爱情故事", "高三爱情故事", True),
        ("高三 爱情故事", "高三爱情故事", True),
        ("高三爱情故事", "高三恋爱故事", False),
        ("", "高三爱情故事", False),
        ("ABC", "abc", True),
    ],
)
def test_titles_match(left: str, right: str, ok: bool) -> None:
    assert titles_match(left, right) is ok


def test_query_titles_prefers_file_path_and_dedupes() -> None:
    assert query_titles("高三爱情故事.S01E01", "/x/高三爱情故事.S01E02.mp4") == [
        "高三爱情故事"
    ]
    assert query_titles("", None) == []
    assert query_titles("!!!", None) == []


def test_pick_exact_title_rejects_near_miss_and_prefers_duanju() -> None:
    hits = [
        ("manju", "a", "高三爱情故事续"),
        ("duanju", "b", "高三爱情故事"),
        ("manju", "c", "高三爱情故事"),
    ]
    assert pick_exact_title(hits, "别的剧", title_of=lambda item: item[2]) is None
    picked = pick_exact_title(
        hits,
        "高三爱情故事",
        title_of=lambda item: item[2],
        prefer=lambda item: item[0] == "duanju",
    )
    assert picked == ("duanju", "b", "高三爱情故事")
    assert title_key("高三·爱情故事") == title_key("高三爱情故事")


@pytest.mark.parametrize(
    ("candidates", "html", "expected_host"),
    [
        (
            ("https://expose.eisees.com/upload_01/upload/20260828/a.jpg?auth=1",),
            'https://pic.qnlycc.cn/upload_01/upload/20260828/2026082822310854728.jpg?auth_key=abc',
            "pic.qnlycc.cn",
        ),
        (
            ("https://pic.qnlycc.cn/upload_01/upload/20260924/x.jpg?auth_key=1",),
            "",
            "pic.qnlycc.cn",
        ),
        (
            ("https://expose.eisees.com/upload_01/upload/20260828/a.jpg?auth=1",),
            'data-src="https://pic.adjykj.com/upload_01/upload/20260826/2026082616421641785.jpg?auth_key=1"',
            "pic.adjykj.com",
        ),
        (("",), "", ""),
    ],
)
def test_pick_manju_cover_prefers_qnlycc(
    candidates: tuple[str, ...], html: str, expected_host: str
) -> None:
    cover = pick_manju_cover(*candidates, html=html)
    if not expected_host:
        assert cover == ""
    else:
        assert expected_host in cover


@pytest.mark.parametrize(
    ("profile", "url", "ok"),
    [
        (
            "huangguoai",
            "https://pic.qnlycc.cn/upload_01/upload/20260924/2026092411173970764.jpg?auth_key=1",
            True,
        ),
        (
            "huangguoai",
            "https://pic.adjykj.com/upload_01/upload/20260826/2026082616421641785.jpg?auth_key=1",
            True,
        ),
        (
            "crdj91",
            "https://pic.qnlycc.cn/upload_01/upload/20260828/2026082822310854728.jpg?auth_key=1",
            True,
        ),
        (
            "aihuangdou",
            "https://expose.eisees.com/upload_01/upload/20260828/a.jpg?auth=1",
            False,
        ),
        (
            "huangguoai",
            "https://evil.example/upload_01/upload/20260924/x.jpg",
            False,
        ),
        (
            "huangguoai",
            "https://pic.hfdqcn.cn/upload_01/upload/20260924/2026092411173970764.jpg?auth_key=1",
            True,
        ),
    ],
)
def test_manju_cdn_image_allowlist(profile: str, url: str, ok: bool) -> None:
    assert image_url_allowed(profile, url, "https://huangguoai.com") is ok


def test_manju_cdn_image_allowlist_auto_allows_pic_prefix() -> None:
    url = "https://pic.brandnew.example/upload_01/upload/20260826/a.jpg?auth_key=1"
    assert image_url_allowed("huangguoai", url, "https://huangguoai.com") is True


def test_manju_cdn_image_allowlist_respects_custom_hosts() -> None:
    # Non-pic hosts still need an explicit whitelist entry.
    url = "https://cdn.newcdn.example/upload_01/upload/20260826/a.jpg?auth_key=1"
    assert image_url_allowed("huangguoai", url, "https://huangguoai.com") is False
    assert (
        image_url_allowed(
            "huangguoai",
            url,
            "https://huangguoai.com",
            image_cdn_hosts=["cdn.newcdn.example"],
        )
        is True
    )


def test_pick_manju_cover_uses_custom_cdn_hosts() -> None:
    cover = pick_manju_cover(
        "https://expose.eisees.com/a.jpg",
        html='data-src="https://cdn.newcdn.example/upload_01/upload/20260826/a.jpg?auth_key=1"',
        cdn_hosts=["cdn.newcdn.example"],
    )
    assert "cdn.newcdn.example" in cover
