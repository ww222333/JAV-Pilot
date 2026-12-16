"""Offline Discuz -> search -> real multipart encoder; no real HTTP or torrent jobs."""

import base64
import hashlib
from dataclasses import replace
from unittest.mock import Mock, MagicMock, patch

import pytest

from jav_pilot.api.services.torrents import submit_qb_download
from jav_pilot.config.app_config import QbittorrentConfig
from jav_pilot.core.models import SearchBounds
from jav_pilot.indexers.forum98 import Forum98AttachmentError, ForumBrowser, resolve, result_for
from jav_pilot.indexers.torznab import TorznabError, parse_torrent, torrent_v1_infohash
from jav_pilot.library import cloud_download
from jav_pilot.manju_collect.forum98 import ORIGIN, thread_url, torrent_attachments
from jav_pilot.net.browser_fetcher import BrowserInteractionRequired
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


def test_multiple_files_and_qb_failure_do_not_fall_back():
    client = Mock()
    client.add_torrent_file.side_effect = DownloaderError("rejected")
    with patch("jav_pilot.indexers.forum98.ForumBrowser") as factory:
        browser = factory.return_value.__enter__.return_value
        other = ANCHOR.replace("YWJjZA", "other").replace("example.TORRENT", "wrong.torrent")
        browser.fetch.return_value = HTML.replace(ANCHOR, other + ANCHOR)
        browser.attachment.side_effect = [BODY.replace(b"a.bin", b"b.bin"), BODY]
        with pytest.raises(DownloaderError, match="rejected"):
            submit_qb_download(REQUEST, client=client)
    assert browser.attachment.call_count == 2
    assert client.add_torrent_file.call_args.args[0] == BODY
    assert client.add_torrent_file.call_args.kwargs["filename"] == "example.TORRENT"
    client.add_magnet.assert_not_called()


@pytest.mark.parametrize("status,location,data,message", [
    (401, "forum.php", b"<html/>", "要求"),
    (403, "forum.php", b"<html/>", "HTTP 403"),
    (404, "forum.php", b"<html/>", "HTTP 404"),
    (200, "member.php?mod=logging&action=login", b"<html/>", "登录"),
    (200, "forum.php?mod=misc&action=attachcredit", b"<html/>", "积分"),
    (200, "forum.php", b"<title>Just a moment</title>", "人工验证"),
    (200, "forum.php", b"<html>other</html>", "网页"),
    (200, "forum.php", "<div id='messagetext'>请先登录后下载附件</div>".encode(), "登录"),
])
def test_attachment_response_reports_distinct_failure(status, location, data, message):
    browser = ForumBrowser(SearchBounds(), session_origin=ORIGIN, allowed_origins=(ORIGIN,))
    browser._page = Mock()
    browser._page.evaluate.return_value = {
        "status": status, "finalUrl": f"{ORIGIN}/{location}", "body": base64.b64encode(data)
    }
    with pytest.raises(Forum98AttachmentError, match=message):
        browser.attachment(torrent_attachments(HTML)[0].url, thread_url("101"))
    js = browser._page.evaluate.call_args.args[0]
    assert 'mode: "same-origin"' in js
    assert 'credentials: "same-origin"' in js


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
        submit_qb_download(request, client=client)
    assert client.add_torrent_file.call_args.args[0] == torrent
    client.add_magnet.assert_not_called()


def test_site_verification_is_not_clicked_and_no_qb_submission():
    client = Mock()
    with patch("jav_pilot.indexers.forum98.ForumBrowser") as factory:
        browser = factory.return_value.__enter__.return_value
        browser.fetch.side_effect = BrowserInteractionRequired("manual")
        with pytest.raises(Forum98AttachmentError, match="手动验证"):
            submit_qb_download(REQUEST, client=client)
    browser.fetch.assert_called_once_with(thread_url("101"), allow_interstitial_clicks=False)
    browser.attachment.assert_not_called()
    client.add_magnet.assert_not_called()
    client.add_torrent_file.assert_not_called()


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
