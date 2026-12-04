from __future__ import annotations

from pathlib import PurePosixPath

import pytest

from jav_pilot.library.archive import archive_category, plan_archive_layout


@pytest.mark.parametrize(
    ("code", "category"),
    [
        ("HGAI117-E1", "HGAI117"),
        ("HGAI117-E2", "HGAI117"),
        ("ABP-123", "ABP"),
        ("FC2-PPV-1234567", "FC2-PPV"),
        ("高三爱情故事", "高三爱情故事"),
        ("高三爱情故事-E1", "高三爱情故事"),
        ("高三爱情故事-E48", "高三爱情故事"),
    ],
)
def test_archive_category_accepts_jav_and_manju_title_codes(
    code: str, category: str
) -> None:
    assert archive_category(code) == category
    layout = plan_archive_layout(
        code=code,
        title=None,
        release_date=None,
        suffix=".mp4",
        variant="original",
    )
    assert layout.category == category
    assert layout.filename.endswith(".mp4")


@pytest.mark.parametrize(
    "code",
    ["", "!!!", "12345", "://bad", ".dot"],
)
def test_archive_category_rejects_unsafe_codes(code: str) -> None:
    with pytest.raises(ValueError):
        archive_category(code)


@pytest.mark.parametrize(
    ("code", "folder", "filename"),
    [
        ("高三爱情故事-E1", "高三爱情故事", "高三爱情故事-E1.mp4"),
        ("高三爱情故事-E2", "高三爱情故事", "高三爱情故事-E2.mp4"),
        ("高三爱情故事", "高三爱情故事", "高三爱情故事.mp4"),
    ],
)
def test_title_episodes_share_series_folder_without_manju_root(
    code: str, folder: str, filename: str
) -> None:
    layout = plan_archive_layout(
        code=code,
        title=None,
        release_date=None,
        suffix=".mp4",
        variant="original",
    )
    assert layout.relative_directory == PurePosixPath(folder)
    assert layout.filename == filename
    assert layout.relative_media_path == PurePosixPath(folder, filename)
    assert "原片" not in layout.filename
    assert "MANJU" not in layout.relative_media_path.parts


def test_non_original_variant_keeps_label_in_filename() -> None:
    layout = plan_archive_layout(
        code="高三爱情故事-E1",
        title=None,
        release_date=None,
        suffix=".mp4",
        variant="chinese_subtitle",
    )
    assert layout.relative_directory == PurePosixPath("高三爱情故事")
    assert layout.filename == "高三爱情故事-E1_中文字幕.mp4"


def test_jav_code_keeps_per_code_folder_without_original_label() -> None:
    layout = plan_archive_layout(
        code="ABP-123",
        title=None,
        release_date=None,
        suffix=".mp4",
        variant="original",
    )
    assert layout.relative_directory == PurePosixPath("ABP", "ABP-123")
    assert layout.filename == "ABP-123.mp4"
