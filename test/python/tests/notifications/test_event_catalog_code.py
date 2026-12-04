from __future__ import annotations

import pytest

from jav_pilot.notifications.errors import NotificationError
from jav_pilot.notifications.events import completed_event, event_catalog_code


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("SSIS-001", "SSIS-001"),
        ("abp123", "ABP-123"),
        ("FC2-PPV-1234567", "FC2-PPV-1234567"),
        ("高三爱情故事-E1", "高三爱情故事-E1"),
        ("高三爱情故事", "高三爱情故事"),
    ],
)
def test_event_catalog_code_accepts_jav_and_manju(raw: str, expected: str) -> None:
    assert event_catalog_code(raw) == expected


@pytest.mark.parametrize("raw", ["", "!!!", "12345", "://bad"])
def test_event_catalog_code_rejects_invalid(raw: str) -> None:
    with pytest.raises(NotificationError):
        event_catalog_code(raw)


def test_completed_event_accepts_manju_title_code() -> None:
    event = completed_event(
        source="web_download",
        entity_id="job-1",
        code="高三爱情故事-E1",
    )
    assert event.code == "高三爱情故事-E1"
    assert event.status == "completed"
