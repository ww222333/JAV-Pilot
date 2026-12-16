"""Keyword and magnet search for the two supported 98堂 boards."""
from __future__ import annotations

import os
import time
import re
import time
from collections import OrderedDict
from concurrent.futures import Future
from dataclasses import dataclass, replace
from threading import Lock
from urllib.parse import parse_qsl, unquote_plus, urlencode, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from ..core.search_diagnostics import search_event
from ..core.catalog_code import title_catalog_code
from ..core.models import MagnetInfo, SearchBounds, SearchResult, TorrentVideoPreview
from ..manju_collect.forum98 import (
    ORIGIN, TYPES, attachment_for_hash, forum_thread_id, parse_detail,
    safe_attachment_label, search_board_channel, thread_url,
)
from ..manju_collect.store import manju_collect_store
from ..net.attachment_http import AttachmentTransportError, fetch_attachment
from ..net.browser_fetcher import BrowserFetchError, BrowserInteractionRequired, BrowserPageFetcher
from ..net.challenges import forum_verification_marker, is_firewall_block
from ..torrent.magnet import parse_magnet, parse_magnet_text
from .base import Indexer
from .torznab import TorznabError, inspect_torrent_video


_MAX_TORRENT_BYTES = 4 * 1024 * 1024
_ATTACHMENT_CDN = "https://xia.jhdnsd1.courses"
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


_DIAGNOSTIC_STAGES = {
    "thread": "读取帖子",
    "forum_attachment": "原站附件",
    "cdn_attachment": "附件服务器",
    "metainfo": "种子文件校验",
}
_DIAGNOSTIC_HOSTS = frozenset({urlsplit(ORIGIN).hostname, urlsplit(_ATTACHMENT_CDN).hostname})
_GATE_LABELS = {
    "challenge_header": "验证响应头",
    "challenge_form": "验证表单",
    "challenge_script": "验证页脚本",
    "browser_confirmation": "站点确认页",
    "browser_gate": "浏览器验证页",
}


class Forum98AttachmentError(ValueError):
    def __init__(self, message: str, *, stage: str = "", host: str | None = None,
                 status: int | None = None, reason: str = ""):
        self.diagnostic: dict[str, str | int] = {}
        if stage in _DIAGNOSTIC_STAGES:
            self.diagnostic["stage"] = stage
            parts = [_DIAGNOSTIC_STAGES[stage]]
            if host and host in _DIAGNOSTIC_HOSTS:
                self.diagnostic["hostname"] = host
                parts.append(host)
            if type(status) is int and 100 <= status <= 599:
                self.diagnostic["upstream_status"] = status
                parts.append(f"HTTP {status}")
            if reason:
                self.diagnostic["reason"] = reason
                if reason in _GATE_LABELS:
                    parts.append(_GATE_LABELS[reason])
            message += " (" + " / ".join(parts) + ")"
        super().__init__(message)


def _attachment_error(
    body: bytes, *, status: int | None = None, final_url: str = "",
    stage: str = "", challenge_header: bool = False,
) -> Forum98AttachmentError:
    parsed = urlsplit(final_url)
    host = parsed.hostname
    stage = stage or ("cdn_attachment" if host == urlsplit(_ATTACHMENT_CDN).hostname
                      else "forum_attachment" if host else "metainfo")

    def failure(message: str, reason: str) -> Forum98AttachmentError:
        return Forum98AttachmentError(message, stage=stage, host=host, status=status, reason=reason)

    query = dict(parse_qsl(parsed.query))
    text = body[:65536].decode("utf-8-sig", errors="replace")
    if "\ufffd" in text:
        text = body[:65536].decode("gb18030", errors="replace")
    if is_firewall_block(text):
        return failure("98堂拦截了 Pilot 所在设备的网络请求", "firewall_block")
    if not challenge_header and "\u786e\u8ba4\u8bbf\u95ee" in text and (
        "\u60a8\u5373\u5c06\u8bbf\u95ee" in text or "you are about to visit" in text.lower()
    ):
        return failure("98堂返回访问确认页，并未提供种子文件", "browser_confirmation")
    if marker := forum_verification_marker(text, challenge_header=challenge_header):
        return failure("98堂返回人工验证页，并未提供种子文件", marker)
    login_page = parsed.path == "/member.php" and query.get("mod") == "logging"
    if login_page or status == 401:
        return failure("98堂要求 Pilot 的浏览会话登录；你的普通浏览器登录不会自动共享", "login_required")
    confirm_page = parsed.path == "/forum.php" and query.get("mod") == "misc" and query.get("action") in {"attachcredit", "attachpay"}
    if confirm_page:
        return failure("98堂要求手动确认或使用积分", "credit_confirmation")
    if status in {404, 410}:
        return failure("98堂附件已找不到", "attachment_missing")
    if status == 403:
        return failure("98堂拒绝 Pilot 的附件请求；请检查容器网络或附件权限", "attachment_denied")
    if status is not None and status != 200:
        return failure(f"98堂附件请求失败（HTTP {status}）", "http_error")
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
        return failure("98堂返回的是网页，不是 .torrent 文件", "unexpected_html")
    return failure("98堂返回的附件不是可验证的 .torrent 文件", "invalid_metainfo")


def parse_hits(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    hits = []
    for row in soup.select("li.pbw[id]"):
        tid = row["id"]
        link = row.select_one("h3 a[href]")
        if not link or forum_thread_id(link["href"]) != tid:
            continue
        channel = search_board_channel([board["href"] for board in row.select("a[href]")])
        if channel:
            hits.append({"external_id": tid, "title": link.get_text(strip=True),
                         "content_kind": channel, "magnets": []})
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

    def _challenge_pending(self, html: str, *, allow_interstitial_clicks: bool) -> bool:
        if allow_interstitial_clicks:
            return super()._challenge_pending(html, allow_interstitial_clicks=True)
        return forum_verification_marker(html) is not None

    def attachment(self, url: str, referer: str) -> bytes:
        if not self._page or not self._navigation_allowed(url) or not self._navigation_allowed(referer):
            raise Forum98AttachmentError("98堂附件地址无效")

        def check_gate(target: str) -> None:
            parsed = urlsplit(target)
            try:
                params = dict(parse_qsl(parsed.query, max_num_fields=32))
            except ValueError:
                raise AttachmentTransportError("redirect") from None
            if (parsed.path == "/member.php" and params.get("mod") == "logging") or (
                parsed.path == "/forum.php" and params.get("mod") == "misc"
                and params.get("action") in {"attachcredit", "attachpay"}
            ):
                raise _attachment_error(b"", final_url=target)

        # The attachment link is a normal download, not an in-page script request.
        # Copy only the app session's relevant cookies for the single allowed origin.
        try:
            cookies = self._context.cookies([url, referer])
            user_agent = self._page.evaluate("navigator.userAgent")
        except Exception:
            raise Forum98AttachmentError("Pilot 无法读取自己的 98堂浏览会话") from None
        proxy = os.environ.get("JAV_PILOT_PROXY") or os.environ.get("HTTPS_PROXY") or os.environ.get("ALL_PROXY")
        try:
            attachment = fetch_attachment(
                url, origin=self._session_origin or ORIGIN, referer=referer,
                browser_cookies=cookies, user_agent=user_agent, proxy=proxy,
                max_bytes=_MAX_TORRENT_BYTES,
                deadline=time.monotonic() + self._remaining_ms() / 1000,
                check_gate=check_gate,
                public_download_origin=_ATTACHMENT_CDN if (self._session_origin or ORIGIN) == ORIGIN else None,
            )
        except AttachmentTransportError as exc:
            if exc.kind == "cross_origin" and exc.hostname:
                if exc.changed == "scheme":
                    protocol = "HTTP" if exc.scheme == "http" else "HTTPS"
                    detail = f"目标仍是 {exc.hostname}，但协议变成了 {protocol}"
                elif exc.changed == "port":
                    detail = f"目标仍是 {exc.hostname}，但端口不同"
                else:
                    detail = f"目标域名变成了 {exc.hostname}"
                raise Forum98AttachmentError(f"98堂附件跳转被拦截（{detail}），未提交给 qBittorrent") from None
            messages = {
                "cross_origin": "98堂附件链接跳到了非本站域名，Pilot 已停止",
                "redirect": "98堂附件重定向循环或次数过多",
                "malformed_redirect": "98堂附件返回了格式异常的重定向地址，未提交给 qBittorrent",
                "dns": "Pilot 无法解析 98堂附件服务器的公网地址",
                "proxy": "Pilot 无法通过配置的代理连接 98堂附件服务器",
                "tls": "Pilot 无法验证 98堂附件服务器的 HTTPS 连接",
                "timeout": "98堂附件请求超时",
                "size": "98堂返回的种子文件超过 4 MB",
            }
            raise Forum98AttachmentError(messages.get(exc.kind, "Pilot 与 98堂附件服务器的连接失败")) from None
        if (attachment.challenge_header or attachment.status != 200
                or attachment.body.lstrip(b"\xef\xbb\xbf \r\n\t").startswith(b"<")):
            raise _attachment_error(
                attachment.body, status=attachment.status, final_url=attachment.url,
                challenge_header=attachment.challenge_header,
            )
        return attachment.body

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


def _posted_magnet(magnet: MagnetInfo) -> str | None:
    routing = {"x.98tang", "x.ptlisting"}
    names = {key.casefold() for key in magnet.params}
    if not names.intersection(routing):
        return magnet.uri
    # An identifier and an internal routing key alone are not an original link.
    if not names.difference(routing | {"xt"}):
        return None
    parts = urlsplit(magnet.uri)
    query = "&".join(
        segment for segment in parts.query.split("&")
        if unquote_plus(segment.partition("=")[0]).casefold() not in routing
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
        attachment_name = safe_attachment_label(meta.get("attachment_name")) or None
        handles.append(replace(
            parse_magnet(m.uri),
            display_name=m.display_name or attachment_name, exact_length=m.exact_length,
            posted_magnet=_posted_magnet(m),
            attachment_name=safe_attachment_label(meta.get("attachment_name")) or None,
            post_size_bytes=size if not (m.exact_length and m.exact_length > 0) else None,
            torrent_video=None,
        ))
    return tuple(handles)


@dataclass(frozen=True)
class ForumTorrentFile:
    body: bytes
    filename: str
    video: TorrentVideoPreview | None = None



# Only explicitly requested and validated attachments enter this short-lived cache.
# Cache the bytes, never a signed attachment URL, so submitting to qB costs no second GET.
_PREPARED_SECONDS = 15 * 60
_PREPARED_LIMIT = 16  # At most 16 * _MAX_TORRENT_BYTES bytes.
_PENDING_LIMIT = 4
_PreparedKey = tuple[str, str]
_PreparedValue = tuple[float, ForumTorrentFile]
_PREPARED: OrderedDict[_PreparedKey, _PreparedValue] = OrderedDict()
_PREPARING: dict[_PreparedKey, Future[_PreparedValue]] = {}
_PREPARED_LOCK = Lock()


class Forum98PreparationRequired(Forum98AttachmentError):
    pass


def _prepared_key(magnet: MagnetInfo) -> _PreparedKey:
    values = magnet.params.get("x.98tang")
    if not values or len(values) != 1 or "x.ptlisting" in magnet.params:
        raise Forum98AttachmentError("缺少有效的 98 堂附件标识")
    thread_url(values[0])  # Accept only an internal numeric thread ID, never an input URL.
    if not re.fullmatch(r"[0-9a-f]{40}", magnet.info_hash):
        raise Forum98AttachmentError("98堂种子哈希无效")
    return values[0], magnet.info_hash


def _get_prepared(key: _PreparedKey) -> _PreparedValue | None:
    # Called under _PREPARED_LOCK, including by qB submission.
    cached = _PREPARED.get(key)
    if cached and cached[0] > time.monotonic():
        _PREPARED.move_to_end(key)
        return cached
    _PREPARED.pop(key, None)
    return None


def prepare_torrent(magnet: MagnetInfo) -> dict[str, object]:
    key = _prepared_key(magnet)
    with _PREPARED_LOCK:
        cached = _get_prepared(key)
        pending = _PREPARING.get(key)
        owner = not cached and pending is None
        if owner:
            if len(_PREPARING) >= _PENDING_LIMIT:
                raise Forum98AttachmentError("当前解析任务过多，请稍后再试")
            pending = _PREPARING[key] = Future()
    if cached is None:
        assert pending is not None
        if owner:
            try:
                torrent = download_torrent(*key)
                cached = (time.monotonic() + _PREPARED_SECONDS, torrent)
                with _PREPARED_LOCK:
                    _PREPARED[key] = cached
                    while len(_PREPARED) > _PREPARED_LIMIT:
                        _PREPARED.popitem(last=False)
                pending.set_result(cached)
            except BaseException as exc:
                pending.set_exception(exc)
                raise
            finally:
                with _PREPARED_LOCK:
                    _PREPARING.pop(key, None)
        else:
            cached = pending.result()
    expires, torrent = cached
    return {
        "ok": True,
        "info_hash": key[1],
        "expires_in_seconds": max(1, int(expires - time.monotonic())),
        "torrent_video": torrent.video.to_dict() if torrent.video else None,
    }


def require_prepared_torrent(magnet: MagnetInfo) -> ForumTorrentFile:
    key = _prepared_key(magnet)
    with _PREPARED_LOCK:
        cached = _get_prepared(key)
    if cached is None:
        raise Forum98PreparationRequired("98堂种子尚未解析或已过期，请先解析种子")
    return cached[1]


def download_torrent(tid: str, info_hash: str) -> ForumTorrentFile:
    url = thread_url(tid)
    browser = None
    try:
        with ForumBrowser(SearchBounds(timeout_seconds=30), session_origin=ORIGIN,
                          allowed_origins=(ORIGIN,)) as browser:
            html = browser.fetch(url, allow_interstitial_clicks=False)
            try:
                attachment = attachment_for_hash(html, info_hash)
            except ValueError as exc:
                # A missing post often means the thread itself has gated access.
                if not BeautifulSoup(html, "html.parser").select_one("#thread_subject"):
                    raise _attachment_error(
                        html.encode(), status=browser._document_status, final_url=browser._page.url,
                        stage="thread",
                    ) from None
                raise Forum98AttachmentError(str(exc)) from None
            body = browser.attachment(attachment.url, url)
            try:
                verified_hash, video = inspect_torrent_video(body)
            except TorznabError:
                raise _attachment_error(body) from None
            if verified_hash != info_hash:
                raise Forum98AttachmentError("98堂种子与所选资源的哈希不一致，已停止下载")
            if video is not None:
                _remember_video(info_hash, video)
            return ForumTorrentFile(body, attachment.filename, video)
    except BrowserInteractionRequired as exc:
        confirmation = str(exc) == "site requires browser confirmation"
        raise Forum98AttachmentError(
            "98堂返回访问确认页" if confirmation else "98堂要求 Pilot 的浏览会话手动验证",
            stage="thread", host=urlsplit(ORIGIN).hostname, status=getattr(browser, "_document_status", None),
            reason="browser_confirmation" if confirmation else "browser_gate",
        ) from None
    except ValueError:
        raise
    except BrowserFetchError:
        # Browser exceptions can contain signed URLs; only report the controlled phase.
        raise Forum98AttachmentError(
            "Pilot 无法读取 98堂帖子，请检查容器到站点的网络",
            stage="thread", host=urlsplit(ORIGIN).hostname, status=getattr(browser, "_document_status", None),
            reason="thread_read_failed",
        ) from None
    except Exception:
        raise Forum98AttachmentError("Pilot 无法读取 98堂帖子，请检查容器到站点的网络") from None


def result_for(row: dict, *, from_collection: bool = False) -> SearchResult:
    channel = row["content_kind"]
    magnets = _file_handles(row["external_id"], row["magnets"], row.get("forum_torrent_meta"))
    return SearchResult(
        source="98tang", title=row["title"], code=title_catalog_code(row["title"]),
        url=thread_url(row["external_id"]), magnets=magnets,
        magnet_hint="unknown",
        metadata={
            "content_type": TYPES[channel],
            "channel": channel,
            "cover": row.get("cover_url") or "",
            "from_collection": from_collection,
        },
    )


def resolve(browser, result: SearchResult) -> SearchResult:
    tid = forum_thread_id(result.url or "")
    if not tid:
        raise ValueError("98堂帖子链接不属于本站")
    identity = result.code or result.title
    search_event("98tang", identity, "thread_started", "开始读取帖子首帖")
    try:
        html = browser.fetch(thread_url(tid))
    except Exception as exc:
        search_event("98tang", identity, "thread_failed", "帖子详情无法访问", error=exc)
        raise
    search_event("98tang", identity, "thread_received", "帖子详情已读取，开始解析正文和磁链")
    detail = parse_detail(html)
    magnets = _file_handles(tid, detail["magnets"], detail.get("forum_torrent_meta"))
    search_event("98tang", identity, "thread_magnets",
                 f"首帖解析完成，磁链 {len(magnets)} 条，图片 {len(detail['images'])} 张",
                 magnet_count=len(magnets))
    return replace(result, magnets=magnets,
                   magnet_hint="unknown" if magnets else "unavailable",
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
        return url.lower().startswith("https://") and forum_thread_id(url) is not None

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
