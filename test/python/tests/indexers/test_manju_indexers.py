from __future__ import annotations

import json

import pytest

from jav_pilot.core.models import SearchBounds
from jav_pilot.indexers.aihuangdou import AihuangdouIndexer
from jav_pilot.indexers.crdj91 import Crdj91Indexer
from jav_pilot.indexers.huangguoai import HuangguoaiIndexer
from jav_pilot.indexers.huangguodrama import HuangguodramaIndexer
from jav_pilot.indexers.javday_manju import JavdayManjuIndexer
from jav_pilot.config.source_catalog import MANJU_METADATA_IDS, additional_sites


def _bounds(**kwargs) -> SearchBounds:
    return SearchBounds(page=1, limit=20, fetch_magnets=False, **kwargs)


def test_manju_sites_are_domestic_only() -> None:
    sites = {site["id"]: site for site in additional_sites()}
    for site_id in MANJU_METADATA_IDS:
        assert site_id in sites
        assert sites[site_id]["content_types"] == ["tv"]
        assert sites[site_id]["enabled"] is False
        assert "metadata_search" in sites[site_id]["capabilities"]


def test_huangguoai_search_requires_exact_title(monkeypatch: pytest.MonkeyPatch) -> None:
    indexer = HuangguoaiIndexer()
    cover = (
        "https://pic.qnlycc.cn/upload_01/upload/20260924/"
        "2026092411173970764.jpg?auth_key=abc"
    )
    payload = {
        "status": 1,
        "data": {
            "items": [
                {"id": 1, "title": "高三爱情故事续"},
                {"id": 2, "title": "高三爱情故事", "cover": cover},
            ]
        },
    }

    def fake_fetch(url: str, bounds, **kwargs):
        assert "/api/search?" in url
        return json.dumps(payload)

    monkeypatch.setattr(indexer, "_fetch", fake_fetch)
    results = indexer.search("高三爱情故事", _bounds())
    assert len(results) == 1
    assert results[0].code == "高三爱情故事"
    assert results[0].url.endswith("/video/2/")
    assert results[0].metadata.get("cover") == cover

    payload["data"]["items"] = [{"id": 1, "title": "高三爱情故事续"}]
    assert indexer.search("高三爱情故事", _bounds()) == ()


def test_huangguodrama_parses_rsc_and_exact_match(monkeypatch: pytest.MonkeyPatch) -> None:
    indexer = HuangguodramaIndexer()
    html = (
        'prefix "href":"/drama-library/117/",{"aria-label":"高三爱情故事"} '
        '"href":"/drama-library/118/",{"aria-label":"别的剧"}'
    )
    monkeypatch.setattr(indexer, "_fetch", lambda url, bounds, **kwargs: html)
    results = indexer.search("高三爱情故事", _bounds())
    assert len(results) == 1
    assert results[0].url.endswith("/drama-library/117/")
    assert results[0].metadata.get("cover", "").endswith("/drama-library/covers/117.webp")


def test_crdj91_prefers_duanju_path(monkeypatch: pytest.MonkeyPatch) -> None:
    indexer = Crdj91Indexer()
    cover = (
        "https://pic.qnlycc.cn/upload_01/upload/20260828/"
        "2026082822310854728.jpg?auth_key=abc"
    )
    html = (
        '<a class="card" href="https://91crdjai.com/manju/slug-a/" '
        'data-track-item-name="少妇白洁"></a>'
        f'<img data-src="{cover}">'
        '<a class="card" href="https://91crdjai.com/duanju/slug-b/" '
        'data-track-item-name="少妇白洁"></a>'
        f'<img class="p-img" data-src="{cover}">'
        '<a class="card" href="https://91crdjai.com/xiaoshuo/slug-c/" '
        'data-track-item-name="少妇白洁"></a>'
    )
    monkeypatch.setattr(indexer, "_fetch", lambda url, bounds, **kwargs: html)
    results = indexer.search("少妇白洁", _bounds())
    assert len(results) == 1
    assert "/duanju/slug-b/" in results[0].url
    assert results[0].metadata.get("cover") == cover
    assert results[0].metadata.get("details_resolved") is False


def test_aihuangdou_search_hits(monkeypatch: pytest.MonkeyPatch) -> None:
    indexer = AihuangdouIndexer()
    cover = (
        "https://pic.qnlycc.cn/upload_01/upload/20260828/"
        "2026082822310854728.jpg?auth_key=abc"
    )
    html = (
        '<a class="poster-link" href="/drama/99/" '
        'data-track-item-name="高三爱情故事"></a>'
        f'<img class="poster-img" data-src="{cover}">'
        '<a class="poster-link" href="/drama/100/" '
        'data-track-item-name="高三恋爱故事"></a>'
    )
    monkeypatch.setattr(indexer, "_fetch", lambda url, bounds, **kwargs: html)
    results = indexer.search("高三爱情故事", _bounds())
    assert len(results) == 1
    assert results[0].url.endswith("/drama/99/")
    assert results[0].metadata.get("cover") == cover
    assert results[0].metadata.get("details_resolved") is False
    assert indexer.search("不存在的剧", _bounds()) == ()


def test_javday_manju_search_cjk(monkeypatch: pytest.MonkeyPatch) -> None:
    indexer = JavdayManjuIndexer()
    html = (
        '<a href="/videos/abc123/" title="高三爱情故事">'
        '<img alt="高三爱情故事"></a>'
        '<a href="/videos/page/" title="高三爱情故事"></a>'
    )
    monkeypatch.setattr(indexer, "_fetch", lambda url, bounds, **kwargs: html)
    assert "/search/wd/" in (
        indexer.base_url + "/search/wd/"
    )
    results = indexer.search("高三爱情故事", _bounds())
    assert len(results) == 1
    assert results[0].url.endswith("/videos/abc123/")


def test_huangguoai_resolve_keeps_plot_and_cover(monkeypatch: pytest.MonkeyPatch) -> None:
    from jav_pilot.core.models import SearchResult, SourceDetails

    indexer = HuangguoaiIndexer()
    cover = (
        "https://pic.qnlycc.cn/upload_01/upload/20260924/"
        "2026092411173970764.jpg?auth_key=abc"
    )
    plot = "2000年前后，B中老师老施离婚后净身出户。"
    payload = {
        "status": 1,
        "data": {
            "id": 117,
            "title": "高三爱情故事",
            "description": plot,
            "cover": cover,
            "tags": ["校园", "初恋"],
            "created_at": "2026-09-09 00:00:00",
            "episode_count": 48,
            "is_finished": False,
            "author": {"name": "黄果官方"},
            "actors": [],
        },
    }
    result = SearchResult(
        source="huangguoai",
        title="高三爱情故事",
        url="https://huangguoai.com/video/117/",
        code="高三爱情故事",
        details=SourceDetails(title="高三爱情故事"),
        metadata={"cover": cover, "external_id": "117"},
    )
    monkeypatch.setattr(
        indexer, "_fetch", lambda url, bounds, **kwargs: json.dumps(payload)
    )
    resolved = indexer.resolve(result, _bounds())
    assert resolved.metadata.get("description", "").startswith("更新至48集")
    assert plot in str(resolved.metadata.get("description") or "")
    assert resolved.metadata.get("cover") == cover
    assert [tag.label for tag in resolved.details.tags] == ["校园", "初恋"]


def test_work_source_exposes_description() -> None:
    from jav_pilot.core.models import SearchResult, SourceDetails
    from jav_pilot.search.engine import _work_source

    result = SearchResult(
        source="huangguoai",
        title="高三爱情故事",
        url="https://huangguoai.com/video/117/",
        code="高三爱情故事",
        details=SourceDetails(title="高三爱情故事"),
        metadata={
            "description": "剧情简介正文",
            "details_resolved": True,
            "images_resolved": True,
            "cover": "https://pic.qnlycc.cn/cover.jpg",
            "images": [{"kind": "cover", "url": "https://pic.qnlycc.cn/cover.jpg"}],
        },
    )
    source = _work_source("huangguoai", result)
    assert source.description == "剧情简介正文"
    assert source.to_dict()["description"] == "剧情简介正文"
    assert source.images[0].kind == "cover"
