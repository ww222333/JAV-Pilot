from __future__ import annotations

import pytest

from jav_pilot.config.qb_paths import resolve_qb_download_destination
from jav_pilot.config.settings import (
    SettingsError,
    _normalize_organizer,
    validate_organizer_destinations,
)


@pytest.mark.parametrize(
    ("actions", "expected_transfer", "expected_target"),
    [
        ({}, "hardlink", ""),
        ({"transfer": "MOVE", "target_path": "/media/CN"}, "move", "/media/CN"),
        ({"transfer": "copy", "save_path": "/downloads/custom"}, "copy", ""),
    ],
)
def test_normalize_organizer_rule_actions(
    actions: dict[str, object],
    expected_transfer: str,
    expected_target: str,
) -> None:
    normalized = _normalize_organizer(
        {
            "enabled": True,
            "mode": "qbittorrent",
            "rules": [
                {
                    "id": "rule-a",
                    "name": "A",
                    "enabled": True,
                    "priority": 100,
                    "match": {},
                    "actions": actions,
                }
            ],
        }
    )
    assert "transfer" not in normalized
    rule = normalized["rules"][0]
    assert rule["actions"]["transfer"] == expected_transfer
    assert rule["actions"]["target_path"] == expected_target
    assert "save_path" in rule["actions"]


@pytest.mark.parametrize(
    "actions",
    [
        {"transfer": "symlink"},
        {"save_path": "relative/path"},
        {"target_path": "/media/../escape"},
        {"target_path": "C:\\windows\\path"},
    ],
)
def test_normalize_organizer_rule_rejects_bad_actions(
    actions: dict[str, object],
) -> None:
    with pytest.raises(SettingsError):
        _normalize_organizer(
            {
                "rules": [
                    {
                        "id": "bad",
                        "name": "bad",
                        "match": {},
                        "actions": actions,
                    }
                ]
            }
        )


def test_normalize_organizer_drops_global_transfer_blob() -> None:
    normalized = _normalize_organizer(
        {
            "transfer": {"qb": "copy", "web": "hardlink"},
            "rules": [],
        }
    )
    assert "transfer" not in normalized
    assert normalized["rules"] == []


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ({}, ""),
        ({"content_type": "domestic"}, "domestic"),
        ({"content_type": "TV"}, "tv"),
        ({"media_type": "movie"}, ""),
        ({"media_type": "series", "content_type": "jav"}, "jav"),
    ],
)
def test_normalize_organizer_content_type(
    raw: dict[str, object], expected: str
) -> None:
    normalized = _normalize_organizer(
        {
            "rules": [
                {
                    "id": "typed",
                    "name": "typed",
                    "match": {},
                    "actions": raw,
                }
            ]
        }
    )
    actions = normalized["rules"][0]["actions"]
    assert "media_type" not in actions
    assert actions["content_type"] == expected


def test_normalize_organizer_rejects_unknown_content_type() -> None:
    with pytest.raises(SettingsError, match="content_type"):
        _normalize_organizer(
            {
                "rules": [
                    {
                        "id": "bad-type",
                        "name": "bad",
                        "match": {},
                        "actions": {"content_type": "anime"},
                    }
                ]
            }
        )


@pytest.mark.parametrize(
    ("requested", "expected"),
    [
        ("", "/downloads/jav"),
        ("/downloads/jav", "/downloads/jav"),
        ("/downloads/elsewhere", "/downloads/elsewhere"),
        ("/media/custom-dl", "/media/custom-dl"),
    ],
)
def test_resolve_download_destination_allows_absolute_paths(
    requested: str, expected: str
) -> None:
    category, path = resolve_qb_download_destination(
        configured_category="jav",
        configured_save_path="/downloads/jav",
        requested_save_path=requested,
    )
    assert category == "jav"
    assert path == expected


def _rule(*, category: str = "", save_path: str = "", target_path: str = "") -> dict:
    return {
        "id": "rule-a",
        "name": "A",
        "enabled": True,
        "priority": 100,
        "match": {},
        "actions": {
            "category": category,
            "save_path": save_path,
            "target_path": target_path,
            "transfer": "hardlink",
            "tags": "jav-pilot",
        },
    }


def test_validate_organizer_destinations_accepts_mount_paths_and_library_categories() -> None:
    settings = {
        "organizer": {
            "enabled": True,
            "rules": [
                _rule(category="domestic", save_path="/media/nas/下载/国产", target_path="/media/nas/国产"),
                _rule(save_path="/downloads/elsewhere", target_path="/media/nas/日本"),
            ],
        }
    }
    validate_organizer_destinations(
        settings,
        libraries=[
            ("jav", "/downloads/jav"),
            ("domestic", "/downloads/cn"),
        ],
    )


def test_validate_organizer_destinations_rejects_unknown_category() -> None:
    settings = {"organizer": {"rules": [_rule(category="missing")]}}
    with pytest.raises(SettingsError, match="media library category"):
        validate_organizer_destinations(
            settings,
            libraries=[("jav", "/downloads/jav")],
        )
