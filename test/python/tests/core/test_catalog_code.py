from __future__ import annotations

import pytest

from jav_pilot.core.catalog_code import title_catalog_code


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("SSIS-001 河北彩花", "SSIS-001"),
        ("[FHD] ABP-123 完全版", "ABP-123"),
        ("FC2-PPV-1234567 個人撮影", "FC2-PPV-1234567"),
        ("fc2ppv 7654321", "FC2-PPV-7654321"),
        ("MIDV001 無修正", "MIDV-001"),
        # Blocked English tokens must not poison a real maker code.
        ("SSIS-001 STORY-30 冲突双番号", "SSIS-001"),
    ],
)
def test_title_catalog_code_accepts_jav_codes(title: str, expected: str) -> None:
    assert title_catalog_code(title) == expected


@pytest.mark.parametrize(
    "title",
    [
        "高三爱情故事 B中爱情故事 AI真人短剧 30-34集 [+IF线整合] 【国产哥】",
        "高三爱情故事 B中爱情故事 AI真人短剧 Story-30-34集 [+IF线整合]",
        "Story-30 高三爱情故事 AI真人短剧 30-34集",
        "[Story-35]高三爱情故事 35-40集完结",
        "Love.Story.30.AI短剧",
        "AI成人短剧[高三爱情故事_B中爱情故事]1-40集 [含5部 IF篇][45V4P23.6G]",
        "EP30 高三爱情故事",
        "Part-12 特别篇",
        "STORY-30 STORY-35 双假番号",
        "",
        "纯中文标题没有任何番号",
    ],
)
def test_title_catalog_code_rejects_drama_and_release_tokens(title: str) -> None:
    assert title_catalog_code(title) is None
