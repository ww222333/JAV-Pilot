"""98堂 collection uses normal Discuz threads and first posts only."""
from __future__ import annotations

import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from ..torrent.magnet import parse_magnet_text

ORIGIN = "https://ianx.t5zcq.com"
BOARDS = {"cn-original": 2, "asia-uncensored": 36}
TYPES = {"cn-original": "domestic", "asia-uncensored": "jav"}
IMAGE_HOST = "tu.jhdnsd1.courses"


def thread_url(tid: str) -> str:
    if not re.fullmatch("[0-9]+", tid):
        raise ValueError("98堂帖子编号无效")
    return f"{ORIGIN}/thread-{tid}-1-1.html"


def parse_list(html: str, channel: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    fid = BOARDS[channel]
    board = soup.select_one('input[name="fid"][value]')
    if board and board["value"] != str(fid):
        raise ValueError("98堂返回了其他版块")
    items = []
    for row in soup.select('tbody[id^="normalthread_"]'):
        tid = row["id"].removeprefix("normalthread_")
        link = row.select_one("a.xst[href]")
        if not link or not tid.isdecimal():
            continue
        title = link.get_text(" ", strip=True)
        if not title:
            continue
        views = row.select_one("td.num em")
        tag = row.select_one("th em a")
        items.append({
            "external_id": tid, "title": title, "detail_url": thread_url(tid),
            "views": views.get_text(strip=True) if views else "",
            "tags": [tag.get_text(strip=True)] if tag else [],
        })
    if not items and not soup.select_one("#threadlist"):
        raise ValueError("98堂列表无法读取，请检查站点访问验证或登录状态")
    next_link = soup.select_one(".pg a.nxt[href]")
    next_path = urlsplit(urljoin(ORIGIN, next_link["href"])).path if next_link else ""
    match = re.fullmatch(rf"/forum-{fid}-([0-9]+)[.]html", next_path)
    return {"items": items, "next_page": int(match[1]) if match else None}


def extract_magnets(text: str) -> list[str]:
    # Discuz may repeat the same hash in a link, its label and a code block.
    unique = {}
    for magnet in parse_magnet_text(re.sub(r"[，。；、）】]", " ", text)):
        unique.setdefault(magnet.info_hash, magnet.uri)
    return list(unique.values())


def parse_detail(html: str, channel: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    title = soup.select_one("#thread_subject")
    post = soup.select_one('td[id^="postmessage_"]')
    if not title or not post:
        raise ValueError("98堂无法读取首帖，请检查帖子权限或访问验证")
    boards = [
        match[1] for a in soup.select("#pt a[href]")
        if (match := re.search(r"/?forum-([0-9]+)-[0-9]+[.]html$", a["href"]))
    ]
    if boards and boards[-1] != str(BOARDS[channel]):
        raise ValueError("98堂帖子已移动到其他版块")
    for node in post.select("script, style, .quote, .pstatus, .aimg_tip"):
        node.decompose()
    links = [a["href"] for a in post.select("a[href]") if a["href"].lower().startswith("magnet:?")]
    body = post.get_text("\n", strip=True)
    magnets = extract_magnets("\n".join([*links, body]))
    images = []
    for img in post.select("img"):
        url = str(img.get("file") or img.get("zoomfile") or img.get("src") or "")
        url = urljoin(ORIGIN, url)
        if urlsplit(url).netloc == IMAGE_HOST and url.startswith("https://") and url not in images:
            images.append(url)
    return {
        "title": title.get_text(" ", strip=True),
        "description": body[:8000],
        "magnets": magnets,
        "cover_url": images[0] if images else "",
        "images": images[:40],
    }
