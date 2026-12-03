"""Huangguo drama library metadata (huangguodrama.ai)."""

from __future__ import annotations

import re
from urllib.parse import quote, urlsplit

from jav_pilot.core.models import SearchBounds, SearchResult, SourceDetails
from jav_pilot.net.http_client import FetchError

from .manju_common import absolute_url, pick_exact_title, query_titles, titles_match
from .metadata_catalog import (
    MetadataCatalogIndexer,
    document,
    meta,
    metadata_result,
    refs,
    text,
)

_RSC_CARD_RE = re.compile(
    r'"href":"/drama-library/(\d+)/"[^{]*?\{[^{]*?"aria-label":"([^"]+)"',
)
_LIBRARY_HREF_RE = re.compile(r"/drama-library/(\d+)/?")


class HuangguodramaIndexer(MetadataCatalogIndexer):
    name = "huangguodrama"
    default_url = "https://huangguodrama.ai"

    def detail_url_allowed(self, url: str) -> bool:
        return self.request_url_allowed(url) and bool(
            _LIBRARY_HREF_RE.search(urlsplit(url).path)
        )

    def search(self, query: str, bounds: SearchBounds) -> tuple[SearchResult, ...]:
        query, bounds = self._query(query, bounds)
        titles = query_titles(query)
        if not titles:
            return ()
        for term in titles:
            html = self._fetch(f"{self.base_url}/search/?q={quote(term)}", bounds)
            hits = self._parse_hits(html)
            picked = pick_exact_title(hits, query, title_of=lambda item: item[1])
            if picked is None:
                continue
            drama_id, title = picked
            target = f"{self.base_url}/drama-library/{drama_id}/"
            cover = f"{self.base_url}/drama-library/covers/{drama_id}.webp"
            result = metadata_result(
                source_id=self.source_id,
                provider=self.name,
                url=target,
                code=title,
                title=title,
                resolved=False,
                images=[("cover", cover)],
                extra={"external_id": drama_id},
            )
            results = (result,)
            return self.enrich_results(results, bounds) if bounds.fetch_magnets else results
        return ()

    def resolve(self, result: SearchResult, bounds: SearchBounds) -> SearchResult:
        if not result.url or not self.detail_url_allowed(result.url):
            raise FetchError("huangguodrama detail URL is invalid")
        soup = document(self._fetch(result.url, bounds))
        html = str(soup)
        preferred = text(result.code) or text(result.title)
        title = preferred or self._title_from_og(meta(soup, "og:title"))
        if not title or not titles_match(title, preferred or title):
            raise FetchError("huangguodrama detail identity does not match")
        cover = absolute_url(self.base_url, meta(soup, "og:image"))
        match = _LIBRARY_HREF_RE.search(urlsplit(result.url).path)
        drama_id = match.group(1) if match else ""
        if not cover and drama_id:
            cover = f"{self.base_url}/drama-library/covers/{drama_id}.webp"
        plot = text(meta(soup, "og:description"), 12000) or None
        ep_m = re.search(r"共\s*(\d+)\s*集|全\s*(\d+)\s*集", html)
        if ep_m:
            n = int(ep_m.group(1) or ep_m.group(2))
            if n >= 1:
                note = f"全{n}集"
                plot = f"{note}。{plot}" if plot else note
        details = SourceDetails(
            title=title,
            makers=refs("maker", ["黄果短剧"]),
            publishers=refs("publisher", ["黄果短剧"]),
        )
        return metadata_result(
            source_id=self.source_id,
            provider=self.name,
            url=result.url,
            code=title,
            title=title,
            details=details,
            description=plot,
            images=[("cover", cover)] if cover else (),
            extra={"external_id": drama_id} if drama_id else None,
        )

    def _parse_hits(self, html: str) -> list[tuple[str, str]]:
        hits: list[tuple[str, str]] = []
        seen: set[str] = set()
        for match in _RSC_CARD_RE.finditer(html or ""):
            drama_id, title = match.group(1), (match.group(2) or "").strip()
            if drama_id in seen or not title:
                continue
            seen.add(drama_id)
            hits.append((drama_id, title))
        if hits:
            return hits
        soup = document(html)
        for anchor in soup.select('a[href*="/drama-library/"]'):
            href = anchor.get("href") or ""
            match = _LIBRARY_HREF_RE.search(href)
            if match is None:
                continue
            drama_id = match.group(1)
            if drama_id in seen:
                continue
            title = text(anchor.get("aria-label")) or text(anchor.get_text(" ", strip=True))
            if not title:
                continue
            seen.add(drama_id)
            hits.append((drama_id, title))
        return hits

    @staticmethod
    def _title_from_og(og_title: str) -> str:
        title = (og_title or "").strip()
        if not title:
            return ""
        title = re.split(r"[|｜]", title, maxsplit=1)[0].strip()
        title = re.sub(r"[·•].*$", "", title).strip()
        title = re.sub(r"(?:原创|AI\s*短剧.*)$", "", title).strip(" ·•-_")
        return title
