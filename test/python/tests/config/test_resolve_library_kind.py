from __future__ import annotations

import pytest

from jav_pilot.config.qb_libraries import (
    QbLibraryProfile,
    resolve_library,
    resolve_library_by_kind,
)
from jav_pilot.config.qb_paths import QbPathError


def _profile(
    profile_id: str,
    *,
    kind: str = "jav",
    name: str = "",
    app_library_path: str = "/media/JAV",
) -> QbLibraryProfile:
    return QbLibraryProfile(
        id=profile_id,
        name=name or profile_id,
        category=profile_id,
        tags="jav-pilot",
        save_path="/downloads/staging",
        library_path="",
        app_library_path=app_library_path,
        kind=kind,
    )


PROFILES = (
    _profile("jav", kind="jav", name="日本", app_library_path="/media/JAV"),
    _profile("cn", kind="domestic", name="国产", app_library_path="/media/CN"),
    _profile("tv", kind="tv", name="电视剧", app_library_path="/media/TV"),
)


@pytest.mark.parametrize(
    ("kind", "expected_id"),
    [
        ("jav", "jav"),
        ("domestic", "cn"),
        ("tv", "tv"),
        ("", None),
        ("unknown", None),
    ],
)
def test_resolve_library_by_kind(kind: str, expected_id: str | None) -> None:
    matched = resolve_library_by_kind(PROFILES, kind or None)
    assert (matched.id if matched else None) == expected_id


@pytest.mark.parametrize(
    ("library_id", "kind", "expected_id"),
    [
        ("cn", "tv", "cn"),
        ("", "tv", "tv"),
        ("", "jav", "jav"),
        ("", "", "jav"),
        ("", "missing", "jav"),
    ],
)
def test_resolve_library_prefers_id_then_kind(
    library_id: str, kind: str, expected_id: str
) -> None:
    profile = resolve_library(
        PROFILES,
        library_id=library_id or None,
        kind=kind or None,
    )
    assert profile.id == expected_id


def test_resolve_library_missing_id_raises() -> None:
    with pytest.raises(QbPathError, match="not found"):
        resolve_library(PROFILES, library_id="nope")
