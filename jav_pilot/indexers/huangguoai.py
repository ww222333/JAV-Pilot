"""Huangguo AI short-drama metadata (huangguoai.com)."""

from __future__ import annotations

import json
import re
from urllib.parse import quote, urlsplit

from jav_pilot.core.models import SearchBounds, SearchResult, SourceDetails
from jav_pilot.net.http_client import FetchError

from .manju_common import pick_exact_title, pick_manju_cover, query_titles, titles_match
from .metadata_catalog import (
    MetadataCatalogIndexer,
    metadata_result,
    refs,
    release_date,
    text,
)


class HuangguoaiIndexer(MetadataCatalogIndexer):
    name = "huangguoai"
    default_url = "https://huangguoai.com"

    def detail_url_allowed(self, url: str) -> bool:
        return self.request_url_allowed(url) and bool(
            re.fullmatch(r"/video/\d+/?", urlsplit(url).path)
        )

    def search(self, query: str, bounds: SearchBounds) -> tuple[SearchResult, ...]:
        query, bounds = self._query(query, bounds)
        titles = query_titles(query)
        if not titles:
            return ()
        hang = query
        for term in titles:
            payload = self._json(f"{self.base_url}/api/search?q={quote(term)}", bounds)
            if not payload or payload.get("status") != 1:
                continue
            data = payload.get("data")
            items = data.get("items") if isinstance(data, dict) else None
            if not isinstance(items, list):
                continue
            rows = [item for item in items if isinstance(item, dict)]
            hit = pick_exact_title(
                rows, hang, title_of=lambda item: str(item.get("title") or "")
            )
            if hit is None:
                continue
            try:
                site_id = int(hit["id"])
            except (KeyError, TypeError, ValueError):
                continue
            title = text(hit.get("title"))
            if not title:
                continue
            target = f"{self.base_url}/video/{site_id}/"
            cover = pick_manju_cover(
                hit.get("cover"), cdn_hosts=self.image_cdn_hosts
            )
            result = metadata_result(
                source_id=self.source_id,
                provider=self.name,
                url=target,
                code=title,
                title=title,
                resolved=False,
                images=[("cover", cover)] if cover else (),
                extra={"external_id": str(site_id)},
            )
            results = (result,)
            return self.enrich_results(results, bounds) if bounds.fetch_magnets else results
        return ()

    def resolve(self, result: SearchResult, bounds: SearchBounds) -> SearchResult:
        if not result.url or not self.detail_url_allowed(result.url):
            raise FetchError("huangguoai detail URL is invalid")
        match = re.search(r"/video/(\d+)/?", urlsplit(result.url).path)
        if not match:
            raise FetchError("huangguoai detail id is missing")
        payload = self._json(f"{self.base_url}/api/videos/{match.group(1)}", bounds)
        if not payload or payload.get("status") != 1:
            raise FetchError("huangguoai detail payload is invalid")
        detail = payload.get("data")
        if not isinstance(detail, dict):
            raise FetchError("huangguoai detail body is invalid")
        title = text(detail.get("title")) or text(result.title)
        if not title or not titles_match(title, result.code or result.title):
            raise FetchError("huangguoai detail identity does not match")
        actors = []
        for actor in detail.get("actors") or []:
            if isinstance(actor, str) and actor.strip():
                actors.append(actor.strip())
            elif isinstance(actor, dict):
                name = text(actor.get("name"), 200)
                if name:
                    actors.append(name)
        author = detail.get("author") if isinstance(detail.get("author"), dict) else {}
        studio = text(author.get("name"), 200) or "黄果短剧"
        tags = [text(tag, 200) for tag in (detail.get("tags") or []) if text(tag, 200)]
        plot = text(detail.get("description"), 12000) or None
        ep_raw = detail.get("episode_count") or detail.get("total_episodes") or 0
        try:
            episode_count = int(ep_raw)
        except (TypeError, ValueError):
            episode_count = 0
        if episode_count > 0:
            note = f"全{episode_count}集" if detail.get("is_finished") else f"更新至{episode_count}集"
            plot = f"{note}。{plot}" if plot else note
        cover = pick_manju_cover(
            detail.get("cover"),
            result.metadata.get("cover"),
            cdn_hosts=self.image_cdn_hosts,
        )
        details = SourceDetails(
            title=title,
            release_date=release_date(detail.get("created_at")),
            actors=refs("actor", actors),
            makers=refs("maker", [studio]),
            publishers=refs("publisher", ["黄果短剧"]),
            tags=refs("tag", tags),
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
            extra={"external_id": match.group(1)},
        )

    def _json(self, url: str, bounds: SearchBounds) -> dict | None:
        raw = self._fetch(url, bounds)
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            return None
        return data if isinstance(data, dict) else None
