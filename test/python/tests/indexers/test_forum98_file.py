"""Offline Discuz -> search -> real multipart encoder; no real HTTP or torrent jobs."""

import hashlib
import html
import http.server
import threading
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from unittest.mock import Mock, MagicMock, patch

import pytest

from jav_pilot.api.routes.downloads import DownloadRoutes
from jav_pilot.api.services.torrents import submit_qb_download
from jav_pilot.config.app_config import QbittorrentConfig
from jav_pilot.core.models import SearchBounds
from jav_pilot.core.observability import emit_json_log
from jav_pilot.indexers import forum98
from jav_pilot.indexers.forum98 import Forum98AttachmentError, Forum98Indexer, Forum98PreparationRequired, ForumBrowser, parse_hits, prepare_torrent, resolve, result_for
from jav_pilot.indexers.torznab import TorznabError, inspect_torrent_video, parse_torrent, torrent_v1_infohash
from jav_pilot.library import cloud_download
from jav_pilot.manju_collect.forum98 import ORIGIN, parse_detail, parse_list, thread_url, torrent_attachments
from jav_pilot.manju_collect.store import ManjuCollectStore
from jav_pilot.net.attachment_http import (
    AttachmentResponse, AttachmentTransportError, _attachment_origin, _redirect_origin_error,
    fetch_attachment,
)
from jav_pilot.net.browser_fetcher import BrowserInteractionRequired
from jav_pilot.net.challenges import is_challenge
from jav_pilot.search.detail_prefetch import _magnet_group
from jav_pilot.search.engine import aggregate_results
from jav_pilot.torrent.magnet import parse_magnet
from jav_pilot.torrent.qbittorrent import (
    AddDownloadRequest, DownloaderError, QbittorrentClient, _normalize_probe_magnets,
)


INFO = b"d6:lengthi5e4:name5:a.bin12:piece lengthi8e6:pieces20:01234567890123456789e"
BODY = b"d4:info" + INFO + b"e"
HASH = hashlib.sha1(INFO, usedforsecurity=False).hexdigest()
MAGNET = f"magnet:?xt=urn:btih:{HASH}"
ROW = dict(external_id="101", title="ABC-123 fixture", content_kind="cn-original", magnets=[MAGNET])
ANCHOR = '<a href="forum.php?mod=attachment&amp;aid=YWJjZA%3D%3D">example.TORRENT</a>'
HTML = f"""
<div id="pt"><a href="/forum-2-1.html">Board</a></div>
<h1 id="thread_subject">ABC-123 fixture</h1>
<div id="post_7">
<table><tr><td id="postmessage_7">{MAGNET}
<div class="quote">{ANCHOR.replace('YWJjZA', 'quote')}</div></td></tr></table>
<div class="pattl">{ANCHOR}</div></div>
<div id="post_8"><td id="postmessage_8">reply</td>{ANCHOR.replace('YWJjZA', 'reply')}</div>
"""
REQUEST = AddDownloadRequest(
    magnet=result_for(ROW, from_collection=True).magnets[0].uri,
    auto_organize=False, magnet_info={"source_id": "98tang"},
)


@pytest.fixture(autouse=True)
def isolated_preparations(monkeypatch):
    monkeypatch.setattr(forum98, "_PREPARED", OrderedDict())
    monkeypatch.setattr(forum98, "_PREPARING", {})


def test_prepare_route_fetches_once_and_download_reuses_real_bytes():
    handler, client = Mock(), Mock()
    handler._read_json_body.return_value = {"magnet": REQUEST.magnet}
    client.add_torrent_file.return_value = {"ok": True}
    with patch("jav_pilot.indexers.forum98.ForumBrowser") as factory:
        with pytest.raises(Forum98PreparationRequired):
            submit_qb_download(REQUEST, client=client)
        factory.assert_not_called()
        browser = factory.return_value.__enter__.return_value
        browser.fetch.return_value = HTML
        browser.attachment.return_value = BODY
        DownloadRoutes._handle_prepare_forum98(handler)
        DownloadRoutes._handle_prepare_forum98(handler)
        for call in handler._send_json.call_args_list:
            assert call.args[0]["ok"] and call.args[0]["info_hash"] == HASH
        assert handler._send_json.call_count == 2
        client.add_torrent_file.assert_not_called()
        another_thread = replace(REQUEST, magnet=REQUEST.magnet.replace("=101", "=102"))
        with pytest.raises(Forum98PreparationRequired):
            submit_qb_download(another_thread, client=client)
        submit_qb_download(REQUEST, client=client)
        browser.attachment.assert_called_once()
        client.add_torrent_file.assert_called_once()
        client.add_magnet.assert_not_called()
        key = ("101", HASH)
        forum98._PREPARED[key] = (0.0, forum98._PREPARED[key][1])
        with pytest.raises(Forum98PreparationRequired):
            submit_qb_download(REQUEST, client=client)
        browser.attachment.assert_called_once()


def test_concurrent_prepares_of_same_thread_and_hash_share_pending_fetch(monkeypatch):
    entered, waiting, release = threading.Event(), threading.Event(), threading.Event()

    class WitnessFuture(Future):
        def result(self, timeout=None):
            waiting.set()
            return super().result(timeout)

    def attachment(*_args):
        entered.set()
        assert release.wait(3)
        return BODY

    monkeypatch.setattr(forum98, "Future", WitnessFuture)
    with patch("jav_pilot.indexers.forum98.ForumBrowser") as factory:
        browser = factory.return_value.__enter__.return_value
        browser.fetch.return_value = HTML
        browser.attachment.side_effect = attachment
        with ThreadPoolExecutor(max_workers=2) as executor:
            magnet = parse_magnet(REQUEST.magnet)
            first = executor.submit(prepare_torrent, magnet)
            try:
                assert entered.wait(3)
                second = executor.submit(prepare_torrent, magnet)
                assert waiting.wait(3)
            finally:
                release.set()
            assert first.result(timeout=3)["ok"]
            assert second.result(timeout=3)["ok"]
        browser.attachment.assert_called_once()


def test_reading_the_post_adds_display_metadata_but_keeps_download_identity():
    browser = Mock()
    browser.fetch.return_value = HTML.replace(
        f'{MAGNET}\n', f'<span>【影片容量】：</span><strong>2.75G</strong>\n{MAGNET}\n', 1
    )
    live = resolve(browser, result_for({**ROW, "magnets": []}))
    (magnet,) = live.magnets
    assert magnet.uri == REQUEST.magnet
    assert magnet.posted_magnet == MAGNET
    assert magnet.display_name is None and magnet.exact_length is None
    assert magnet.attachment_name == "example.TORRENT"
    assert magnet.post_size_bytes == int(2.75 * 1024**3)
    (work,) = aggregate_results((live,))
    assert work.magnets[0].size_bytes is None  # A post estimate is not exact metadata.
    ref = work.magnets[0].source_refs[0].to_dict()
    assert ref["attachment_name"] == "example.TORRENT"
    assert ref["post_size_bytes"] == magnet.post_size_bytes
    browser.attachment.assert_not_called()


def test_posted_copy_button_attribute_survives_same_thread_hash_merging_and_cache():
    posted = MAGNET + "&dn=Fixture&tr=udp%3A%2F%2Ftracker.example%3A1234"
    other = "magnet:?xt=urn:btih:" + "a" * 40
    markup = (
        '<button data-clipboard-text="' + html.escape(posted) + '">Copy</button>'
        '<div class="quote"><button data-clipboard-text="' + other + '">Copy quote</button></div>'
    )
    browser = Mock()
    browser.fetch.return_value = HTML.replace(MAGNET + "\n", markup, 1)
    recovered = resolve(browser, result_for({**ROW, "magnets": []}))
    (item,) = recovered.magnets
    assert item.posted_magnet == posted
    assert result_for({**ROW, "magnets": [item.uri]}).magnets[0].posted_magnet is None
    stale = replace(recovered, magnets=(replace(item, posted_magnet=None),))
    sibling = replace(recovered, magnets=(replace(item, uri=item.uri.replace("=101", "=102"), posted_magnet=None),))
    wrong = replace(recovered, magnets=(replace(item, posted_magnet=other),))
    assert aggregate_results((wrong,))[0].magnets[0].source_refs[0].posted_magnet is None
    (group,) = aggregate_results((stale, wrong, sibling, recovered))
    refs = {ref.uri: ref for magnet in group.magnets for ref in magnet.source_refs}
    assert refs[item.uri].posted_magnet == posted
    assert refs[sibling.magnets[0].uri].posted_magnet is None
    selected = next(magnet for magnet in group.magnets if magnet.source_refs[0].uri == item.uri)
    assert _magnet_group(selected.to_dict()).source_refs[0].posted_magnet == posted
    browser.attachment.assert_not_called()


def test_multiple_attachments_only_match_a_unique_declared_name_and_never_infer_size():
    other_hash = "f" * 40
    other_magnet = "magnet:?xt=urn:btih:" + other_hash
    target = MAGNET + "&dn=Verified%20Label"
    other_attachment = ANCHOR.replace("YWJjZA", "second").replace("example.TORRENT", "Verified Label.torrent")
    html = HTML.replace(MAGNET + "\n", "【影片容量】：1.50G\n" + other_magnet + "\n" + target + "\n", 1)
    html = html.replace(f'<div class="pattl">{ANCHOR}</div>', f'<div class="pattl">{ANCHOR}{other_attachment}</div>')
    assert parse_detail(html, "cn-original")["forum_torrent_meta"] == {
        HASH: {"attachment_name": "Verified Label.torrent"},
    }
    assert not parse_detail(html.replace("Verified%20Label", "Unmatched"), "cn-original")["forum_torrent_meta"]
    assert not parse_detail(html.replace("example.TORRENT", "Verified Label.torrent"), "cn-original")["forum_torrent_meta"]


@pytest.mark.parametrize("text", [
    "20.8 KB, downloaded 25 times",
    "【文件大小】：40 KB",
    "【影片容量】：2.75G + 1G",
    "【影片容量】：2.75G\n【文件大小】：1.25G",
])
def test_capacity_requires_a_single_clear_media_size(text):
    html = HTML.replace(MAGNET + "\n", text + "\n" + MAGNET + "\n", 1)
    assert "post_size_bytes" not in parse_detail(html, "cn-original")["forum_torrent_meta"][HASH]


def test_exact_size_precedes_post_size_and_unsafe_filename_is_not_a_label():
    html = HTML.replace(MAGNET + "\n", "【影片容量】：2.75G\n" + MAGNET + "&xl=999\n", 1)
    html = html.replace("example.TORRENT", "../unsafe.torrent")
    detail = parse_detail(html, "cn-original")
    assert detail["forum_torrent_meta"] == {}
    result = result_for({**ROW, "magnets": detail["magnets"], "forum_torrent_meta": detail["forum_torrent_meta"]})
    assert result.magnets[0].exact_length == 999


def test_collection_reads_old_body_and_new_attachment_names(tmp_path, monkeypatch):
    monkeypatch.setattr("jav_pilot.manju_collect.store.runtime_data_dir", lambda: tmp_path)
    store = ManjuCollectStore(tmp_path / "fixture.sqlite3")
    title = "Catalog fixture"
    detail = parse_detail(HTML.replace(MAGNET + "\n", "【影片容量】：1.25G\n" + MAGNET + "\n", 1), "cn-original")
    for tid, payload in [("101", {"magnets": [MAGNET]}), ("102", detail)]:
        store.upsert_title(
            site_id="98tang", content_type="domestic", content_kind="cn-original", external_id=tid, title=title,
            description=detail["description"], detail_payload=payload, mark_detail=True,
        )
    rows = store.forum98_matches("Catalog", limit=10, offset=0)
    data = {row["external_id"]: result_for(row, from_collection=True) for row in rows}
    assert data["101"].magnets[0].display_name is None and data["101"].magnets[0].attachment_name is None
    assert data["101"].magnets[0].post_size_bytes == data["102"].magnets[0].post_size_bytes == int(1.25 * 1024**3)
    assert data["102"].magnets[0].attachment_name == "example.TORRENT"
    assert "aid=" not in str(rows)


def _bencode(value):
    if isinstance(value, bytes):
        return str(len(value)).encode() + b":" + value
    if isinstance(value, int):
        return b"i" + str(value).encode() + b"e"
    if isinstance(value, list):
        return b"l" + b"".join(map(_bencode, value)) + b"e"
    return b"d" + b"".join(_bencode(k) + _bencode(value[k]) for k in sorted(value)) + b"e"


def _media_fixture(items, *, filename=b"Bundle"):
    piece_size = 1024
    info = {b"name": filename, b"piece length": piece_size}
    if isinstance(items, int):
        total = items
        info[b"length"] = total
    else:
        total = sum(item[b"length"] for item in items)
        info[b"files"] = items
    info[b"pieces"] = b"x" * (20 * ((total + piece_size - 1) // piece_size))
    return _bencode({b"info": info}), hashlib.sha1(_bencode(info), usedforsecurity=False).hexdigest()


def test_torrent_preview_uses_largest_video_basename_and_stable_first_tie():
    blob, expected_hash = _media_fixture([
        {b"length": 2400, b"path": [b"larger-not-video.zip"]},
        {b"length": 20, b"path": [b"sample.mp4"]},
        {b"length": 900, b"path": [b"C:\\private\\First.MKV"]},
        {b"length": 900, b"path": [b"subfolder", b"Later.mp4"]},
    ])
    info_hash, video = inspect_torrent_video(blob)
    assert info_hash == expected_hash
    assert video.to_dict() == {"name": "First.MKV", "size_bytes": 900}
    assert parse_torrent(blob).exact_length == 4220  # The full torrent size is unchanged.


@pytest.mark.parametrize("filename,expected", [
    (b"/private/movies/Only.m4v", {"name": "Only.m4v", "size_bytes": 12}),
    (b"Readme.txt", None),
    (b"fake.mp4.txt", None),
])
def test_preview_handles_single_file_and_non_video(filename, expected):
    body, expected_hash = _media_fixture(12, filename=filename)
    info_hash, video = inspect_torrent_video(body)
    assert info_hash == expected_hash
    assert (video.to_dict() if video else None) == expected


def test_qb_preserves_attachment_filename_and_verified_preview_is_cached_by_hash(monkeypatch):
    monkeypatch.setattr("jav_pilot.indexers.forum98._VIDEO_CACHE", OrderedDict())
    body, expected_hash = _media_fixture(123, filename=b"Verified movie.mp4")
    magnet = f"magnet:?xt=urn:btih:{expected_hash}&x.98tang=101"
    request = replace(REQUEST, magnet=magnet)
    client = Mock()
    client.add_torrent_file.return_value = {"ok": True, "info_hash": expected_hash}
    with patch("jav_pilot.indexers.forum98.ForumBrowser") as factory:
        browser = factory.return_value.__enter__.return_value
        browser.fetch.return_value = HTML
        browser.attachment.return_value = body
        (before,) = result_for({**ROW, "magnets": [magnet]}).magnets
        assert before.torrent_video is None
        assert prepare_torrent(parse_magnet(request.magnet))["ok"]
        result = submit_qb_download(request, client=client)
    assert result["torrent_video"] == {"name": "Verified movie.mp4", "size_bytes": 123}
    assert client.add_torrent_file.call_args.args[0] == body
    assert client.add_torrent_file.call_args.kwargs["filename"] == "example.TORRENT"
    client.add_magnet.assert_not_called()
    (after,) = result_for({**ROW, "magnets": [magnet]}, from_collection=True).magnets
    assert after.torrent_video.to_dict() == result["torrent_video"]
    assert result_for(ROW).magnets[0].torrent_video is None  # A different hash cannot borrow it.


@pytest.mark.parametrize("board,channel", [
    ("forum-36-4.html", "asia-uncensored"),
    ("/forum-2-19.html", "cn-original"),
    ("/forum.php?mod=forumdisplay&fid=36&page=8", "asia-uncensored"),
    (ORIGIN + ":443/forum.php?fid=2&mod=forumdisplay", "cn-original"),
])
def test_search_and_collection_choose_leaf_board_independent_of_page(board, channel):
    crumb = (
        '<div id="pt"><div class="z"><a href="/">Home</a><a href="/forum-19-1.html">Parent</a>'
        + '<a href="' + html.escape(board) + '">Board</a>'
        + '<a href="/forum.php?mod=viewthread&amp;tid=101">Thread</a></div>'
        + '<a href="/other">Not part of the trail</a></div>'
    )
    page = HTML.replace('<div id="pt"><a href="/forum-2-1.html">Board</a></div>', crumb)
    assert parse_detail(page, channel)["magnets"] == [MAGNET]
    assert torrent_attachments(page)
    browser = Mock()
    browser.fetch.return_value = page
    live = resolve(browser, result_for({**ROW, "magnets": []}))
    assert live.magnets[0].uri == REQUEST.magnet
    browser.fetch.assert_called_once_with(thread_url("101"))


@pytest.mark.parametrize("bad_leaf", [
    '/forum-91-3.html', '/unknown-section',
    'https://other.example/forum-36-4.html',
    ORIGIN.replace("https:", "http:") + '/forum-36-4.html',
    ORIGIN + ':9443/forum-36-4.html',
    '/forum.php?mod=forumdisplay&fid=36&fid=2',
])
def test_supported_parent_never_overrides_a_bad_leaf(bad_leaf):
    page = HTML.replace(
        '<a href="/forum-2-1.html">Board</a>',
        '<a href="/forum-2-1.html">Parent</a><a href="' + html.escape(bad_leaf) + '">Leaf</a>',
    )
    with pytest.raises(ValueError, match="已支持的版块"):
        parse_detail(page, "cn-original")
    with pytest.raises(ValueError, match="已支持的版块"):
        torrent_attachments(page)


def test_missing_breadcrumb_login_page_and_wrong_expected_collection_board():
    without_nav = HTML.replace('<div id="pt"><a href="/forum-2-1.html">Board</a></div>', "")
    with pytest.raises(ValueError, match="已支持的版块"):
        parse_detail(without_nav)
    with pytest.raises(ValueError, match="已支持的版块"):
        torrent_attachments(without_nav)
    with pytest.raises(ValueError, match="无法读取"):
        parse_detail('<div id="pt"><a href="/forum-36-4.html">Board</a></div><h1>Log in</h1>')
    with pytest.raises(ValueError, match="其他版块"):
        parse_detail(HTML.replace("/forum-2-1.html", "/forum-36-4.html"), "cn-original")


def test_search_hit_links_need_matching_same_origin_thread_and_leaf_board():
    def hit(board, thread="/forum.php?mod=viewthread&tid=101"):
        return '<li class="pbw" id="101"><h3><a href="' + html.escape(thread) + '">Fixture</a></h3>' + (
            '<a href="/forum-2-9.html">Parent</a><a href="' + html.escape(board) + '">Board</a></li>'
        )
    data = parse_hits('<ul class="slst">' + hit("/forum-36-4.html") + "</ul>")
    assert data[0]["external_id"] == "101" and data[0]["content_kind"] == "asia-uncensored"
    dynamic = '/forum.php?mod=forumdisplay&fid=36&page=5'
    assert parse_hits('<div class="slst">' + hit(dynamic, ORIGIN + "/thread-101-9-1.html") + '</div>')
    assert not parse_hits('<div class="slst">' + hit("https://other.example/forum-36-4.html") + '</div>')
    assert not parse_hits('<div class="slst">' + hit("/forum-9-4.html") + '</div>')
    assert not parse_hits('<div class="slst">' + hit("/forum-2-4.html", 'https://other.example/thread-101-1-1.html') + '</div>')
    assert not parse_hits('<div class="slst">' + hit("/forum-2-4.html", '/thread-103-1-1.html') + '</div>')
    assert Forum98Indexer().detail_url_allowed(ORIGIN + "/forum.php?mod=viewthread&tid=101")
    assert not Forum98Indexer().detail_url_allowed("https://other.example/thread-101-1-1.html")
    page = '<div id="threadlist"></div><div class="pg"><a class="nxt" href="' + html.escape(dynamic) + '">Next</a></div>'
    assert parse_list(page, "asia-uncensored")["next_page"] == 5
    assert parse_list(page, "cn-original")["next_page"] is None


def test_first_post_attachment_only():
    expected = ORIGIN + "/forum.php?mod=attachment&aid=YWJjZA%3D%3D"
    (attachment,) = torrent_attachments(HTML)
    assert attachment.url == expected
    assert attachment.filename == "example.TORRENT"
    for url in ["https://other.example/forum.php", "//other.example/forum.php",
                "/not-forum.php", "http://ianx.t5zcq.com/forum.php"]:
        assert not torrent_attachments(HTML.replace("forum.php", url))
    assert not torrent_attachments(HTML.replace("mod=attachment", "mod=redirect"))
    assert not torrent_attachments(HTML.replace("example.TORRENT", "example.zip"))


def test_local_and_live_handles_are_identical_and_isolated_from_other_sources():
    browser = Mock()
    browser.fetch.return_value = HTML
    live = resolve(browser, result_for({**ROW, "magnets": []}))
    assert live.magnets[0].uri == REQUEST.magnet == MAGNET + "&x.98tang=101"
    assert "aid=" not in str(live)
    other = replace(live, source="other", magnets=(parse_magnet(MAGNET),))
    (work,) = aggregate_results((other, live))
    assert len(work.magnets) == 2
    assert work.magnets[1].source_refs[0].uri == REQUEST.magnet
    assert work.magnets[1].source_refs[0].to_dict()["posted_magnet"] == MAGNET
    assert "posted_magnet" not in work.magnets[0].source_refs[0].to_dict()


def test_posted_magnet_keeps_trackers_but_not_internal_fields():
    posted = MAGNET + "&dn=Normal%20name&tr=udp%3A%2F%2Ftracker.example%3A1234"
    (item,) = result_for({**ROW, "magnets": [posted + "&x%2E98tang=22&x.ptlisting=test"]}).magnets
    assert item.uri == REQUEST.magnet
    assert item.posted_magnet == posted
    assert not result_for({**ROW, "magnets": []}).magnets


def test_qb_receives_exact_torrent_bytes_and_no_magnet():
    client = QbittorrentClient(QbittorrentConfig(url="http://localhost:8080"))
    client._opener = MagicMock()
    client._opener.open.return_value.__enter__.return_value.read.return_value = b"Ok."
    with patch("jav_pilot.indexers.forum98.ForumBrowser") as factory:
        browser = factory.return_value.__enter__.return_value
        browser.fetch.return_value = HTML
        browser.attachment.return_value = BODY
        assert prepare_torrent(parse_magnet(REQUEST.magnet))["ok"]
        result = submit_qb_download(replace(REQUEST, name="Explicit task name"), client=client)
    assert result["mode"] == "torrent_file" and result["info_hash"] == HASH
    assert client._opener.open.call_count == 1
    upload = client._opener.open.call_args.args[0]
    assert b'name="torrents"; filename="example.TORRENT"' in upload.data and BODY in upload.data
    assert b'name="rename"\r\n\r\nExplicit task name\r\n' in upload.data
    assert result["display_name"] == "Explicit task name"
    assert b'magnet:?' not in upload.data and b'name="urls"' not in upload.data
    assert b"x.98tang" not in upload.data and b"aid=" not in upload.data
    browser.fetch.assert_called_once_with(thread_url("101"), allow_interstitial_clicks=False)


@pytest.mark.parametrize("page,body", [
    (HTML.replace(ANCHOR, ""), BODY),
    ("<html>login</html>", BODY),
    (HTML, b"<html>not logged in</html>"),
    (HTML, BODY.replace(b"a.bin", b"b.bin")),
    (HTML, BODY + b"extra"),
    (HTML, b"x" * (4 * 1024 * 1024 + 1)),
], ids=["missing", "login", "html", "bad-hash", "invalid", "oversize"])
def test_missing_or_invalid_attachments_never_fall_back(page, body):
    client = Mock()
    with patch("jav_pilot.indexers.forum98.ForumBrowser") as factory:
        browser = factory.return_value.__enter__.return_value
        browser.fetch.return_value = page
        browser._page.url = thread_url("101")
        browser.attachment.return_value = body
        with pytest.raises(ValueError):
            prepare_torrent(parse_magnet(REQUEST.magnet))
        with pytest.raises(Forum98PreparationRequired):
            submit_qb_download(REQUEST, client=client)
    client.add_magnet.assert_not_called()
    client.add_torrent_file.assert_not_called()


@pytest.mark.parametrize("filename", [
    "../bad.torrent", 'quote".torrent', "bad\r\nheader.torrent",
    "NUL.torrent", "bad\u202ertorrent.torrent", "bad%22.torrent",
    "a" * 255 + ".torrent", "bad.zip", "", ".torrent",
], ids=["path", "quote", "linebreak", "reserved", "bidi", "escape", "length", "extension", "default", "empty"])
def test_unsafe_multipart_names_keep_hash_fallback(filename):
    client = QbittorrentClient(QbittorrentConfig(url="http://localhost:8080"))
    client._opener = MagicMock()
    client._opener.open.return_value.__enter__.return_value.read.return_value = b"Ok."
    client.add_torrent_file(BODY, REQUEST, filename=filename)
    sent = client._opener.open.call_args.args[0].data
    assert f'name="torrents"; filename="{HASH}.torrent"'.encode() in sent
    assert b'name="rename"' not in sent


def test_unicode_safe_multipart_name_is_preserved():
    client = QbittorrentClient(QbittorrentConfig(url="http://localhost:8080"))
    client._opener = MagicMock()
    client._opener.open.return_value.__enter__.return_value.read.return_value = b"Ok."
    client.add_torrent_file(BODY, REQUEST, filename="测试 附件.torrent")
    sent = client._opener.open.call_args.args[0].data
    assert 'filename="测试 附件.torrent"'.encode() in sent


def test_multiple_files_fetch_only_the_identified_attachment_even_if_qb_fails():
    client = Mock()
    client.add_torrent_file.side_effect = DownloaderError("rejected")
    with patch("jav_pilot.indexers.forum98.ForumBrowser") as factory:
        browser = factory.return_value.__enter__.return_value
        other = ANCHOR.replace("YWJjZA", "other").replace("example.TORRENT", "wrong.torrent")
        browser.fetch.return_value = HTML.replace(ANCHOR, other + ANCHOR).replace(
            MAGNET + "\n", MAGNET + "&dn=example\n", 1
        )
        browser.attachment.return_value = BODY
        assert prepare_torrent(parse_magnet(REQUEST.magnet))["ok"]
        with pytest.raises(DownloaderError, match="rejected"):
            submit_qb_download(REQUEST, client=client)
    browser.attachment.assert_called_once_with(torrent_attachments(HTML)[0].url, thread_url("101"))
    assert client.add_torrent_file.call_args.args[0] == BODY
    assert client.add_torrent_file.call_args.kwargs["filename"] == "example.TORRENT"
    client.add_magnet.assert_not_called()


@pytest.mark.parametrize("status,location,data,message", [
    (401, "forum.php", b"<html/>", "要求"),
    (403, "forum.php", b"<html/>", "HTTP 403"),
    (404, "forum.php", b"<html/>", "HTTP 404"),
    (200, "member.php?mod=logging&action=login", b"<html/>", "登录"),
    (200, "forum.php?mod=misc&action=attachcredit", b"<html/>", "积分"),
    (200, "forum.php", b"<title>Just a moment</title>", "不是 .torrent"),
    (200, "forum.php", b"<html>other</html>", "网页"),
    (200, "forum.php", "<div id='messagetext'>请先登录后下载附件</div>".encode(), "登录"),
])
def test_attachment_response_reports_distinct_failure(status, location, data, message):
    browser = ForumBrowser(SearchBounds(), session_origin=ORIGIN, allowed_origins=(ORIGIN,))
    browser._page = Mock()
    browser._page.evaluate.return_value = "Fixture Browser"
    browser._context = Mock()
    browser._context.cookies.return_value = []
    with patch("jav_pilot.indexers.forum98.fetch_attachment",
               return_value=AttachmentResponse(data, status, f"{ORIGIN}/{location}")) as transport:
        with pytest.raises(Forum98AttachmentError, match=message):
            browser.attachment(torrent_attachments(HTML)[0].url, thread_url("101"))
    assert browser._page.evaluate.call_args.args[0] == "navigator.userAgent"
    assert transport.call_args.kwargs["origin"] == ORIGIN


def test_ambiguous_attachments_do_not_make_a_download_request():
    client = Mock()
    other = ANCHOR.replace("YWJjZA", "other")
    with patch("jav_pilot.indexers.forum98.ForumBrowser") as factory:
        browser = factory.return_value.__enter__.return_value
        browser.fetch.return_value = HTML.replace(ANCHOR, other + ANCHOR)
        with pytest.raises(Forum98AttachmentError, match="多个附件"):
            prepare_torrent(parse_magnet(REQUEST.magnet))
    browser.attachment.assert_not_called()
    client.add_torrent_file.assert_not_called()
    client.add_magnet.assert_not_called()


@pytest.mark.parametrize("kind,message", [
    ("cross_origin", "非本站"),
    ("tls", "HTTPS"),
    ("timeout", "超时"),
    ("network", "连接失败"),
])
def test_transport_failure_is_specific_and_no_second_fetch_or_qb_job(kind, message):
    client = Mock()
    with patch("jav_pilot.indexers.forum98.ForumBrowser") as factory:
        browser = factory.return_value.__enter__.return_value
        browser.fetch.return_value = HTML
        real = ForumBrowser(SearchBounds(), session_origin=ORIGIN, allowed_origins=(ORIGIN,))
        real._page = Mock()
        real._page.evaluate.return_value = "Fixture Browser"
        real._context = Mock()
        real._context.cookies.return_value = []
        browser.attachment.side_effect = real.attachment
        with patch("jav_pilot.indexers.forum98.fetch_attachment", side_effect=AttachmentTransportError(kind)) as fetch:
            with pytest.raises(Forum98AttachmentError, match=message):
                prepare_torrent(parse_magnet(REQUEST.magnet))
    fetch.assert_called_once()
    client.add_torrent_file.assert_not_called()
    client.add_magnet.assert_not_called()


def test_rejected_redirect_diagnostics_disclose_only_normalized_origin():
    expected = _attachment_origin(ORIGIN)
    assert _attachment_origin(ORIGIN + ":443/example") == expected
    assert _attachment_origin(ORIGIN.upper() + ":443/example") == expected
    targets = [
        ("https://Static.Example:9443/private?token=fixture-secret", "hostname", "static.example", "域名变成了"),
        (ORIGIN.replace("https:", "http:") + "/private?token=fixture-secret", "scheme", "ianx.t5zcq.com", "协议变成了 HTTP"),
        (ORIGIN + ":9443/private?token=fixture-secret", "port", "ianx.t5zcq.com", "端口不同"),
    ]
    browser = ForumBrowser(SearchBounds(), session_origin=ORIGIN, allowed_origins=(ORIGIN,))
    browser._page = Mock()
    browser._page.evaluate.return_value = "Fixture Browser"
    browser._context = Mock()
    browser._context.cookies.return_value = []
    for target, changed, hostname, message in targets:
        error = _redirect_origin_error(target, _attachment_origin(target), expected)
        assert error.changed == changed and error.hostname == hostname
        with patch("jav_pilot.indexers.forum98.fetch_attachment", side_effect=error):
            with pytest.raises(Forum98AttachmentError, match=message) as exc:
                browser.attachment(torrent_attachments(HTML)[0].url, thread_url("101"))
        text = str(exc.value)
        assert hostname in text
        assert all(secret not in text for secret in ("/private", "fixture-secret", "9443", "token="))
    with patch("jav_pilot.indexers.forum98.fetch_attachment", side_effect=AttachmentTransportError("malformed_redirect")):
        with pytest.raises(Forum98AttachmentError, match="格式异常"):
            browser.attachment(torrent_attachments(HTML)[0].url, thread_url("101"))


def test_scoped_http_transport_follows_only_normal_same_origin_redirects(monkeypatch):
    import time

    hits = []
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            hits.append((self.path, self.headers.get("Cookie"), self.headers.get("Referer")))
            if self.path == "/file":
                status, location, data = 302, "/storage/fixture.torrent", b""
            elif self.path == "/scheme":
                status, location, data = 302, f"//127.0.0.1:{server.server_port}/storage/fixture.torrent", b""
            elif self.path == "/cross":
                status, location, data = 302, f"http://127.0.0.1:{sink.server_port}/no", b""
            elif self.path == "/self":
                status, location, data = 302, "/self", b""
            elif self.path == "/bad":
                status, location, data = 302, "https://[broken/private?token=fixture-secret", b""
            elif self.path == "/login":
                status, location, data = 302, "/member.php?mod=logging&action=login", b""
            elif self.path == "/large":
                status, location, data = 200, "", b"d" * (4 * 1024 * 1024 + 1)
            else:
                status, location, data = 200, "", BODY
            self.send_response(status)
            if location:
                self.send_header("Location", location)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
            except OSError:
                pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    sink = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    for process in (server, sink):
        threading.Thread(target=process.serve_forever, daemon=True).start()
    try:
        origin = f"http://127.0.0.1:{server.server_port}"
        monkeypatch.setattr("jav_pilot.net.attachment_http.resolve_public_addresses", lambda *_: ("127.0.0.1",))
        options = dict(
            origin=origin, referer=origin + "/thread", max_bytes=4 * 1024 * 1024,
            browser_cookies=[
                {"name": "fixture", "value": "allowed", "path": "/"},
                {"name": "do_not_send", "value": "no", "path": "/unrelated"},
                {"name": "partitioned", "value": "no", "path": "/", "partitionKey": "https://elsewhere.example"},
            ],
            user_agent="Fixture Browser", proxy=None, check_gate=lambda _url: None,
        )
        result = fetch_attachment(origin + "/file", deadline=time.monotonic()+5, **options)
        assert result.body == BODY and result.url.endswith("fixture.torrent")
        assert hits[:2] == [
            ("/file", "fixture=allowed", origin + "/thread"),
            ("/storage/fixture.torrent", "fixture=allowed", origin + "/thread"),
        ]
        scheme_relative = fetch_attachment(origin + "/scheme", deadline=time.monotonic()+5, **options)
        assert scheme_relative.body == BODY and scheme_relative.url == result.url
        for path, kind in [("/cross", "cross_origin"), ("/self", "redirect"), ("/bad", "malformed_redirect"), ("/large", "size")]:
            with pytest.raises(AttachmentTransportError, match=kind):
                fetch_attachment(origin + path, deadline=time.monotonic()+5, **options)
        browser = ForumBrowser(SearchBounds(), session_origin=origin, allowed_origins=(origin,))
        browser._page = Mock()
        browser._page.evaluate.return_value = "Fixture Browser"
        browser._context = Mock()
        browser._context.cookies.return_value = options["browser_cookies"]
        for key in ("JAV_PILOT_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
            monkeypatch.delenv(key, raising=False)
        with pytest.raises(Forum98AttachmentError, match="登录"):
            browser.attachment(origin + "/login", origin + "/thread")
        assert not any(path.startswith(("/no", "/member.php")) for path, *_ in hits)
        assert sum(path == "/self" for path, *_ in hits) == 1
    finally:
        for process in (server, sink):
            process.shutdown()
            process.server_close()


def _fake_http_response(status=200, *, location="", body=BODY):
    response = Mock(status_code=status)
    response.headers = {"location": location}
    response.iter_content.return_value = iter((body,))
    return response


CDN = "https://xia.jhdnsd1.courses"


def test_verified_forum_cdn_uses_clean_pinned_connection_and_uploads_original_bytes():
    from curl_cffi import CurlOpt

    real = ForumBrowser(SearchBounds(), session_origin=ORIGIN, allowed_origins=(ORIGIN,))
    real._page = Mock()
    real._page.evaluate.return_value = "Fixture Browser"
    real._context = Mock()
    real._context.cookies.return_value = [{"name": "fixture_session", "value": "first-origin-only", "path": "/"}]
    site, cdn = MagicMock(), MagicMock()
    site.__enter__.return_value = site
    cdn.__enter__.return_value = cdn
    url = CDN + "/fixture.torrent?token=synthetic"
    site.request.return_value = _fake_http_response(302, location=url)
    cdn.request.return_value = _fake_http_response()
    client = QbittorrentClient(QbittorrentConfig(url="http://localhost:8080"))
    client._opener = MagicMock()
    client._opener.open.return_value.__enter__.return_value.read.return_value = b"Ok."
    with (
        patch("jav_pilot.indexers.forum98.ForumBrowser") as browser_factory,
        patch("curl_cffi.requests.Session", side_effect=[site, cdn]) as transport,
        patch("jav_pilot.net.attachment_http.resolve_public_addresses", return_value=("93.184.216.34",)) as dns,
    ):
        browser = browser_factory.return_value.__enter__.return_value
        browser.fetch.return_value = HTML
        browser.attachment.side_effect = real.attachment
        assert prepare_torrent(parse_magnet(REQUEST.magnet))["ok"]
        result = submit_qb_download(REQUEST, client=client)

    assert result["mode"] == "torrent_file" and result["info_hash"] == HASH
    assert site.request.call_count == cdn.request.call_count == 1
    assert site.request.call_args.kwargs["headers"]["Referer"] == thread_url("101")
    assert "cookies" not in transport.call_args_list[1].kwargs
    assert transport.call_args_list[1].kwargs["trust_env"] is False
    assert transport.call_args_list[1].kwargs["curl_options"][CurlOpt.RESOLVE] == [
        "xia.jhdnsd1.courses:443:93.184.216.34"
    ]
    assert dns.call_args.kwargs == {"allow_fake_ip": False}
    assert cdn.request.call_args.args == ("GET", url)
    cdn_headers = cdn.request.call_args.kwargs["headers"]
    assert {"cookie", "authorization", "referer"}.isdisjoint(key.lower() for key in cdn_headers)
    upload = client._opener.open.call_args.args[0].data
    assert BODY in upload and b'name="torrents"; filename="example.TORRENT"' in upload
    assert b'name="urls"' not in upload


def test_real_curl_uses_verified_ip_in_proxy_connect_without_site_credentials(monkeypatch):
    import time

    # Keep both network hops on the synthetic loopback proxy. It deliberately
    # terminates the tunnel: the actual CONNECT request is the behavior under test.
    proxy_gets = []
    proxy_connects = []
    cdn_url = "https://cdn.example.test"
    pinned_address = "127.0.0.2"  # DNS-policy stub only; real private targets are rejected.

    class Proxy(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            proxy_gets.append((self.path, self.headers.get("Cookie"), self.headers.get("Referer")))
            self.send_response(302)
            self.send_header("Location", cdn_url + "/test.torrent")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_CONNECT(self):
            proxy_connects.append((
                self.path, self.headers.get("Cookie"),
                self.headers.get("Authorization"), self.headers.get("Referer"),
            ))
            self.send_response(502)
            self.send_header("Content-Length", "0")
            self.end_headers()

    proxy = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
    thread = threading.Thread(target=proxy.serve_forever, daemon=True)
    thread.start()
    try:
        for name in ("no_proxy", "NO_PROXY"):
            monkeypatch.delenv(name, raising=False)
        origin = "http://forum.example.test"
        monkeypatch.setattr("jav_pilot.net.attachment_http.resolve_public_addresses",
                            lambda *_args, **_kwargs: (pinned_address,))
        with pytest.raises(AttachmentTransportError):
            fetch_attachment(
                origin + "/file", origin=origin, referer=origin + "/thread",
                deadline=time.monotonic() + 5, max_bytes=1024,
                browser_cookies=[{"name": "fixture_session", "value": "site-only", "path": "/"}],
                user_agent="Fixture Browser", proxy=f"http://127.0.0.1:{proxy.server_port}",
                check_gate=lambda _: None, public_download_origin=cdn_url,
            )
        assert proxy_gets == [(origin + "/file", "fixture_session=site-only", origin + "/thread")]
        assert proxy_connects == [(pinned_address + ":443", None, None, None)]
    finally:
        proxy.shutdown()
        proxy.server_close()
        thread.join(timeout=2)


@pytest.mark.parametrize("destination", [
    "https://unknown.example/file", "https://xia.jhdnsd1.courses.evil.example/file",
    "http://xia.jhdnsd1.courses/file", "https://xia.jhdnsd1.courses:9443/file",
    "https://localhost/file", "https://127.0.0.1/file",
    "https://fake-user:fake-password@xia.jhdnsd1.courses/file",
])
def test_only_the_confirmed_https_attachment_host_can_receive_the_redirect(destination):
    import time

    site = MagicMock()
    site.__enter__.return_value = site
    site.request.return_value = _fake_http_response(302, location=destination)
    with (
        patch("curl_cffi.requests.Session", return_value=site) as transport,
        patch("jav_pilot.net.attachment_http.resolve_public_addresses", return_value=("93.184.216.34",)) as dns,
    ):
        with pytest.raises(AttachmentTransportError) as error:
            fetch_attachment(
                ORIGIN + "/attachment", origin=ORIGIN, referer=thread_url("101"), deadline=time.monotonic()+5,
                max_bytes=1234, browser_cookies=[], user_agent="Fixture", proxy=None,
                check_gate=lambda _: None, public_download_origin=CDN,
            )
        assert error.value.kind in {"malformed_redirect", "cross_origin"}
        assert "fake-password" not in str(error.value)
        with pytest.raises(AttachmentTransportError, match="cross_origin"):
            fetch_attachment(
                CDN + "/direct", origin=ORIGIN, referer=thread_url("101"), deadline=time.monotonic()+5,
                max_bytes=1234, browser_cookies=[], user_agent="Fixture", proxy=None,
                check_gate=lambda _: None, public_download_origin=CDN,
            )
    assert site.request.call_count == dns.call_count == transport.call_count == 1


def test_cdn_private_dns_and_cdn_bounce_cannot_reach_a_third_request():
    import time

    options = dict(origin=ORIGIN, referer=thread_url("101"), max_bytes=1024,
                   browser_cookies=[], user_agent="Fixture", proxy=None,
                   check_gate=lambda _: None, public_download_origin=CDN)
    site, cdn = MagicMock(), MagicMock()
    site.__enter__.return_value = site
    cdn.__enter__.return_value = cdn
    site.request.return_value = _fake_http_response(302, location=CDN + "/file")
    cdn.request.return_value = _fake_http_response(302, location=ORIGIN + "/sensitive")
    with (
        patch("curl_cffi.requests.Session", side_effect=[site, cdn]) as transport,
        patch("jav_pilot.net.attachment_http.resolve_public_addresses", side_effect=[("93.184.216.34",), ()]),
    ):
        with pytest.raises(AttachmentTransportError, match="dns"):
            fetch_attachment(ORIGIN + "/attachment", deadline=time.monotonic()+5, **options)
        assert transport.call_count == 1
    with (
        patch("curl_cffi.requests.Session", side_effect=[site, cdn]) as transport,
        patch("jav_pilot.net.attachment_http.resolve_public_addresses", return_value=("93.184.216.34",)),
    ):
        with pytest.raises(AttachmentTransportError, match="cross_origin"):
            fetch_attachment(ORIGIN + "/attachment", deadline=time.monotonic()+5, **options)
        assert transport.call_count == 2 and cdn.request.call_count == 1


def test_private_file_can_be_uploaded_without_exporting_its_magnet():
    info = INFO[:-1] + b"7:privatei1ee"
    torrent = b"d4:info" + info + b"e"
    private_hash = hashlib.sha1(info, usedforsecurity=False).hexdigest()
    assert torrent_v1_infohash(torrent) == private_hash
    with pytest.raises(TorznabError, match="Private"):
        parse_torrent(torrent)
    client = MagicMock()
    client.add_torrent_file.return_value = {"ok": True}
    request = replace(REQUEST, magnet=f"magnet:?xt=urn:btih:{private_hash}&x.98tang=101")
    with patch("jav_pilot.indexers.forum98.ForumBrowser") as factory:
        browser = factory.return_value.__enter__.return_value
        browser.fetch.return_value = HTML
        browser.attachment.return_value = torrent
        assert prepare_torrent(parse_magnet(request.magnet))["ok"]
        submit_qb_download(request, client=client)
    assert client.add_torrent_file.call_args.args[0] == torrent
    client.add_magnet.assert_not_called()


def test_regular_thread_title_is_not_an_interstitial_and_can_prepare_then_submit(monkeypatch):
    html = "<html><title>Fixture - 请稍候</title>" + HTML + "</html>"
    assert is_challenge(html)  # The old rule stopped here even with a valid forum post.
    browser = ForumBrowser(SearchBounds(), session_origin=ORIGIN, allowed_origins=(ORIGIN,))
    browser._page = Mock()
    browser._page.url = thread_url("101")
    browser._page.goto.return_value.status = 200
    browser._read_html = Mock(return_value=html)
    browser.attachment = Mock(return_value=BODY)
    monkeypatch.setattr("jav_pilot.net.browser_fetcher.PublicHostResolver", lambda **_: Mock(is_public=lambda _: True))
    client = Mock()
    client.add_torrent_file.return_value = {"ok": True}
    with patch("jav_pilot.indexers.forum98.ForumBrowser") as factory:
        factory.return_value.__enter__.return_value = browser
        assert prepare_torrent(parse_magnet(REQUEST.magnet))["ok"]
        client.add_torrent_file.assert_not_called()
        assert submit_qb_download(REQUEST, client=client)["mode"] == "torrent_file"
    browser._page.get_by_text.assert_not_called()
    browser.attachment.assert_called_once()
    assert client.add_torrent_file.call_args.args[0] == BODY
    client.add_magnet.assert_not_called()


@pytest.mark.parametrize(("body", "status", "header", "destination", "stage", "marker"), [
    ("<title>请稍候</title><p>Ordinary error page</p>", 200, False, ORIGIN,
     "forum_attachment", "unexpected_html"),
    ("<title>请稍候</title><p>您即将访问 / You are about to visit</p><a>确认访问 / Continue</a>",
     200, False, ORIGIN, "forum_attachment", "browser_confirmation"),
    ('<title>Hold</title><form id="challenge-form"></form>', 200, False, ORIGIN,
     "forum_attachment", "challenge_form"),
    ('<html>Temporary gate</html>', 403, True, CDN, "cdn_attachment", "challenge_header"),
    ('<div id="cf-challenge-running"></div>', 403, False, CDN, "cdn_attachment", "challenge_form"),
])
def test_preparation_diagnostics_classify_the_page_without_secrets(body, status, header, destination, stage, marker):
    from urllib.parse import urlsplit

    real = ForumBrowser(SearchBounds(), session_origin=ORIGIN, allowed_origins=(ORIGIN,))
    real._page = Mock()
    real._page.evaluate.return_value = "Fixture Browser"
    real._context = Mock()
    real._context.cookies.return_value = []
    handler = Mock()
    handler._read_json_body.return_value = {"magnet": REQUEST.magnet}
    response = AttachmentResponse(body.encode(), status, destination + "/private?aid=fixture-secret", header)
    client = Mock()
    with (
        patch("jav_pilot.indexers.forum98.ForumBrowser") as factory,
        patch("jav_pilot.indexers.forum98.fetch_attachment", return_value=response),
        patch("jav_pilot.api.routes.downloads.emit_json_log", wraps=emit_json_log) as log,
    ):
        browser = factory.return_value.__enter__.return_value
        browser.fetch.return_value = HTML
        browser.attachment.side_effect = real.attachment
        DownloadRoutes._handle_prepare_forum98(handler)
        with pytest.raises(Forum98PreparationRequired):
            submit_qb_download(REQUEST, client=client)
        diagnostic = {
            "stage": stage, "hostname": urlsplit(destination).hostname,
            "upstream_status": status, "reason": marker,
        }
        assert handler._send_json.call_args.args[0]["diagnostic"] == diagnostic
        assert log.call_args.args == ("forum98", f"torrent_preparation_failed_{stage}")
        assert log.call_args.kwargs["error_code"] == marker
        assert log.call_args.kwargs["status"] == status
        serialized = repr(handler._send_json.call_args) + repr(log.call_args)
        assert "fixture-secret" not in serialized and "/private" not in serialized
        assert "Temporary gate" not in serialized
    client.add_torrent_file.assert_not_called()
    client.add_magnet.assert_not_called()


def test_site_verification_is_not_clicked_and_no_qb_submission():
    client = Mock()
    with patch("jav_pilot.indexers.forum98.ForumBrowser") as factory:
        browser = factory.return_value.__enter__.return_value
        browser.fetch.side_effect = BrowserInteractionRequired("manual")
        with pytest.raises(Forum98AttachmentError, match="手动验证"):
            prepare_torrent(parse_magnet(REQUEST.magnet))
        with pytest.raises(Forum98PreparationRequired):
            submit_qb_download(REQUEST, client=client)
    browser.fetch.assert_called_once_with(thread_url("101"), allow_interstitial_clicks=False)
    browser.attachment.assert_not_called()
    client.add_magnet.assert_not_called()
    client.add_torrent_file.assert_not_called()


def test_detail_prefetch_roundtrip_keeps_only_original_matching_98_link():
    posted = MAGNET + "&dn=Fixture%20Name&tr=udp%3A%2F%2Ftracker.example%3A1234"
    (work,) = aggregate_results((result_for({**ROW, "magnets": [posted]}),))
    saved = work.to_dict()["magnets"][0]
    original = saved["source_refs"][0]
    kept = _magnet_group(saved).to_dict()["source_refs"][0]
    assert kept["posted_magnet"] == posted
    assert kept["uri"] == REQUEST.magnet
    for value in (None, REQUEST.magnet, posted + "&x%2Eptlisting=forged",
                  "magnet:?xt=urn:btih:" + "f" * 40):
        snapshot = {**saved, "source_refs": [{**original, "posted_magnet": value}]}
        assert "posted_magnet" not in _magnet_group(snapshot).to_dict()["source_refs"][0]


def test_old_98_results_blocked_non_98_magnets_unchanged():
    client = Mock()
    with pytest.raises(DownloaderError):
        submit_qb_download(replace(REQUEST, magnet=MAGNET), client=client)
    with pytest.raises(DownloaderError):
        _normalize_probe_magnets([REQUEST.magnet])
    with patch.object(cloud_download, "_call") as cloud:
        with pytest.raises(ValueError):
            cloud_download.submit(REQUEST.magnet)
        cloud.assert_not_called()
    client.add_magnet.assert_not_called()
    with patch("jav_pilot.torrent.private_cache.load_torrent", return_value=None):
        submit_qb_download(replace(REQUEST, magnet=MAGNET, magnet_info={}), client=client)
    client.add_magnet.assert_called_once()
