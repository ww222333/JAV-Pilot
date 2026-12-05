from __future__ import annotations

import pytest

from jav_pilot.torrent.organizer_history import (
    OrganizerHistoryError,
    OrganizerHistoryStore,
)


@pytest.fixture()
def store(tmp_path):
    return OrganizerHistoryStore(tmp_path / "organizer_history.sqlite3")


@pytest.mark.parametrize(
    ("status", "mode"),
    [
        ("success", "hardlink"),
        ("failed", "move"),
        ("success", "copy"),
    ],
)
def test_record_and_list_transfers(
    store: OrganizerHistoryStore, status: str, mode: str
) -> None:
    record = store.record(
        channel="qb",
        status=status,
        title="Sample",
        code="ABC-123",
        info_hash="a" * 40,
        source_path="/downloads/jav/ABC-123",
        target_path="/media/JAV/ABC-123",
        transfer_mode=mode,
        size_bytes=1024,
        error="boom" if status == "failed" else "",
        rule_id="default-movie",
    )
    assert record["status"] == status
    assert record["transfer_mode"] == mode
    listed = store.list(limit=10, offset=0, status=status)
    assert listed["count"] == 1
    assert listed["items"][0]["code"] == "ABC-123"


def test_list_filters_and_pagination(store: OrganizerHistoryStore) -> None:
    for index in range(3):
        store.record(
            channel="web" if index % 2 else "qb",
            status="success" if index < 2 else "failed",
            code=f"CODE-{index}",
            source_path=f"/src/{index}",
            target_path=f"/dst/{index}",
            transfer_mode="hardlink",
            size_bytes=index,
        )
    all_rows = store.list(limit=2, offset=0)
    assert all_rows["count"] == 3
    assert len(all_rows["items"]) == 2
    assert all_rows["has_more"] is True
    failed = store.list(status="failed")
    assert failed["count"] == 1
    assert failed["items"][0]["code"] == "CODE-2"


def test_delete_and_clear(store: OrganizerHistoryStore) -> None:
    first = store.record(
        channel="qb",
        status="success",
        code="KEEP",
        transfer_mode="move",
    )
    second = store.record(
        channel="web",
        status="failed",
        code="DROP",
        transfer_mode="copy",
        error="nope",
    )
    assert store.delete(int(second["id"])) is True
    assert store.delete(999_999) is False
    remaining = store.list()
    assert remaining["count"] == 1
    assert remaining["items"][0]["id"] == first["id"]
    assert store.clear() == 1
    assert store.list()["count"] == 0


@pytest.mark.parametrize(
    "kwargs",
    [
        {"channel": "ftp", "status": "success"},
        {"channel": "qb", "status": "running"},
        {"channel": "qb", "status": "success", "transfer_mode": "symlink"},
    ],
)
def test_record_rejects_invalid_values(
    store: OrganizerHistoryStore, kwargs: dict[str, object]
) -> None:
    with pytest.raises(OrganizerHistoryError):
        store.record(**kwargs)  # type: ignore[arg-type]


def test_list_rejects_invalid_status(store: OrganizerHistoryStore) -> None:
    with pytest.raises(OrganizerHistoryError, match="status"):
        store.list(status="running")
