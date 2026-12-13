"""JAVDAY manju/CJK metadata search (separate from web-download javday)."""

from __future__ import annotations

import re
from urllib.parse import quote, urlsplit

from jav_pilot.core.models import SearchBounds, SearchResult, SourceDetails
from jav_pilot.net.http_client import FetchError

from jav_pilot.translation.chinese import to_simplified

from .manju_common import (
    absolute_url,
    clean_drama_title,
    has_cjk,
    pick_exact_title,
    query_titles,
    titles_match,
)
from .metadata_catalog import (
    MetadataCatalogIndexer,
    document,
    meta,
    metadata_result,
    refs,
    text,
)

_VIDEO_PATH_RE = re.compile(r"/videos/([A-Za-z0-9_-]+)/?", re.IGNORECASE)


class JavdayManjuIndexer(MetadataCatalogIndexer):
    name = "javday-manju"
    default_url = "https://javday.app"

    def detail_url_allowed(self, url: str) -> bool:
        path = urlsplit(url).path
        match = _VIDEO_PATH_RE.fullmatch(path) or _VIDEO_PATH_RE.search(path)
        if not match:
            return False
        slug = match.group(1).lower()
        if slug in {"page", "search", "class", "actor", "tag"}:
            return False
        return self.request_url_allowed(url)

    def search(self, query: str, bounds: SearchBounds) -> tuple[SearchResult, ...]:
        query, bounds = self._query(query, bounds)
        terms = self._search_terms(query)
        if not terms:
            return ()
        for term in terms:
            html = self._fetch(
                f"{self.base_url}/search/wd/{quote(term, safe='')}/", bounds
            )
            hits = self._parse_hits(html)
            picked = pick_exact_title(
                hits, query, title_of=lambda item: item[1], cjk=True
            )
            if picked is None:
                continue
            target, title = picked
            title = to_simplified(title)
            result = metadata_result(
                source_id=self.source_id,
                provider=self.name,
                url=target,
                code=title,
                title=title,
                resolved=False,
            )
            results = (result,)
            return self.enrich_results(results, bounds) if bounds.fetch_magnets else results
        return ()

    def resolve(self, result: SearchResult, bounds: SearchBounds) -> SearchResult:
        if not result.url or not self.detail_url_allowed(result.url):
            raise FetchError("javday-manju detail URL is invalid")
        html = self._fetch(result.url, bounds)
        soup = document(html)
        preferred = text(result.code) or text(result.title)
        heading = soup.select_one("h1, .title, .vod_title")
        title = (
            preferred
            or text(heading.get_text(" ", strip=True) if heading else "")
            or self._title_from_og(meta(soup, "og:title"))
        )
        if not title or not titles_match(title, preferred or title, cjk=True):
            raise FetchError("javday-manju detail identity does not match")
        # Site copy is Traditional Chinese; expose Simplified for the product UI.
        title = to_simplified(title)
        actors = [
            to_simplified(text(node.get_text(" ", strip=True), 200))
            for node in soup.select(".vod_actor a, .actor a")
            if text(node.get_text(" ", strip=True), 200)
        ]
        studio_node = soup.select_one(".producer a, .producer")
        studio = to_simplified(
            text(studio_node.get_text(" ", strip=True), 200) if studio_node else ""
        )
        tags = [
            to_simplified(text(node.get_text(" ", strip=True), 200))
            for node in soup.select(".vod_tag a, .tag a")
            if text(node.get_text(" ", strip=True), 200)
        ]
        cover = meta(soup, "og:image") or meta(soup, "twitter:image")
        if not cover:
            image = soup.select_one("img.lazy, .videoBox img")
            cover = absolute_url(self.base_url, image.get("src") if image else None)
        details = SourceDetails(
            title=title,
            actors=refs("actor", actors),
            makers=refs("maker", [studio] if studio else []),
            publishers=refs("publisher", [studio] if studio else []),
            tags=refs("tag", tags),
        )
        return metadata_result(
            source_id=self.source_id,
            provider=self.name,
            url=result.url,
            code=title,
            title=title,
            details=details,
            images=[("cover", cover)] if cover else (),
        )

    def _search_terms(self, query: str) -> list[str]:
        terms: list[str] = []
        for item in query_titles(query):
            if not has_cjk(item):
                continue
            traditional = self._to_traditional(item)
            for candidate in (traditional, item):
                cleaned = clean_drama_title(candidate)
                if cleaned and cleaned not in terms:
                    terms.append(cleaned)
        if not terms and has_cjk(query):
            terms.append(clean_drama_title(query) or query)
        return terms

    def _parse_hits(self, html: str) -> list[tuple[str, str]]:
        soup = document(html)
        hits: list[tuple[str, str]] = []
        seen: set[str] = set()
        for anchor in soup.select("a[href*='/videos/']"):
            href = anchor.get("href") or ""
            match = _VIDEO_PATH_RE.search(href)
            if match is None:
                continue
            slug = match.group(1)
            if slug.lower() in {"page", "search", "class", "actor", "tag"}:
                continue
            target = f"{self.base_url}/videos/{slug}/"
            if target in seen:
                continue
            title = text(anchor.get("title"))
            if not title:
                title = text(anchor.get_text(" ", strip=True))
            if not title:
                image = anchor.select_one("img")
                title = text(image.get("alt") if image else "")
            if not title:
                continue
            seen.add(target)
            hits.append((target, title))
        return hits

    @staticmethod
    def _title_from_og(og_title: str) -> str:
        title = (og_title or "").strip()
        if not title:
            return ""
        return re.split(r"[|｜_-]", title, maxsplit=1)[0].strip(" ·•-_")

    @staticmethod
    def _to_traditional(value: str) -> str:
        text_value = (value or "").strip()
        if not text_value or not has_cjk(text_value):
            return text_value
        try:
            import zhconv

            return zhconv.convert(text_value, "zh-tw")
        except Exception:
            return text_value
