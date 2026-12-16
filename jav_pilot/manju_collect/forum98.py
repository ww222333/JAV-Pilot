"""98堂 collection uses normal Discuz threads and first posts only."""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from decimal import Decimal
from dataclasses import dataclass
from urllib.parse import SplitResult, parse_qs, urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup, Tag

from ..torrent.magnet import parse_magnet_text

ORIGIN = "https://ianx.t5zcq.com"
BOARDS = {"cn-original": 2, "asia-uncensored": 36}
TYPES = {"cn-original": "domestic", "asia-uncensored": "jav"}
IMAGE_HOST = "tu.jhdnsd1.courses"


_FORUM_PATH = re.compile(r"/forum-([1-9][0-9]{0,8})-([1-9][0-9]{0,8})[.]html")
_THREAD_PATH = re.compile(r"/thread-([1-9][0-9]{0,15})-[0-9]{1,9}-[0-9]{1,9}[.]html")
_BOARD_ID = re.compile(r"[1-9][0-9]{0,8}")
_THREAD_ID = re.compile(r"[1-9][0-9]{0,15}")
_CHANNELS = {fid: channel for channel, fid in BOARDS.items()}


def _split_link(href: str) -> SplitResult | None:
    if not isinstance(href, str) or not href or len(href) > 4096 or re.search(r"[\\\x00-\x1f\x7f]", href):
        return None
    try:
        return urlsplit(urljoin(ORIGIN, href))
    except ValueError:
        return None


def _same_site(link: SplitResult) -> bool:
    try:
        return (
            link.scheme == "https" and link.hostname == urlsplit(ORIGIN).hostname
            and link.port in {None, 443} and link.username is None and link.password is None
        )
    except ValueError:
        return False


def _query(link: SplitResult) -> dict[str, list[str]]:
    try:
        return parse_qs(link.query, keep_blank_values=True, max_num_fields=32)
    except ValueError:
        return {}


def _board_link(link: SplitResult) -> tuple[int, int] | None:
    if not _same_site(link):
        return None
    pretty = _FORUM_PATH.fullmatch(link.path)
    if pretty:
        return int(pretty[1]), int(pretty[2])
    if link.path != "/forum.php":
        return None
    query = _query(link)
    fids, pages = query.get("fid", []), query.get("page", ["1"])
    if query.get("mod") == ["forumdisplay"] and len(fids) == len(pages) == 1:
        if _BOARD_ID.fullmatch(fids[0]) and _BOARD_ID.fullmatch(pages[0]):
            return int(fids[0]), int(pages[0])
    return None


def forum_thread_id(href: str) -> str | None:
    link = _split_link(href)
    if not link or not _same_site(link):
        return None
    pretty = _THREAD_PATH.fullmatch(link.path)
    if pretty:
        return pretty[1]
    if link.path == "/forum.php":
        query = _query(link)
        tids = query.get("tid", [])
        if query.get("mod") == ["viewthread"] and len(tids) == 1 and _THREAD_ID.fullmatch(tids[0]):
            return tids[0]
    return None


def search_board_channel(hrefs: list[str]) -> str | None:
    """Use the leaf board link, including a recognizable but invalid or foreign one."""
    for href in reversed(hrefs):
        link = _split_link(href)
        if not link:
            continue
        board_like = link.path.startswith("/forum-") or (
            link.path == "/forum.php" and "forumdisplay" in _query(link).get("mod", [])
        )
        if board_like:
            board = _board_link(link)
            return _CHANNELS.get(board[0]) if board else None
    return None


def _thread_board(soup: BeautifulSoup) -> str | None:
    nav = soup.select_one("#pt .z") or soup.select_one("#pt")
    if not nav:
        return None
    for anchor in reversed(nav.select("a[href]")):
        href = anchor["href"]
        if href.strip() in {"", "#"} or forum_thread_id(href):
            continue
        # The crumb immediately before the thread must name the board.
        # Don't accept a supported parent above an unknown or unsupported leaf.
        link = _split_link(href)
        board = _board_link(link) if link else None
        return _CHANNELS.get(board[0]) if board else None
    return None


def thread_url(tid: str) -> str:
    if not _THREAD_ID.fullmatch(tid):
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
        if not link or forum_thread_id(link["href"]) != tid:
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
    target = _split_link(next_link["href"]) if next_link else None
    board_page = _board_link(target) if target else None
    return {"items": items, "next_page": board_page[1] if board_page and board_page[0] == fid else None}


def extract_magnets(text: str) -> list[str]:
    # Discuz may repeat the same hash in a link, its label and a code block.
    unique = {}
    for magnet in parse_magnet_text(re.sub(r"[，。；、）】]", " ", text)):
        unique.setdefault(magnet.info_hash, magnet.uri)
    return list(unique.values())


@dataclass(frozen=True)
class TorrentAttachment:
    url: str
    filename: str


def torrent_attachments(html: str) -> tuple[TorrentAttachment, ...]:
    """Only follow Discuz links from the first post, including its attachment panel."""
    soup = BeautifulSoup(html, "html.parser")
    post = soup.select_one('td[id^="postmessage_"]')
    if not post or not soup.select_one("#thread_subject"):
        raise ValueError("98堂无法读取首帖，请检查登录状态和访问权限")
    if _thread_board(soup) is None:
        raise ValueError("无法确认98堂帖子在已支持的版块")
    return _post_attachments(post)


def _post_attachments(post: Tag) -> tuple[TorrentAttachment, ...]:
    wrapper = post.find_parent(id=re.compile(r"^post_[0-9]+$"))
    links: dict[str, TorrentAttachment] = {}
    for node in post.find_all_next(["a", "td", "div"]):
        node_id = node.get("id", "")
        if node_id.startswith("postmessage_") or re.fullmatch(r"post_[0-9]+", node_id):
            break
        if wrapper and not any(p is wrapper for p in node.parents):
            break
        if node.name != "a" or not node.has_attr("href") or node.find_parent(class_="quote"):
            continue
        filename = node.get_text().strip()
        if not filename.lower().endswith(".torrent"):
            continue
        try:
            url = urlsplit(urljoin(ORIGIN, node["href"]))
            params = parse_qs(url.query, keep_blank_values=True, max_num_fields=8)
        except ValueError:
            continue
        aids = params.get("aid", [])
        if (url.scheme != "https" or url.netloc != urlsplit(ORIGIN).netloc
                or url.path != "/forum.php" or params.get("mod") != ["attachment"]
                or len(aids) != 1 or not re.fullmatch(r"[a-zA-Z0-9_+/=-]{1,1024}", aids[0])):
            continue
        # Never forward arbitrary parameters, fragments or external destinations.
        link = ORIGIN + "/forum.php?" + urlencode({"mod": "attachment", "aid": aids[0]})
        links.setdefault(link, TorrentAttachment(url=link, filename=filename))
        if len(links) >= 8:
            break
    return tuple(links.values())


_POST_SIZE_RE = re.compile(
    r"(?:^|\n|(?=[【\[]))[ \t]*(?:[【\[]\s*)?(?:影片|视频|視頻|文件|檔案)\s*(?:容量|大小)"
    r"\s*(?:[】\]])?\s*:\s*([0-9]{1,7}(?:[.,][0-9]{1,3})?)"
    r"\s*([GMT](?:I?B)?)(?=\s*(?:$|\n|[【\[]))",
    re.I,
)


def _post_size_bytes(text: str) -> int | None:
    sizes = set()
    normalized = unicodedata.normalize("NFKC", text)
    for amount, unit in _POST_SIZE_RE.findall(normalized):
        power = {"M": 2, "G": 3, "T": 4}[unit.upper()[0]]
        size = int(Decimal(amount.replace(",", ".")) * 1024 ** power)
        if 0 < size <= 10**16:
            sizes.add(size)
    return next(iter(sizes)) if len(sizes) == 1 else None


def safe_attachment_label(value: object) -> str:
    name = value.strip() if isinstance(value, str) else ""
    stem = name[:-8].strip()
    if not name.lower().endswith(".torrent") or not stem:
        return ""
    if re.fullmatch(r"[0-9a-f]{40}|[a-z2-7]{32}", stem, flags=re.I):
        return ""
    if any(char in r'/\:*?"<>|%' or unicodedata.category(char).startswith("C") for char in name):
        return ""
    return name if len(name.encode("utf-8")) <= 255 else ""


def _normalized_name(value: str) -> str:
    normal = unicodedata.normalize("NFKC", value).strip().casefold()
    if normal.endswith(".torrent"):
        normal = normal[:-8]
    return " ".join(normal.split())


def torrent_display_metadata(
    magnets: list[str],
    attachments: tuple[TorrentAttachment, ...],
    body: str,
) -> dict[str, dict]:
    """Associate display-only post metadata without requesting any attachments."""
    by_hash = {}
    for magnet in parse_magnet_text(" ".join(value for value in magnets if isinstance(value, str))):
        by_hash.setdefault(magnet.info_hash, magnet)
    if not by_hash:
        return {}
    labels = [safe_attachment_label(item.filename) for item in attachments]
    size = _post_size_bytes(body) if len(by_hash) == 1 and len(attachments) <= 1 else None
    by_name = {}
    for name in filter(None, labels):
        by_name.setdefault(_normalized_name(name), []).append(name)
    names = Counter(_normalized_name(item.display_name or "") for item in by_hash.values())
    output = {}
    for info_hash, item in by_hash.items():
        values = {}
        if len(by_hash) == 1 and len(attachments) == 1 and labels[0]:
            values["attachment_name"] = labels[0]
        else:
            key = _normalized_name(item.display_name or "")
            candidates = by_name.get(key, [])
            if key and names[key] == 1 and len(candidates) == 1:
                values["attachment_name"] = candidates[0]
        if size and not (item.exact_length and item.exact_length > 0):
            values["post_size_bytes"] = size
        if values:
            output[info_hash] = values
    return output


def attachment_for_hash(html: str, info_hash: str) -> TorrentAttachment:
    """Identify one download before making a request that could count as a download."""
    links = torrent_attachments(html)
    if not links:
        raise ValueError("98堂首帖未显示可用的 .torrent 附件")
    if len(links) == 1:
        return links[0]
    soup = BeautifulSoup(html, "html.parser")
    post = soup.select_one('td[id^="postmessage_"]')
    assert post is not None  # torrent_attachments() already required the first post.
    body, magnets = _post_magnets(post)
    label = torrent_display_metadata(magnets, links, body).get(info_hash, {}).get("attachment_name")
    if label:
        matches = [link for link in links if link.filename == label]
        if len(matches) == 1:
            return matches[0]
    raise ValueError("98堂首帖有多个附件，无法确认所选种子对应哪一个；请在原帖手动选择")


def _post_magnets(post: Tag) -> tuple[str, list[str]]:
    for node in post.select("script, style, .quote, .pstatus, .aimg_tip"):
        node.decompose()
    links = []
    # A visible copy control can keep its original URI out of the text node.
    # Only use explicit first-post magnet fields, not scripts or quoted replies.
    for selector, attribute in (("[data-clipboard-text]", "data-clipboard-text"), ("a[href]", "href")):
        for node in post.select(selector):
            value = str(node[attribute]).strip()
            if value.casefold().startswith("magnet:?"):
                links.append(value)
    body = post.get_text("\n", strip=True)
    return body, extract_magnets("\n".join([*links, body]))


def parse_detail(html: str, channel: str | None = None) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    title = soup.select_one("#thread_subject")
    post = soup.select_one('td[id^="postmessage_"]')
    if not title or not post:
        raise ValueError("98堂无法读取首帖，请检查帖子权限或访问验证")
    actual_channel = _thread_board(soup)
    if actual_channel is None:
        raise ValueError("无法确认98堂帖子在已支持的版块")
    if channel is not None and actual_channel != channel:
        raise ValueError("98堂帖子已移动到其他版块")
    body, magnets = _post_magnets(post)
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
        "forum_torrent_meta": torrent_display_metadata(magnets, _post_attachments(post), body),
        "cover_url": images[0] if images else "",
        "images": images[:40],
    }
