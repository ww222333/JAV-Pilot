from __future__ import annotations

from pathlib import Path

import pytest

import sqlite3
from contextlib import closing

from jav_pilot.manju_collect.parser import list_page_url, parse_detail_html, parse_list_html
from jav_pilot.manju_collect.store import ManjuCollectError, ManjuCollectStore

SAMPLE_LIST = """
<html><body>
<a class="hg-drama-card__cover-link" href="/video/123/">
  <img alt="测试短剧" data-src="https://pic.example/cover.jpg" />
  <span class="hg-drama-card__score">9.5分</span>
  <span class="hg-drama-card__episode">更新至12集</span>
  <span class="hg-drama-card__views"><img src="/x.svg"/>36.8w</span>
</a>
<a class="hg-drama-card__title" href="/video/123/">测试短剧</a>
<a class="hg-drama-card__cover-link" href="/video/456/">
  <img alt="另一部" data-src="https://pic.example/b.jpg" />
  <span class="hg-drama-card__score">8.0分</span>
  <span class="hg-drama-card__episode">全10集</span>
</a>
<a href="/ai-duanju/hot/2/">下一页</a>
<a href="/ai-duanju/hot/5/">5</a>
</body></html>
"""

SAMPLE_DETAIL = """
<html><head>
<meta property="og:title" content="详情标题 - 黄果短剧" />
<meta property="og:description" content="这是简介" />
<meta property="og:image" content="https://pic.example/d.jpg" />
</head><body>
<a href="/tag/xiandai/">现代</a>
</body></html>
"""


@pytest.mark.parametrize(
    ("channel", "page", "expected"),
    [
        ("ai-duanju", 1, "https://d2f1636icqru0f.cloudfront.net/ai-duanju/"),
        ("ai-manju", 2, "https://d2f1636icqru0f.cloudfront.net/ai-manju/hot/2/"),
        ("ai-duanju", 0, "https://d2f1636icqru0f.cloudfront.net/ai-duanju/"),
    ],
)
def test_list_page_url(channel: str, page: int, expected: str) -> None:
    assert list_page_url(channel, page) == expected


def test_list_page_url_rejects_unknown_channel() -> None:
    with pytest.raises(ValueError, match="unsupported"):
        list_page_url("other")


def test_parse_list_html_cards() -> None:
    parsed = parse_list_html(SAMPLE_LIST, channel="ai-duanju")
    assert parsed["count"] == 2
    assert parsed["next_page"] == 5
    first = parsed["items"][0]
    assert first["external_id"] == "123"
    assert first["title"] == "测试短剧"
    assert first["cover_url"].startswith("https://pic.example/")
    assert "9.5" in str(first["score"])
    assert "12" in str(first["episode_text"])


def test_parse_detail_html() -> None:
    detail = parse_detail_html(SAMPLE_DETAIL, detail_url="https://x/video/123/")
    assert detail["title"] == "详情标题"
    assert detail["description"] == "这是简介"
    assert detail["cover_url"].endswith("d.jpg")
    assert detail["external_id"] == "123"
    assert "现代" in detail["tags"]


def test_store_upsert_and_jobs(tmp_path: Path) -> None:
    store = ManjuCollectStore(tmp_path / "collect.sqlite3")
    job = store.create_job(
        site_id="huangguoai",
        mode="list",
        content_type="tv",
        channels=["ai-duanju"],
        interval_min=1,
        interval_max=2,
        pause_every=10,
        pause_seconds=5,
        save_images=False,
        max_pages=3,
    )
    assert job["status"] == "pending"
    assert job["channels"] == ["ai-duanju"]
    assert job["content_type"] == "tv"

    title = store.upsert_title(
        site_id="huangguoai",
        content_type="tv",
        content_kind="ai-duanju",
        external_id="123",
        title="测试短剧",
        cover_url="https://pic.example/cover.jpg",
        score="9.5分",
        episode_text="更新至12集",
        tags=["现代"],
        detail_url="https://x/video/123/",
        list_payload={"external_id": "123"},
    )
    assert title["title"] == "测试短剧"
    assert title["content_type"] == "tv"
    assert title["content_kind"] == "ai-duanju"
    again = store.upsert_title(
        site_id="huangguoai",
        content_type="domestic",
        content_kind="ai-duanju",
        external_id="123",
        title="测试短剧改",
        description="简介",
        mark_detail=True,
    )
    assert again["title"] == "测试短剧改"
    assert again["content_type"] == "domestic"
    assert again["description"] == "简介"
    assert again["detail_collected_at"] > 0
    cleared = store.upsert_title(
        site_id="huangguoai",
        content_type="domestic",
        content_kind="ai-duanju",
        external_id="123",
        description="",
        mark_detail=True,
    )
    assert cleared["description"] == ""

    listed = store.list_titles(
        site_id="huangguoai", content_type="domestic", content_kind="ai-duanju"
    )
    assert listed["total"] == 1
    assert store.list_titles(content_type="jav")["total"] == 0

    with pytest.raises(ManjuCollectError):
        store.create_job(site_id="huangguoai", mode="list", channels=["nope"])

    cover = store.covers_dir / "huangguoai" / "ai-duanju" / "123.jpg"
    cover.parent.mkdir(parents=True, exist_ok=True)
    cover.write_bytes(b"jpeg-bytes")
    store.upsert_title(
        site_id="huangguoai",
        content_type="domestic",
        content_kind="ai-duanju",
        external_id="123",
        cover_local_path=str(cover),
    )
    resolved = store.resolve_cover_path(int(again["id"]))
    assert resolved == cover.resolve()
    with pytest.raises(ManjuCollectError):
        store.resolve_cover_path(999999)


def test_store_migrates_legacy_schema_without_content_type(tmp_path: Path) -> None:
    db = tmp_path / "legacy.sqlite3"
    with closing(sqlite3.connect(db)) as connection:
        connection.executescript(
            """
            CREATE TABLE manju_titles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                site_id TEXT NOT NULL,
                content_kind TEXT NOT NULL,
                external_id TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                cover_url TEXT NOT NULL DEFAULT '',
                cover_local_path TEXT NOT NULL DEFAULT '',
                score TEXT NOT NULL DEFAULT '',
                episode_text TEXT NOT NULL DEFAULT '',
                views TEXT NOT NULL DEFAULT '',
                tags TEXT NOT NULL DEFAULT '[]',
                detail_url TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                list_payload TEXT NOT NULL DEFAULT '{}',
                detail_payload TEXT NOT NULL DEFAULT '{}',
                collected_at REAL NOT NULL DEFAULT 0,
                detail_collected_at REAL NOT NULL DEFAULT 0,
                UNIQUE(site_id, content_kind, external_id)
            );
            CREATE TABLE manju_collect_jobs (
                id TEXT PRIMARY KEY,
                site_id TEXT NOT NULL,
                mode TEXT NOT NULL,
                channels TEXT NOT NULL,
                interval_min REAL NOT NULL DEFAULT 1,
                interval_max REAL NOT NULL DEFAULT 3,
                pause_every INTEGER NOT NULL DEFAULT 0,
                pause_seconds REAL NOT NULL DEFAULT 0,
                save_images INTEGER NOT NULL DEFAULT 0,
                force_detail INTEGER NOT NULL DEFAULT 0,
                max_pages INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL,
                progress_done INTEGER NOT NULL DEFAULT 0,
                progress_total INTEGER NOT NULL DEFAULT 0,
                progress_message TEXT NOT NULL DEFAULT '',
                error TEXT NOT NULL DEFAULT '',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );
            INSERT INTO manju_titles (
                site_id, content_kind, external_id, title, collected_at
            ) VALUES ('huangguoai', 'ai-manju', '1', '旧条目', 1);
            """
        )
        connection.commit()

    store = ManjuCollectStore(db)
    listed = store.list_titles()
    assert listed["total"] == 1
    assert listed["items"][0]["content_type"] == "tv"
    job = store.create_job(
        site_id="huangguoai",
        mode="list",
        content_type="domestic",
        channels=["ai-manju"],
    )
    assert job["content_type"] == "domestic"
    updated = store.update_job_settings(
        str(job["id"]),
        interval_min=2,
        interval_max=5,
        max_pages=4,
    )
    assert updated["interval_min"] == 2
    assert updated["interval_max"] == 5
    assert updated["max_pages"] == 4
    store.delete_job(str(job["id"]))
    with pytest.raises(ManjuCollectError):
        store.get_job(str(job["id"]))
