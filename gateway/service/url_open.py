"""gateway/service/url_open.py - open/preview a user-shared URL in chat (issue #970 follow-up).

বাংলা: ইউজার লিংক দিলে ("open this", "ei site kholo", বা শুধু লিংক পেস্ট),
বিদ্যমান SSRF-protected WebScraper দিয়ে পেজটা ফেচ করে title + readable
excerpt বিদ্যমান untrusted user-role context block-এ পাঠায়।

Contracts (same as web_grounding):
- conservative trigger: an explicit http(s) URL in the last user turn; no URL,
  no fetch (the model asks for the link per the anchor's clarification rules).
- reuse ``core.services.scraper.web_scraper.WebScraper`` - SSRF allowlist,
  redirect re-validation, script/nav stripping, 3k-char text cap. This module
  adds no network code of its own.
- fail-open: any failure returns None and the chat proceeds unchanged.
- page content is DATA in the untrusted block; the compiler adds a fixed
  system rule so the model only describes/cites what is actually there.
- SUPREMEAI_URL_OPEN=0 is the ops kill-switch; small TTL cache (10 min).
"""
from __future__ import annotations

import logging
import os
import ipaddress
import re
import threading
from typing import Any
from urllib.parse import urlparse

try:
    from gateway.service.ttl_cache import cache_get, cache_put
except ImportError:  # pragma: no cover - legacy flat-layout identity
    from service.ttl_cache import cache_get, cache_put

logger = logging.getLogger("supremeai.url_open")

CACHE_TTL_SECONDS = 10 * 60
CACHE_MAX_ENTRIES = 64
MAX_LINKS_IN_BLOCK = 8

_URL_RE = re.compile(r"\bhttps?://[^\s\"'<>)\]]+", re.IGNORECASE)

_cache: dict[str, tuple[float, dict[str, Any] | None]] = {}
_cache_lock = threading.Lock()


def extract_url(messages: list[Any]) -> str | None:
    """First http(s) URL in the latest user turn, or None (also None for
    private/internal literals - the scraper's SSRF layer re-validates anyway,
    but we never treat those as shareable 'open' requests)."""
    if not messages:
        return None
    for message in reversed(messages):
        if isinstance(message, dict) and message.get("role") == "user":
            content = message.get("content")
            if not isinstance(content, str):
                return None
            match = _URL_RE.search(content)
            if not match:
                return None
            url = match.group(0).rstrip(".,;:!?)")
            host = urlparse(url).hostname or ""
            if not host or _looks_internal(host):
                return None
            return url[:2048]
    return None


def _looks_internal(host: str) -> bool:
    """বাংলা মন্তব্য (#2226 A4): canonical contract + stdlib IP classifier।

    আগে ৪টি IPv4 regex ছিল (IPv6/CGNAT/hex-literal বাদ) — এখন
    `network-policy.json`-এর restricted নাম/suffix + `ipaddress` stdlib
    (edge `ipClassifier.ts`-এর আচরণ-সমতুল্য); সংখ্যাময়/hex-দেখা অবৈধ
    IPv4 literal fail-closed।
    """
    from core.plugins.mcp_security import load_network_policy

    policy = load_network_policy()["trustedHost"]
    normalized = host.lower().rstrip(".")
    if normalized in set(policy.get("restrictedNames") or []) or any(
        normalized.endswith(suffix) for suffix in (policy.get("restrictedSuffixes") or [])
    ):
        return True
    try:
        ip = ipaddress.ip_address(normalized.split("%")[0])
        # `not is_global` = অ-পাবলিক (CGNAT 100.64/10 সহ) — edge ipClassifier-এর
        # "private/reserved" আচরণের সমতুল্য অংশ; explicit ফ্ল্যাগগুলো স্পষ্টতার জন্য।
        return bool(
            ip.is_private
            or ip.is_loopback
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_link_local
            or ip.is_unspecified
            or not ip.is_global
        )
    except ValueError:
        pass
    labels = normalized.split(".")
    if 1 <= len(labels) <= 4 and all(
        re.fullmatch(r"(0x[0-9a-f]+|\d+)", label, re.IGNORECASE) for label in labels
    ):
        return True
    return False


def detect_url_open(messages: list[Any]) -> bool:
    """True when the latest user turn contains a fetchable URL."""
    return extract_url(messages) is not None


def _cache_get(key: str) -> dict[str, Any] | None:
    return cache_get(_cache, _cache_lock, CACHE_TTL_SECONDS, key)


def _cache_put(key: str, value: dict[str, Any] | None) -> None:
    cache_put(_cache, _cache_lock, CACHE_MAX_ENTRIES, key, value)


def format_url_content(result: dict[str, Any]) -> str:
    """Serialize the fetched page as data lines for the untrusted block."""
    lines = [
        f"TITLE: {str(result.get('title') or '')[:150]}",
        f"URL: {result.get('url') or ''}",
    ]
    body = str(result.get("content") or "").strip()
    if body:
        lines.append(f"CONTENT: {body[:1600]}")
    links = result.get("links") or []
    if links:
        shown = [str(link) for link in links[:MAX_LINKS_IN_BLOCK] if link]
        if shown:
            lines.append("LINKS ON PAGE: " + ", ".join(shown))
    return "\n".join(lines)


def fetch_url_context(messages: list[Any]) -> dict[str, Any] | None:
    """Fetch the user-shared page via the SSOT scraper; None on any failure.

    Synchronous (caller runs us in a worker thread). Fail-open by contract.
    """
    if os.getenv("SUPREMEAI_URL_OPEN", "1").strip().lower() in {"0", "false", "off"}:
        return None  # ops kill-switch (same pattern as the other grounding switches)
    url = extract_url(messages)
    if not url:
        return None
    cached = _cache_get(url)
    if cached is not None:
        return {"url": url, "page": cached, "cached": True}
    try:
        from core.services.scraper.web_scraper import (
            WebScraper,  # lazy: keep boot light
        )

        result = WebScraper().fetch_page(url)
    except Exception as exc:
        logger.warning("[URL-OPEN] fetch failed (fail-open): %s", type(exc).__name__)
        return None
    if not isinstance(result, dict) or not result.get("success"):
        # Honest blocked/failed shape - still surfaced as data so the model can
        # say "that page could not be opened" instead of guessing.
        logger.info("[URL-OPEN] fetch refused/failed for %s", url[:80])
    _cache_put(url, result if isinstance(result, dict) else None)
    return {"url": url, "page": result if isinstance(result, dict) else None, "cached": False}
