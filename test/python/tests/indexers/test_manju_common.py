from __future__ import annotations

import pytest

from jav_pilot.indexers.manju_common import (
    clean_drama_title,
    pick_exact_title,
    query_titles,
    title_key,
    titles_match,
)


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
