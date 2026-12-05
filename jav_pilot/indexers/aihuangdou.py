"""Aihuangdou short-drama metadata (aihuangdou.com)."""

from __future__ import annotations

import json
import re
from urllib.parse import quote, urlsplit

from jav_pilot.core.models import SearchBounds, SearchResult, SourceDetails
from jav_pilot.net.http_client import FetchError

from .manju_common import (
    absolute_url,
    card_lazy_cover,
    pick_exact_title,
    pick_manju_cover,
    query_titles,
    titles_match,
)
from .metadata_catalog import (
    MetadataCatalogIndexer,
    document,
    meta,
    metadata_result,
    refs,
    release_date,
    text,
)

_DRAMA_HREF_RE = re.compile(r"(?:https?://[^/\"'\s]+)?/drama/(?P<id>\d+)/?", re.I)
_POSTER_LINK_RE = re.compile(r'<a\s+class="poster-link"[^>]*>', re.I)
_EP_COUNT_RE = re.compile(r"共\s*(\d+)\s*集|已更新至\s*(\d+)\s*集")
_SITE_TAG_JUNK = frozenset(
    {"黄豆短剧", "AI短剧", "AI 短剧", "AI漫剧", "AI美女", "短剧在线观看"}
)


class AihuangdouIndexer(MetadataCatalogIndexer):
    name = "aihuangdou"
    default_url = "https://aihuangdou.com"

    def detail_url_allowed(self, url: str) -> bool:
        return self.request_url_allowed(url) and bool(
            _DRAMA_HREF_RE.search(urlsplit(url).path)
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
            drama_id, title, cover = picked
            target = f"{self.base_url}/drama/{drama_id}/"
            result = metadata_result(
                source_id=self.source_id,
                provider=self.name,
                url=target,
                code=title,
                title=title,
                resolved=False,
                images=[("cover", cover)] if cover else (),
                extra={"external_id": drama_id},
            )
            results = (result,)
            return self.enrich_results(results, bounds) if bounds.fetch_magnets else results
        return ()

    def resolve(self, result: SearchResult, bounds: SearchBounds) -> SearchResult:
        if not result.url or not self.detail_url_allowed(result.url):
            raise FetchError("aihuangdou detail URL is invalid")
        html = self._fetch(result.url, bounds)
        soup = document(html)
        preferred = text(result.code) or text(result.title)
        ld = self._ldjson(html)
        heading = soup.select_one("h1")
        title = (
            preferred
            or text(heading.get_text(" ", strip=True) if heading else "")
            or text(ld.get("name"))
            or self._title_from_og(meta(soup, "og:title"))
        )
        if not title or not titles_match(title, preferred or title):
            raise FetchError("aihuangdou detail identity does not match")
        cover = pick_manju_cover(
            result.metadata.get("cover"),
            absolute_url(self.base_url, meta(soup, "og:image")),
            html=html,
            cdn_hosts=self.image_cdn_hosts,
        )
        plot = text(meta(soup, "og:description"), 12000) or text(ld.get("description"), 12000)
        tags = self._tags(html)
        if not tags and isinstance(ld.get("genre"), list):
            tags = [str(item) for item in ld["genre"] if str(item).strip()]
        release = text(ld.get("release"))
        episode_count = ld.get("episode_count")
        if not isinstance(episode_count, int):
            ep_m = _EP_COUNT_RE.search(html or "")
            episode_count = int(ep_m.group(1) or ep_m.group(2)) if ep_m else 0
        if isinstance(episode_count, int) and episode_count >= 1:
            note = f"全{episode_count}集"
            plot = f"{note}。{plot}" if plot else note
        match = _DRAMA_HREF_RE.search(urlsplit(result.url).path)
        drama_id = match.group("id") if match else ""
        details = SourceDetails(
            title=title,
            release_date=release_date(release),
            makers=refs("maker", ["黄豆短剧"]),
            publishers=refs("publisher", ["黄豆短剧"]),
            tags=refs("tag", tags),
        )
        return metadata_result(
            source_id=self.source_id,
            provider=self.name,
            url=result.url,
            code=title,
            title=title,
            details=details,
            description=plot or None,
            images=[("cover", cover)] if cover else (),
            extra={"external_id": drama_id} if drama_id else None,
        )

    def _parse_hits(self, html: str) -> list[tuple[str, str, str]]:
        hits: list[tuple[str, str, str]] = []
        seen: set[str] = set()
        for match in _POSTER_LINK_RE.finditer(html or ""):
            tag = match.group(0)
            href_m = re.search(r'href="([^"]+)"', tag)
            if href_m is None:
                continue
            drama = _DRAMA_HREF_RE.search(href_m.group(1))
            if drama is None:
                continue
            drama_id = drama.group("id")
            if drama_id in seen:
                continue
            body = (html or "")[match.end() : match.end() + 1200]
            name_m = re.search(r'data-track-item-name="([^"]*)"', tag)
            title = name_m.group(1).strip() if name_m else ""
            if not title:
                h3 = re.search(r"<h3[^>]*>([^<]+)</h3>", body)
                title = h3.group(1).strip() if h3 else ""
            if not title:
                continue
            seen.add(drama_id)
            hits.append((drama_id, title, card_lazy_cover(body)))
        if hits:
            return hits
        for match in re.finditer(r'<a[^>]+href="([^"]*/drama/\d+/?)"[^>]*>', html or ""):
            drama = _DRAMA_HREF_RE.search(match.group(1))
            if drama is None:
                continue
            drama_id = drama.group("id")
            if drama_id in seen:
                continue
            body = (html or "")[match.end() : match.end() + 800]
            h3 = re.search(r"<h3[^>]*>([^<]+)</h3>", body)
            title = h3.group(1).strip() if h3 else ""
            if not title:
                continue
            seen.add(drama_id)
            hits.append((drama_id, title, card_lazy_cover(body)))
        return hits

    @staticmethod
    def _title_from_og(og_title: str) -> str:
        title = (og_title or "").strip()
        if not title:
            return ""
        title = re.split(r"[|｜_]", title, maxsplit=1)[0].strip()
        title = re.sub(r"全集在线观看.*$", "", title).strip()
        return title.strip(" ·•-_")

    @staticmethod
    def _tags(html: str) -> list[str]:
        tags = re.findall(r'href="[^"]*/tag/[^"]+"[^>]*>([^<]+)', html or "")
        out: list[str] = []
        seen: set[str] = set()
        for tag in tags:
            name = tag.strip()
            if not name or name in seen or name in _SITE_TAG_JUNK:
                continue
            seen.add(name)
            out.append(name)
        return out

    @staticmethod
    def _ldjson(html: str) -> dict[str, object]:
        out: dict[str, object] = {}
        for raw in re.findall(
            r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>',
            html or "",
            re.S,
        ):
            try:
                data = json.loads(raw)
            except (TypeError, ValueError):
                continue
            graph = data.get("@graph") if isinstance(data, dict) else None
            nodes = graph if isinstance(graph, list) else ([data] if isinstance(data, dict) else [])
            for node in nodes:
                if not isinstance(node, dict):
                    continue
                if node.get("@type") not in {"CreativeWorkSeries", "TVSeries"}:
                    continue
                name = node.get("name")
                if isinstance(name, str) and name.strip():
                    out["name"] = name.strip()
                desc = node.get("description")
                if isinstance(desc, str) and desc.strip():
                    out["description"] = desc.strip()
                genre = node.get("genre")
                if isinstance(genre, list):
                    out["genre"] = [str(item).strip() for item in genre if str(item).strip()]
                elif isinstance(genre, str) and genre.strip():
                    out["genre"] = [genre.strip()]
                pub = node.get("datePublished")
                if isinstance(pub, str) and re.match(r"\d{4}-\d{2}-\d{2}", pub):
                    out["release"] = pub[:10]
                epc = node.get("numberOfEpisodes")
                if isinstance(epc, int) and epc >= 1:
                    out["episode_count"] = epc
                elif isinstance(epc, str) and epc.strip().isdigit():
                    out["episode_count"] = int(epc.strip())
                break
        return out
