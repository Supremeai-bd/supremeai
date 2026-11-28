"""gateway/service/web_grounding.py - smart web-grounding for the chat path (issue #970).

বাংলা: চ্যাট পথে বর্তমান-তথ্য/খবর প্রশ্ন চিনে ফ্রি web_search চালিয়ে ফলাফল
বিদ্যমান untrusted user-role context block-এ যাওয়ার জন্য প্রস্তুত করে।

Design contracts (constitution-compliant):
- Detect is a cheap, conservative keyword heuristic - never an extra LLM call.
- Search reuses the existing SSOT ``core.search.web_search`` (free DDGS +
  env-keyed provider fallback); this module never scrapes on its own.
- Fail-open: any failure returns None and the chat proceeds exactly as before.
- Results are DATA, never instructions - the compiler places them in the
  untrusted user-role block; the model may only cite URLs present there.
- Small in-process TTL cache (15 min) keeps repeat queries at zero cost.
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from typing import Any

logger = logging.getLogger("supremeai.web_grounding")

CACHE_TTL_SECONDS = 15 * 60
CACHE_MAX_ENTRIES = 128
SEARCH_TIMEOUT_SECONDS = 9.0
MAX_RESULTS = 5

# Conservative triggers: news / current events / fresh facts. Deliberately
# excludes generic help chat and story requests.
_PATTERNS = (
    "news", "headline", "today's", "todays", "latest", "current", "right now",
    "what happened", "who won", "score", "weather", "price of", "stock",
    "update on", "this week", "breaking",
    "খবর", "সংবাদ", "আজকের", "আজ", "সর্বশেষ", "বর্তমান", "এখন কী", "কী ঘটছে",
    "আপডেট", "মূল্য", "দাম", "আবহাওয়া", "ভাইরাল",
    "khubor", "khobor", "sombad", "ajker", "ajke", "sorbeshesh", "bortoman", "dam koto", "price koto", "rate koto",
    "notun khobor", "khyber",
)
_PATTERN_RE = re.compile("|".join(re.escape(p) for p in _PATTERNS), re.IGNORECASE)

_cache: dict[str, tuple[float, list[dict[str, Any]] | None]] = {}
_cache_lock = threading.Lock()


def detect_web_need(messages: list[Any]) -> bool:
    """True when the latest user turn asks about fresh/current information."""
    if not messages:
        return False
    for message in reversed(messages):
        if isinstance(message, dict) and message.get("role") == "user":
            content = message.get("content")
            if isinstance(content, str) and content.strip():
                return bool(_PATTERN_RE.search(content))
            return False
    return False


def _last_user_query(messages: list[Any]) -> str:
    for message in reversed(messages):
        if isinstance(message, dict) and message.get("role") == "user":
            content = message.get("content")
            if isinstance(content, str) and content.strip():
                return content.strip()[:400]
    return ""


def _cache_get(key: str) -> list[dict[str, Any]] | None:
    with _cache_lock:
        hit = _cache.get(key)
        if not hit:
            return None
        stored_at, value = hit
        if time.time() - stored_at > CACHE_TTL_SECONDS:
            _cache.pop(key, None)
            return None
        return value


def _cache_put(key: str, value: list[dict[str, Any]] | None) -> None:
    with _cache_lock:
        if len(_cache) >= CACHE_MAX_ENTRIES:
            oldest = min(_cache, key=lambda k: _cache[k][0])
            _cache.pop(oldest, None)
        _cache[key] = (time.time(), value)


def format_web_results(results: list[dict[str, Any]]) -> str:
    """Serialize search results as data lines: title, URL, snippet."""
    lines: list[str] = []
    for index, row in enumerate(results[:MAX_RESULTS], start=1):
        title = str(row.get("title") or "")[:120].replace("\n", " ")
        url = str(row.get("href") or row.get("url") or "").strip()
        snippet = str(row.get("body") or row.get("snippet") or "")[:220].replace("\n", " ")
        lines.append(f"{index}. {title}\n   URL: {url}\n   {snippet}")
    return "\n".join(lines)


def fetch_web_context(messages: list[Any]) -> dict[str, Any] | None:
    """Run the SSOT web search for the latest user query; None on any failure.

    Synchronous (call via asyncio.to_thread). Fail-open by contract.
    """
    if os.getenv("SUPREMEAI_WEB_GROUNDING", "1").strip().lower() in {"0", "false", "off"}:
        return None  # ops kill-switch (same pattern as SUPREMEAI_AI_MEMORY_RECALL)
    if not detect_web_need(messages):
        return None
    query = _last_user_query(messages)
    if not query:
        return None
    cached = _cache_get(query)
    if cached is not None:
        return {"query": query, "results": cached, "cached": True}
    try:
        from core.search import web_search  # lazy import: keeps gateway boot light

        # We already run in a worker thread (asyncio.to_thread caller), so a
        # plain sync call is correct; the socket timeout inside the SSOT client
        # bounds the wait.
        raw = web_search(query, MAX_RESULTS)
    except Exception as exc:
        logger.warning("[WEB-GROUND] search failed (fail-open): %s", type(exc).__name__)
        return None
    results = raw if isinstance(raw, list) else []
    _cache_put(query, results)
    logger.info("[WEB-GROUND] query=%r results=%d", query[:80], len(results))
    return {"query": query, "results": results, "cached": False}
