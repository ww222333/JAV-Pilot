"""Per-request proxy selection for manju sites.

Global proxy still comes from env (``JAV_PILOT_PROXY`` / ``HTTPS_PROXY`` / …).
``use_proxy=False`` forces a direct connection for that request.
"""

from __future__ import annotations

from typing import Any
from urllib.request import ProxyHandler


def urllib_proxy_handler(*, use_proxy: bool = True) -> ProxyHandler:
    """urllib opener handler: env proxies when enabled, empty map when disabled."""
    if use_proxy:
        return ProxyHandler()
    return ProxyHandler({})


def curl_session_proxies(*, use_proxy: bool = True) -> dict[str, str] | None:
    """curl_cffi session proxies.

    ``None`` keeps library/env defaults. Empty strings disable proxying.
    """
    if use_proxy:
        return None
    return {"http": "", "https": "", "all": ""}


def apply_curl_proxy(session: Any, *, use_proxy: bool = True) -> Any:
    """Mutate a curl_cffi session so it honors or bypasses the env proxy."""
    proxies = curl_session_proxies(use_proxy=use_proxy)
    if proxies is None:
        return session
    session.proxies = proxies
    # Prefer not re-reading HTTP(S)_PROXY when the site opted out.
    if hasattr(session, "trust_env"):
        session.trust_env = False
    return session


__all__ = [
    "apply_curl_proxy",
    "curl_session_proxies",
    "urllib_proxy_handler",
]
