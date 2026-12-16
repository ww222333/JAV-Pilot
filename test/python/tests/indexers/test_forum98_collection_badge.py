from unittest.mock import patch

from jav_pilot.core.models import SearchBounds
from jav_pilot.indexers.forum98 import Forum98Indexer, result_for
from jav_pilot.search.engine import aggregate_results


def _row(thread_id, title):
    return {
        "external_id": thread_id, "title": title,
        "content_kind": "cn-original", "magnets": [],
    }


def test_only_local_search_hits_are_marked_as_collected():
    local = _row("101", "Local fixture")
    live = _row("102", "Live fixture")
    with (
        patch("jav_pilot.indexers.forum98.manju_collect_store") as store,
        patch("jav_pilot.indexers.forum98.ForumBrowser") as browser,
        patch("jav_pilot.indexers.forum98.parse_hits", return_value=[live, local]),
    ):
        store.return_value.forum98_matches.return_value = [local]
        session = browser.return_value.__enter__.return_value
        session._page = None
        session.search_forum.return_value = "fixture"
        records = Forum98Indexer().search("fixture", SearchBounds(fetch_magnets=False))

    sources = {work.title: work.to_dict()["sources"][0] for work in aggregate_results(records)}
    assert sources["Local fixture"]["from_collection"] is True
    assert "from_collection" not in sources["Live fixture"]


def test_canonical_aggregation_retains_local_provenance():
    records = [
        result_for(_row("101", "ABC-123 fixture")),
        result_for(_row("102", "ABC-123 fixture"), from_collection=True),
    ]
    (work,) = aggregate_results(records)
    assert len(work.sources) == 1
    assert work.to_dict()["sources"][0]["from_collection"] is True
