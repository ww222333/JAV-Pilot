"""Keyword and magnet search for the two supported 98堂 boards."""
from __future__ import annotations

import base64
import re
import time
from collections import OrderedDict
from dataclasses import dataclass, replace
from threading import Lock
from urllib.parse import parse_qsl, unquote_plus, urlencode, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from ..core.search_diagnostics import search_event
from ..core.catalog_code import title_catalog_code
from ..core.models import MagnetInfo, SearchBounds, SearchResult, TorrentVideoPreview
from ..manju_collect.forum98 import BOARDS, ORIGIN, TYPES, parse_detail, safe_attachment_label, thread_url, torrent_attachments
from ..manju_collect.store import manju_collect_store
from ..net.browser_fetcher import BrowserFetchError, BrowserInteractionRequired, BrowserPageFetcher
from ..net.challenges import is_challenge, is_firewall_block
from ..torrent.magnet import parse_magnet, parse_magnet_text
from .base import Indexer
from .torznab import TorznabError, inspect_torrent_video


_MAX_TORRENT_BYTES = 4 * 1024 * 1024
_VIDEO_CACHE_LIMIT = 256
_VIDEO_CACHE: OrderedDict[str, TorrentVideoPreview] = OrderedDict()
_VIDEO_CACHE_LOCK = Lock()


def _cached_video(info_hash: str) -> TorrentVideoPreview | None:
    with _VIDEO_CACHE_LOCK:
        return _VIDEO_CACHE.get(info_hash)


def _remember_video(info_hash: str, video: TorrentVideoPreview) -> None:
    with _VIDEO_CACHE_LOCK:
        _VIDEO_CACHE[info_hash] = video
        _VIDEO_CACHE.move_to_end(info_hash)
        if len(_VIDEO_CACHE) > _VIDEO_CACHE_LIMIT:
            _VIDEO_CACHE.popitem(last=False)


class Forum98AttachmentError(ValueError):
    pass


# Use the active forum page's browser transport and its existing credentials.
# Fetch's same-origin mode blocks cross-origin redirects before following them.
# Nothing here clicks forms, solves verification or imports the user's cookies.
_FETCH_ATTACHMENT = r"""
async ({ url, referer, timeout, limit }) => {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeout);
    try {
        const response = await fetch(url, {
            credentials: "same-origin", mode: "same-origin", redirect: "follow",
            referrer: referer, referrerPolicy: "same-origin", cache: "no-store",
            signal: controller.signal,
        });
        const status = response.status;
        const finalUrl = response.url;
        const reader = response.body?.getReader();
        if (!reader) return { status, finalUrl, body: "" };
        const chunks = [];
        const readLimit = status === 200 ? limit : 64 * 1024;
        let size = 0;
        if (status === 200 && Number(response.headers.get("content-length")) > limit) {
            return { status, finalUrl, issue: "too_large" };
        }
        while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            const available = readLimit - size;
            if (status === 200 && value.length > available) {
                return { status, finalUrl, issue: "too_large" };
            }
            chunks.push(value.subarray(0, available));
            size += Math.min(value.length, available);
            if (status !== 200 && size >= readLimit) break;
        }
        let raw = "";
        for (const chunk of chunks) {
            for (let offset = 0; offset < chunk.length; offset += 8192) {
                raw += String.fromCharCode(...chunk.subarray(offset, offset + 8192));
            }
        }
        return { status, finalUrl, body: btoa(raw) };
    } catch (_) {
        return { issue: controller.signal.aborted ? "timeout" : "network" };
    } finally {
        controller.abort();
        clearTimeout(timer);
    }
}
"""


def _attachment_error(body: bytes, *, status: int = 200, final_url: str = "") -> Forum98AttachmentError:
    parsed = urlsplit(final_url)
    query = dict(parse_qsl(parsed.query))
    text = body[:65536].decode("utf-8-sig", errors="replace")
    if "\ufffd" in text:
        text = body[:65536].decode("gb18030", errors="replace")
    if is_firewall_block(text):
        return Forum98AttachmentError("98堂拦截了 Pilot 所在设备的网络请求")
    if is_challenge(text):
        return Forum98AttachmentError("98堂要求 Pilot 的浏览会话进行人工验证；可先在浏览器下载种子，再导入 qBittorrent")
    login_page = parsed.path == "/member.php" and query.get("mod") == "logging"
    if login_page or status == 401:
        return Forum98AttachmentError("98堂要求 Pilot 的浏览会话登录；你的普通浏览器登录不会自动共享")
    confirm_page = parsed.path == "/forum.php" and query.get("mod") == "misc" and query.get("action") in {"attachcredit", "attachpay"}
    if confirm_page:
        return Forum98AttachmentError("98堂要求手动确认或使用积分；请在站内下载种子后导入 qBittorrent")
    if status in {404, 410}:
        return Forum98AttachmentError(f"98堂附件已找不到（HTTP {status}）")
    if status == 403:
        return Forum98AttachmentError("98堂拒绝 Pilot 的附件请求（HTTP 403）；请检查容器网络或附件权限")
    if status != 200:
        return Forum98AttachmentError(f"98堂附件请求失败（HTTP {status}）")
    if text.lstrip().startswith("<"):
        soup = BeautifulSoup(text, "html.parser")
        message = soup.select_one("#messagetext")
        text = message.get_text(" ", strip=True) if message else ""
        if re.search(r"(?:请|請|需要|必须|必須).{0,12}(?:登录|登入|登錄)|(?:登录|登入|登錄)[后後].{0,12}(?:下载|下載)|log\s*in to", text, re.I):
            return Forum98AttachmentError("98堂要求 Pilot 的浏览会话登录；你的普通浏览器登录不会自动共享")
        if re.search(r"没有权限|沒有權限|下载权限|下載權限|not have permission", text, re.I):
            return Forum98AttachmentError("98堂报告 Pilot 的浏览会话没有附件下载权限")
        if re.search(r"附件.{0,12}(?:过期|過期|不存在)", text):
            return Forum98AttachmentError("98堂报告附件链接已失效")
        return Forum98AttachmentError("98堂返回的是网页，不是 .torrent 文件；可在原帖手动下载后导入 qBittorrent")
    return Forum98AttachmentError("98堂返回的附件不是可验证的 .torrent 文件")


def parse_hits(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    channels = {f"/forum-{fid}-1.html": key for key, fid in BOARDS.items()}
    hits = []
    for row in soup.select("li.pbw[id]"):
        tid = row["id"]
        link = row.select_one("h3 a[href]")
        if not tid.isdecimal() or not link:
            continue
        for board in row.select('a[href*="forum-"]'):
            channel = channels.get(urlsplit(urljoin(ORIGIN, board["href"])).path)
            if channel:
                hits.append({"external_id": tid, "title": link.get_text(strip=True),
                             "content_kind": channel, "magnets": []})
                break
    if not hits and not soup.select_one(".slst, #threadlist, .sttl"):
        raise BrowserFetchError("98堂搜索暂不可用，请检查访问验证或搜索频率")
    return hits


class ForumBrowser(BrowserPageFetcher):
    def __enter__(self):
        search_bounds = self.bounds
        # Persistent Chromium profiles can take longer on NAS-mounted storage.
        self.bounds = replace(search_bounds, timeout_seconds=max(60.0, search_bounds.timeout_seconds))
        try:
            super().__enter__()
        finally:
            self.bounds = search_bounds
        # Startup gets its own budget before verification and search begin.
        self._deadline = time.monotonic() + search_bounds.timeout_seconds
        return self

    def attachment(self, url: str, referer: str) -> bytes:
        if not self._page or not self._navigation_allowed(url) or not self._navigation_allowed(referer):
            raise Forum98AttachmentError("98堂附件地址无效")
        try:
            response = self._page.evaluate(
                _FETCH_ATTACHMENT, {"url": url, "referer": referer,
                                    "timeout": self._remaining_ms(), "limit": _MAX_TORRENT_BYTES},
            )
        except Exception:
            raise Forum98AttachmentError("Pilot 的浏览器未能读取 98堂附件") from None
        issue = response.get("issue")
        if issue == "too_large":
            raise Forum98AttachmentError("98堂返回的种子文件超过 4 MB")
        if issue == "timeout":
            raise Forum98AttachmentError("98堂附件请求超时")
        if issue == "network":
            raise Forum98AttachmentError("98堂附件请求失败或转到了其他站点")
        try:
            status = int(response["status"])
            final_url = response["finalUrl"]
            body = base64.b64decode(response["body"], validate=True)
        except (ValueError, KeyError, TypeError):
            raise Forum98AttachmentError("98堂附件响应格式无效") from None
        if not final_url or not self._navigation_allowed(final_url):
            raise Forum98AttachmentError("98堂附件转到了其他站点，已停止")
        if status != 200:
            raise _attachment_error(body, status=status, final_url=final_url)
        if len(body) > _MAX_TORRENT_BYTES:
            raise Forum98AttachmentError("98堂返回的种子文件超过 4 MB")
        # Trust the validated bytes below, not the server's Content-Type label.
        if body.lstrip(b"\xef\xbb\xbf \r\n\t").startswith(b"<"):
            raise _attachment_error(body, final_url=final_url)
        return body

    def search_forum(self, query: str, number: int, search_url: str = "") -> str:
        if search_url:
            parsed = urlsplit(search_url)
            if not self._navigation_allowed(search_url) or parsed.path != "/search.php":
                raise BrowserFetchError("98堂分页链接无效")
            params = dict(parse_qsl(parsed.query))
            params["page"] = str(number)
            return self.fetch(ORIGIN + "/search.php?" + urlencode(params))
        search_event("98tang", query, "forum_connection_started", "开始连接论坛并检查访问验证")
        self.fetch(ORIGIN + "/forum.php?gid=1")
        search_event("98tang", query, "forum_connection_ready", "论坛可访问，开始提交搜索关键词")
        page = self._page
        field = page.locator("#scbar_txt")
        field.fill(query, timeout=self._remaining_ms())
        # Use the site's form token, keeping navigation in the guarded tab.
        field.evaluate("(input) => { input.form.target = '_self' }", timeout=self._remaining_ms())
        with page.expect_navigation(wait_until="domcontentloaded", timeout=self._remaining_ms()):
            page.locator("#scbar_btn").click(timeout=self._remaining_ms())
        if not self._navigation_allowed(page.url) or urlsplit(page.url).path != "/search.php":
            raise BrowserFetchError("98堂搜索跳转异常")
        page.wait_for_selector(".slst, .sttl, #messagetext", timeout=self._remaining_ms())
        if number > 1:
            # Use the freshly issued search id, never a user-supplied destination.
            next_link = page.locator("a.nxt").first
            if not next_link.count():
                return ""
            href = urlsplit(urljoin(ORIGIN, next_link.get_attribute("href") or ""))
            if href.path != "/search.php" or not self._navigation_allowed(href.geturl()):
                raise BrowserFetchError("98堂分页链接无效")
            params = dict(parse_qsl(href.query))
            params["page"] = str(number)
            return self.fetch(ORIGIN + "/search.php?" + urlencode(params))
        return self._page_html()


def _posted_magnet(magnet: MagnetInfo) -> str:
    # Keep the posted tracker, display name and other fields; never carry Pilot routing keys.
    internal = {"x.98tang", "x.ptlisting"}
    uri = magnet.uri
    if not any(key.casefold() in internal for key in magnet.params):
        return uri
    parts = urlsplit(uri)
    query = "&".join(
        segment for segment in parts.query.split("&")
        if unquote_plus(segment.partition("=")[0]).casefold() not in internal
    )
    return urlunsplit(parts._replace(query=query))


def _file_handles(tid: str, magnets: list[str], forum_meta: object = None) -> tuple[MagnetInfo, ...]:
    # Internal handles never contain attachment links or expiring Discuz aid values.
    thread_url(tid)
    stored = forum_meta if isinstance(forum_meta, dict) else {}
    handles = []
    for m in parse_magnet_text(" ".join(value for value in magnets if isinstance(value, str))):
        meta = stored.get(m.info_hash)
        meta = meta if isinstance(meta, dict) else {}
        post_size = meta.get("post_size_bytes")
        size = post_size if type(post_size) is int and 0 < post_size <= 10**16 else None
        handles.append(replace(
            parse_magnet(f"magnet:?xt=urn:btih:{m.info_hash}&x.98tang={tid}"),
            display_name=m.display_name, exact_length=m.exact_length,
            posted_magnet=_posted_magnet(m),
            attachment_name=safe_attachment_label(meta.get("attachment_name")) or None,
            post_size_bytes=size if not (m.exact_length and m.exact_length > 0) else None,
            torrent_video=_cached_video(m.info_hash),
        ))
    return tuple(handles)


@dataclass(frozen=True)
class ForumTorrentFile:
    body: bytes
    filename: str
    video: TorrentVideoPreview | None = None


def download_torrent(tid: str, info_hash: str) -> ForumTorrentFile:
    url = thread_url(tid)
    errors: list[Forum98AttachmentError] = []
    mismatch = False
    try:
        with ForumBrowser(SearchBounds(timeout_seconds=30), session_origin=ORIGIN,
                          allowed_origins=(ORIGIN,)) as browser:
            html = browser.fetch(url, allow_interstitial_clicks=False)
            try:
                links = torrent_attachments(html)
            except ValueError as exc:
                # A missing post often means the thread itself has gated access.
                if not BeautifulSoup(html, "html.parser").select_one("#thread_subject"):
                    raise _attachment_error(html.encode(), final_url=browser._page.url) from None
                raise Forum98AttachmentError(str(exc)) from None
            if not links:
                raise Forum98AttachmentError("98堂首帖未显示可用的 .torrent 附件")
            for attachment in links:
                try:
                    body = browser.attachment(attachment.url, url)
                    verified_hash, video = inspect_torrent_video(body)
                except Forum98AttachmentError as exc:
                    errors.append(exc)
                    continue
                except TorznabError:
                    errors.append(_attachment_error(body))
                    continue
                if verified_hash == info_hash:
                    if video is not None:
                        _remember_video(info_hash, video)
                    return ForumTorrentFile(body, attachment.filename, video)
                mismatch = True
    except BrowserInteractionRequired:
        raise Forum98AttachmentError("98堂要求 Pilot 的浏览会话手动验证；可先在浏览器下载种子，再导入 qBittorrent") from None
    except ValueError:
        raise
    except Exception:
        # Browser errors may include a session-specific URL; keep them out of user messages.
        raise Forum98AttachmentError("Pilot 无法读取 98堂帖子，请检查容器到站点的网络") from None
    if mismatch:
        raise Forum98AttachmentError("98堂种子与所选资源的哈希不一致，已停止下载")
    if errors:
        raise errors[0]
    raise Forum98AttachmentError("98堂首帖未显示可用的 .torrent 附件")


def result_for(row: dict, *, from_collection: bool = False) -> SearchResult:
    channel = row["content_kind"]
    magnets = _file_handles(row["external_id"], row["magnets"], row.get("forum_torrent_meta"))
    return SearchResult(
        source="98tang", title=row["title"], code=title_catalog_code(row["title"]),
        url=thread_url(row["external_id"]), magnets=magnets,
        magnet_hint="available" if magnets else "unknown",
        metadata={
            "content_type": TYPES[channel],
            "channel": channel,
            "cover": row.get("cover_url") or "",
            "from_collection": from_collection,
        },
    )


def resolve(browser, result: SearchResult) -> SearchResult:
    identity = result.code or result.title
    search_event("98tang", identity, "thread_started", "开始读取帖子首帖")
    try:
        html = browser.fetch(result.url)
    except Exception as exc:
        search_event("98tang", identity, "thread_failed", "帖子详情无法访问", error=exc)
        raise
    search_event("98tang", identity, "thread_received", "帖子详情已读取，开始解析正文和磁链")
    board = BeautifulSoup(html, "html.parser").select_one('#pt a[href*="forum-"]')
    path = urlsplit(urljoin(ORIGIN, board["href"])).path if board else ""
    channel = next((key for key, fid in BOARDS.items() if path == f"/forum-{fid}-1.html"), None)
    if not channel:
        raise ValueError("帖子不属于已支持的版块")
    detail = parse_detail(html, channel)
    tid = urlsplit(result.url).path.split("-")[1]
    magnets = _file_handles(tid, detail["magnets"], detail.get("forum_torrent_meta"))
    search_event("98tang", identity, "thread_magnets",
                 f"首帖解析完成，磁链 {len(magnets)} 条，图片 {len(detail['images'])} 张",
                 magnet_count=len(magnets))
    return replace(result, magnets=magnets,
                   magnet_hint="available" if magnets else "unavailable",
                   metadata={
                       **result.metadata, "magnet_checked": True, "magnet_error": None,
                       "cover": detail["cover_url"],
                       "images": [{"kind": "sample", "url": url} for url in detail["images"]],
                       "images_resolved": True, "images_error": None,
                   })


class Forum98Indexer(Indexer):
    name = "98tang"
    source_id = "98tang"

    def detail_url_allowed(self, url: str) -> bool:
        return bool(re.fullmatch(re.escape(ORIGIN) + r"/thread-[0-9]+-1-1[.]html", url))

    def search(self, query: str, bounds: SearchBounds) -> tuple[SearchResult, ...]:
        bounds = bounds.normalized()
        query = query.strip()
        if not query:
            return ()
        # First navigation may need to establish the forum verification session.
        bounds = replace(bounds, timeout_seconds=max(30.0, bounds.timeout_seconds))
        rows = manju_collect_store().forum98_matches(
            query, limit=bounds.limit, offset=(bounds.page - 1) * bounds.limit,
        )
        results = {
            row["external_id"]: result_for(row, from_collection=True)
            for row in rows
        }
        if len(results) == bounds.limit and all(item.magnets for item in results.values()):
            return tuple(results.values())
        try:
            with ForumBrowser(bounds, session_origin=ORIGIN, allowed_origins=(ORIGIN,)) as browser:
                cached = getattr(self, "_search_pages", {}).get(query)
                search_url = cached[1] if cached and time.monotonic() - cached[0] < 120 and bounds.page > 1 else ""
                html = browser.search_forum(query, bounds.page, search_url)
                if html and browser._page:
                    url = browser._page.url
                    if urlsplit(url).path == "/search.php" and browser._navigation_allowed(url):
                        pages = getattr(self, "_search_pages", {})
                        pages = {key: value for key, value in pages.items() if time.monotonic() - value[0] < 120}
                        pages[query] = (time.monotonic(), url)
                        self._search_pages = pages
                if html:
                    for hit in parse_hits(html):
                        results.setdefault(hit["external_id"], result_for(hit))
        except Exception:
            if not results:
                raise
        output = tuple(results.values())[:bounds.limit]
        if bounds.fetch_magnets:
            # Close the list browser before acquiring another guarded browser session.
            pending = tuple(replace(result, metadata={
                **result.metadata, "magnet_error": "等待详情解析，可打开详情重新解析",
            }) if not result.magnets else result for result in output)
            query_code = title_catalog_code(query)
            ordered = sorted(pending, key=lambda result: bool(query_code and result.code == query_code), reverse=True)
            try:
                enriched = self.enrich_results(tuple(ordered), bounds)
                by_url = {result.url: result for result in enriched}
                output = tuple(by_url[result.url] for result in pending)
            except (BrowserFetchError, ValueError) as exc:
                output = tuple(replace(result, metadata={
                    **result.metadata, "magnet_error": str(exc)[:300],
                }) if not result.magnets else result for result in pending)
        return output


    def enrich_results(self, results, bounds, *, include_images=False, detail_limit=None, cancelled=None):
        budget = bounds.detail_limit if detail_limit is None else detail_limit
        output = list(results)
        if not budget or (not include_images and all(result.magnets for result in results)):
            return results
        with ForumBrowser(bounds, session_origin=ORIGIN, allowed_origins=(ORIGIN,)) as browser:
            for index, result in enumerate(results):
                if budget <= 0 or (cancelled and cancelled()):
                    break
                if (result.magnets and not include_images) or not self.detail_url_allowed(result.url or ""):
                    continue
                budget -= 1
                try:
                    output[index] = resolve(browser, result)
                except (BrowserFetchError, ValueError) as exc:
                    output[index] = replace(result, metadata={
                        **result.metadata, "magnet_error": str(exc)[:300],
                        "images_error": str(exc)[:300],
                    })
        return tuple(output)
