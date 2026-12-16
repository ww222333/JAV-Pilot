"""Keyword and magnet search for the two supported 98堂 boards."""
from __future__ import annotations

import re
from dataclasses import replace
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup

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
    def search_forum(self, query: str, number: int) -> str:
        self.fetch(ORIGIN + "/forum.php?gid=1")
        page = self._page
        field = page.locator("#scbar_txt")
        field.fill(query, timeout=self._remaining_ms())
        # Use the site's form token, keeping navigation in the guarded tab.
        field.evaluate("(input) => { input.form.target = '_self' }", timeout=self._remaining_ms())
        page.locator("#scbar_btn").click(timeout=self._remaining_ms())
        page.wait_for_url(ORIGIN + "/search.php**", wait_until="domcontentloaded",
                          timeout=self._remaining_ms())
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
        metadata={"content_type": TYPES[channel], "channel": channel},
    )


def resolve(browser, result: SearchResult) -> SearchResult:
    html = browser.fetch(result.url)
    board = BeautifulSoup(html, "html.parser").select_one('#pt a[href*="forum-"]')
    path = urlsplit(urljoin(ORIGIN, board["href"])).path if board else ""
    channel = next((key for key, fid in BOARDS.items() if path == f"/forum-{fid}-1.html"), None)
    if not channel:
        raise ValueError("帖子不属于已支持的版块")
    detail = parse_detail(html, channel)
    magnets = tuple(parse_magnet_text(" ".join(detail["magnets"])))
    return replace(result, magnets=magnets,
                   magnet_hint="available" if magnets else "unavailable",
                   metadata={**result.metadata, "magnet_checked": True})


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
        rows = manju_collect_store().forum98_matches(
            query, limit=bounds.limit, offset=(bounds.page - 1) * bounds.limit,
        )
        results = {row["external_id"]: result_for(row) for row in rows}
        if bounds.page > 1 and not results and bounds.fetch_magnets and bounds.detail_limit == 0:
            return ()
        if len(results) == bounds.limit and all(item.magnets for item in results.values()):
            return tuple(results.values())
        try:
            with ForumBrowser(bounds, session_origin=ORIGIN, allowed_origins=(ORIGIN,)) as browser:
                html = browser.search_forum(query, bounds.page)
                if html:
                    for hit in parse_hits(html):
                        results.setdefault(hit["external_id"], result_for(hit))
                if bounds.fetch_magnets:
                    budget = bounds.detail_limit
                    for tid, result in list(results.items())[:bounds.limit]:
                        if not budget:
                            break
                        if result.magnets:
                            continue
                        budget -= 1
                        try:
                            results[tid] = resolve(browser, result)
                        except (BrowserFetchError, ValueError):
                            continue
        except Exception:
            # A later failed page must not discard earlier results in the search engine.
            if not results and bounds.page == 1:
                raise
        return tuple(results.values())[:bounds.limit]

    def enrich_results(self, results, bounds, *, include_images=False, detail_limit=None, cancelled=None):
        budget = bounds.detail_limit if detail_limit is None else detail_limit
        output = list(results)
        if not budget or all(result.magnets for result in results):
            return results
        with ForumBrowser(bounds, session_origin=ORIGIN, allowed_origins=(ORIGIN,)) as browser:
            for index, result in enumerate(results):
                if budget <= 0 or (cancelled and cancelled()):
                    break
                if result.magnets or not self.detail_url_allowed(result.url or ""):
                    continue
                budget -= 1
                try:
                    output[index] = resolve(browser, result)
                except (BrowserFetchError, ValueError):
                    continue
        return tuple(output)
