"""Bounded download of a publicly routed resource in an existing app session."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urldefrag, urljoin, urlsplit

from .http_client import FetchError, _url_origin
from .network_guard import resolve_public_addresses

_REDIRECT_CODES = {301, 302, 303, 307, 308}
_COOKIE_NAME = re.compile(r"[!#$%&'*+\-.^_\x60|~0-9A-Za-z]+")


class AttachmentTransportError(FetchError):
    """Do not include request URLs, proxy URLs or session credentials."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        super().__init__(kind)


@dataclass(frozen=True)
class AttachmentResponse:
    body: bytes
    status: int
    url: str


def _cookie_jar(requests, browser_cookies: list[dict], hostname: str):
    jar = requests.Cookies()
    for cookie in browser_cookies:
        if cookie.get("partitionKey"):
            continue
        name, value = cookie.get("name"), cookie.get("value")
        if not isinstance(name, str) or not _COOKIE_NAME.fullmatch(name) or not isinstance(value, str):
            continue
        if any(ord(char) < 32 or ord(char) >= 127 or char == ";" for char in value):
            continue
        # Browser has already selected the cookies for the two same-origin URLs.
        # Scope this short-lived copy even more tightly to the one allowed host.
        path = str(cookie.get("path") or "/")
        if path.startswith("/") and not any(ord(char) < 32 for char in path):
            jar.set(name, value, domain=hostname, path=path, secure=bool(cookie.get("secure")))
    return jar


def _request_failure(exc: Exception, deadline: float) -> AttachmentTransportError:
    try:
        code = int(getattr(exc, "code", 0))
    except (TypeError, ValueError):
        code = 0
    if code == 28 or isinstance(exc, TimeoutError) or time.monotonic() >= deadline:
        return AttachmentTransportError("timeout")
    if code in {5, 97}:
        return AttachmentTransportError("proxy")
    if code == 6:
        return AttachmentTransportError("dns")
    if code in {35, 51, 58, 60, 77, 83, 90, 91}:
        return AttachmentTransportError("tls")
    return AttachmentTransportError("network")


def fetch_attachment(
    url: str,
    *,
    origin: str,
    referer: str,
    deadline: float,
    max_bytes: int,
    browser_cookies: list[dict],
    user_agent: str,
    proxy: str | None,
    check_gate: Callable[[str], None],
) -> AttachmentResponse:
    """Use one normal GET per allowed hop, no automatic retries or added auth."""
    from curl_cffi import CurlOpt, requests

    expected = _url_origin(origin)
    if _url_origin(url) != expected or _url_origin(referer) != expected:
        raise AttachmentTransportError("cross_origin")
    check_gate(url)
    addresses = resolve_public_addresses(expected[1], expected[2])
    if not addresses:
        raise AttachmentTransportError("dns")
    address = addresses[0]
    pinned = f"[{address}]" if ":" in address else address
    headers = {"Accept": "application/x-bittorrent, application/octet-stream, */*", "Referer": referer}
    if re.fullmatch(r"[\x20-\x7e]{1,512}", user_agent):
        headers["User-Agent"] = user_agent

    visited = set()
    with requests.Session(
        cookies=_cookie_jar(requests, browser_cookies, expected[1]),
        curl_options={CurlOpt.RESOLVE: [f"{expected[1]}:{expected[2]}:{pinned}"]},
        trust_env=False,
    ) as session:
        for _ in range(4):
            url = urldefrag(url)[0]
            try:
                target_origin = _url_origin(url)
            except FetchError:
                raise AttachmentTransportError("redirect") from None
            if target_origin != expected:
                raise AttachmentTransportError("cross_origin")
            if url in visited:
                raise AttachmentTransportError("redirect")
            visited.add(url)
            check_gate(url)  # Don't navigate to login or credit/payment confirmations.
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AttachmentTransportError("timeout")
            try:
                response = session.request(
                    "GET", url, headers=headers, proxy=proxy,
                    timeout=remaining, allow_redirects=False, stream=True,
                )
            except Exception as exc:
                raise _request_failure(exc, deadline) from None
            try:
                status = response.status_code
                if status in _REDIRECT_CODES:
                    location = (response.headers.get("location") or "").strip()
                    if not location or re.search(r"[\r\n\x00\\]", location):
                        raise AttachmentTransportError("redirect")
                    # The next iteration validates the target before making any request.
                    url = urljoin(url, location)
                    continue
                limit = max_bytes if status == 200 else 64 * 1024
                length = response.headers.get("content-length", "")
                if status == 200 and re.fullmatch("[0-9]{1,20}", length) and int(length) > limit:
                    raise AttachmentTransportError("size")
                body = bytearray()
                try:
                    for data in response.iter_content(chunk_size=16 * 1024):
                        if time.monotonic() >= deadline:
                            raise AttachmentTransportError("timeout")
                        if len(body) + len(data) > limit:
                            if status == 200:
                                raise AttachmentTransportError("size")
                            body.extend(data[:limit - len(body)])
                            break
                        body.extend(data)
                except AttachmentTransportError:
                    raise
                except Exception as exc:
                    raise _request_failure(exc, deadline) from None
                return AttachmentResponse(bytes(body), status, url)
            finally:
                response.close()
    raise AttachmentTransportError("redirect")
