from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from jav_pilot.config.qb_libraries import QbLibraryProfile
from jav_pilot.web_download.library_target import (
    effective_job_library_root,
    resolve_web_archive_target,
)


def _profile(
    profile_id: str,
    *,
    kind: str,
    app_library_path: str,
    web_download_path: str = "",
) -> QbLibraryProfile:
    return QbLibraryProfile(
        id=profile_id,
        name=profile_id,
        category=profile_id,
        tags="jav-pilot",
        save_path="/downloads/staging",
        library_path="",
        app_library_path=app_library_path,
        kind=kind,
        web_download_path=web_download_path,
    )


PROFILES = [
    _profile("jav", kind="jav", app_library_path="/media/JAV"),
    _profile("cn", kind="domestic", app_library_path="/media/CN"),
    _profile("tv", kind="tv", app_library_path="/media/TV"),
]


def _patch_libraries(profiles: list[QbLibraryProfile]):
    config = MagicMock()
    config.qbittorrent.libraries = profiles
    return patch(
        "jav_pilot.web_download.library_target.AppConfig.from_env",
        return_value=config,
    )


@pytest.mark.parametrize(
    ("library_id", "content_type", "expected"),
    [
        ("", "", ("", "")),
        ("cn", "", ("cn", "/media/CN")),
        ("cn", "tv", ("cn", "/media/CN")),
        ("", "tv", ("tv", "/media/TV")),
        ("", "domestic", ("cn", "/media/CN")),
        ("", "jav", ("jav", "/media/JAV")),
        ("", "unknown-kind-falls-auto", None),
    ],
)
def test_resolve_web_archive_target(
    library_id: str,
    content_type: str,
    expected: tuple[str, str] | None,
) -> None:
    with _patch_libraries(PROFILES):
        if expected is None:
            with pytest.raises(ValueError, match="content type"):
                resolve_web_archive_target(
                    library_id=library_id,
                    content_type=content_type,
                )
            return
        assert (
            resolve_web_archive_target(
                library_id=library_id,
                content_type=content_type,
            )
            == expected
        )


def test_resolve_web_archive_target_unknown_library() -> None:
    with _patch_libraries(PROFILES):
        with pytest.raises(ValueError, match="not found"):
            resolve_web_archive_target(library_id="missing")


def test_resolve_web_archive_target_kind_miss_is_auto() -> None:
    with _patch_libraries(PROFILES[:1]):
        assert resolve_web_archive_target(content_type="tv") == ("", "")


@pytest.mark.parametrize(
    ("job_path", "default", "expected"),
    [
        ("", "/media/default", "/media/default"),
        ("/media/CN", "/media/default", "/media/CN"),
        ("  /media/TV  ", "/media/default", "/media/TV"),
    ],
)
def test_effective_job_library_root(
    job_path: str, default: str, expected: str
) -> None:
    root = effective_job_library_root({"library_path": job_path}, default)
    assert root == Path(expected)


def test_resolve_web_archive_target_prefers_web_download_path() -> None:
    profiles = [
        _profile(
            "jav",
            kind="jav",
            app_library_path="/media/JAV",
            web_download_path="/media/WEB-JAV",
        ),
        _profile("cn", kind="domestic", app_library_path="/media/CN"),
    ]
    with _patch_libraries(profiles):
        assert resolve_web_archive_target(library_id="jav") == ("jav", "/media/WEB-JAV")
        assert resolve_web_archive_target(content_type="jav") == ("jav", "/media/WEB-JAV")
        # empty web path falls back to app library path
        assert resolve_web_archive_target(library_id="cn") == ("cn", "/media/CN")
