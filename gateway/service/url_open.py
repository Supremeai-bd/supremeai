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
import re
import threading
import time
from typing import Any
from urllib.parse import urlparse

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
    host = host.lower()
    if host in {"localhost", "0.0.0.0"} or host.endswith((".local", ".internal")):
        return True
    if re.fullmatch(r"127\.\d+\.\d+\.\d+|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|169\.254\.\d+\.\d+", host):
        return True
    return bool(re.fullmatch(r"172\.(1[6-9]|2\d|3[01])\.\d+\.\d+", host))


def detect_url_open(messages: list[Any]) -> bool:
    """True when the latest user turn contains a fetchable URL."""
    return extract_url(messages) is not None


def _cache_get(key: str) -> dict[str, Any] | None:
    with _cache_lock:
        hit = _cache.get(key)
        if not hit:
            return None
        stored_at, value = hit
        if time.time() - stored_at > CACHE_TTL_SECONDS:
            _cache.pop(key, None)
            return None
        return value


def _cache_put(key: str, value: dict[str, Any] | None) -> None:
    with _cache_lock:
        if len(_cache) >= CACHE_MAX_ENTRIES:
            oldest = min(_cache, key=lambda k: _cache[k][0])
            _cache.pop(oldest, None)
        _cache[key] = (time.time(), value)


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
