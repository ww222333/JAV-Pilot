"""Keyword and magnet search for the two supported 98堂 boards."""
from __future__ import annotations

import re
import time
from dataclasses import replace
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup

from ..core.search_diagnostics import search_event
from ..core.catalog_code import title_catalog_code
from ..core.models import SearchBounds, SearchResult
from ..manju_collect.forum98 import BOARDS, ORIGIN, TYPES, parse_detail, thread_url
from ..manju_collect.store import manju_collect_store
from ..net.browser_fetcher import BrowserFetchError, BrowserPageFetcher
from ..torrent.magnet import parse_magnet_text
from .base import Indexer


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


def result_for(row: dict) -> SearchResult:
    channel = row["content_kind"]
    magnets = tuple(parse_magnet_text(" ".join(row["magnets"])))
    return SearchResult(
        source="98tang", title=row["title"], code=title_catalog_code(row["title"]),
        url=thread_url(row["external_id"]), magnets=magnets,
        magnet_hint="available" if magnets else "unknown",
        metadata={"content_type": TYPES[channel], "channel": channel, "cover": row.get("cover_url") or ""},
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
    magnets = tuple(parse_magnet_text(" ".join(detail["magnets"])))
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
        results = {row["external_id"]: result_for(row) for row in rows}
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
