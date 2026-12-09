"""gateway/service/web_grounding.py - smart web-grounding for the chat path (issue #970).

বাংলা: চ্যাট পথে তথ্য-প্রশ্ন (সাম্প্রতিক/খবর + সাধারণ জ্ঞান) চিনে ফ্রি
web_search চালিয়ে ফলাফল untrusted user-role context block-এ যাওয়ার জন্য
প্রস্তুত করে। শূন্য রক্ষণাবেক্ষণ খরচ: কোনো বিশাল ডেটাবেস নয় — লাইভ সংগ্রহ।

Source routing (#teach — কোন সোর্স থেকে কী আনবে):
- fresh   → web_search (news/price/weather/current events)
- factual → web_search + প্রয়োজনে open_url (সাধারণ জ্ঞান — ChatGPT/Google এর
  মতো যেকোনো প্রাপ্য তথ্য)
- webhook → env-নির্ধারিত answer webhook (অভ্যন্তরীণ/ব্যবসায়িক তথ্য) —
  SSRF-সুরক্ষিত url_open পুনঃব্যবহার, fail-open; শুধু ফল শূন্য বা সার্চ
  ব্যর্থ হলে চেষ্টা হয়।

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
from typing import Any

try:
    from gateway.service.ttl_cache import cache_get, cache_put
except ImportError:  # pragma: no cover - legacy flat-layout identity
    from service.ttl_cache import cache_get, cache_put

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

# #teach (ধাপ ২ — সোর্স-রুটিং): সাধারণ জ্ঞান-প্রশ্ন (ChatGPT/Google-এর মতো
# "সবকিছু জানে") — interrogatives + ব্যাখ্যা/সংজ্ঞা-ক্রিয়া, বাংলা/বাংলিশসহ।
_FACTUAL_PATTERNS = (
    "who ", "what ", "why ", "how ", "when ", "where ", "which ",
    "who's", "what's", "why's", "how's",
    "explain", "describe", "define", "meaning", "meaning of",
    "tell me about", "tell me who", "tell me what", "tell me why", "tell me how",
    "history of", "biography", "compare", "difference between", " vs ", "versus",
    "about ", "facts about", "information about",
    "মানে কী", "পার্থক্য", "ব্যাখ্যা", "সম্পর্কে", "কী হয়", "কী জানো",
    "কেন হয়", "কোনটি", "কাকে",
)
_FACTUAL_RE = re.compile("|".join(re.escape(p) for p in _FACTUAL_PATTERNS), re.IGNORECASE)
# ছোট টোকেন: শব্দ-সীমা সহ (kind/king এর "ki" মিলবে না); "X ki?" ফর্মের জন্য।
_FACTUAL_SHORT_RE = re.compile(
    r"\b(ki|ke|koi|keno|kivabe|kothay|kobe|kemon|artho|byakhya|itihas|tothyo|jankari)\b",
    re.IGNORECASE,
)
# বাংলা টোকেন: সাবস্ট্রিং মিল ("কী?" ফর্মসহ)।
_FACTUAL_BN_RE = re.compile(
    r"(কী|কেন|কীভাবে|কে |কোথায়|কবে|কারা|অর্থ|ইতিহাস|তথ্য|জানকারি|ব্যাখ্যা)"
)

# Greeting/casual chat — short messages matching these never need the web
# (the old contract: "deliberately excludes generic help chat"). শুধু
# পূর্ণ-বাক্য-বাগান — bare "khobor" নয় (যাতে "ajker khobor" সার্চ পায়)।
_GREETING_ONLY_RE = re.compile(
    r"(ki khobor|khobor ki obostha|ki obostha|ki chalche|kemon (acho|aso)|"
    r"valo (acho|asi)|bhalo acho|how are you|what'?s up|whats up|hello|hey|"
    r"thanks|thank you|ধন্যবাদ|কেমন আছ|কি খবর|কি অবস্থা|ভালো আছ)",
    re.IGNORECASE,
)

# Creative/story requests stay offline (never a search trigger).
_CREATIVE_RE = re.compile(
    r"(story|golpo|poem|kobita|lyrics|song|joke|haiku|caption|"
    r"গল্প|কবিতা|গান|ছড়া)",
    re.IGNORECASE,
)

# সোর্স-রুটিং টেবিল (#teach SSOT): কোন ধরনের প্রশ্ন → কোন সোর্স।
SOURCE_ROUTING_TABLE: dict[str, dict[str, Any]] = {
    "fresh": {
        "sources": ["web_search"],
        "note": "current events/prices/weather — live search now; cite the returned URLs only",
    },
    "factual": {
        "sources": ["web_search", "open_url"],
        "note": "general knowledge — search first; open the best result page when snippets are thin",
    },
    "webhook": {
        "sources": ["answer_webhook"],
        "note": "internal/business data — env-configured answer webhook (SSRF-safe, fail-open)",
    },
}


def classify_query(text: str) -> str | None:
    """Query class for source routing: 'fresh' | 'factual' | None (no web)."""
    t = (text or "").strip().lower()
    if not t:
        return None
    # বাদ-দাওয়া আগে: greeting/casual + সৃজনশীল অনুরোধ। greeting idiom সরিয়ে
    # বাকি অংশ প্রায় খালি হলেই শুধু greeting — নাহলে আসল প্রশ্ন আগে।
    if _GREETING_ONLY_RE.search(t):
        remainder = _GREETING_ONLY_RE.sub(" ", t).strip(" ?!,.")
        if len(remainder.split()) <= 2:
            return None
    if _CREATIVE_RE.search(t):
        return None
    if _PATTERN_RE.search(t):
        return "fresh"
    if (
        _FACTUAL_RE.search(t)
        or _FACTUAL_SHORT_RE.search(t)
        or _FACTUAL_BN_RE.search(t)
    ):
        return "factual"
    return None


def route_sources(text: str) -> dict[str, Any]:
    """সোর্স-রুটিং সিদ্ধান্ত (#teach): প্রশ্ন-শ্রেণি → সোর্স-পরিকল্পনা।"""
    query_class = classify_query(text)
    if query_class is None:
        return {"query_class": None, "sources": [], "note": "no web source needed"}
    plan = SOURCE_ROUTING_TABLE[query_class]
    return {"query_class": query_class, "sources": list(plan["sources"]), "note": plan["note"]}

_cache: dict[str, tuple[float, list[dict[str, Any]] | None]] = {}
_cache_lock = threading.Lock()


def detect_web_need(messages: list[Any]) -> bool:
    """True when the latest user turn needs web information (fresh or factual)."""
    if not messages:
        return False
    for message in reversed(messages):
        if isinstance(message, dict) and message.get("role") == "user":
            content = message.get("content")
            if isinstance(content, str) and content.strip():
                return classify_query(content) is not None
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
    return cache_get(_cache, _cache_lock, CACHE_TTL_SECONDS, key)


def _cache_put(key: str, value: list[dict[str, Any]] | None) -> None:
    cache_put(_cache, _cache_lock, CACHE_MAX_ENTRIES, key, value)


def format_web_results(results: list[dict[str, Any]]) -> str:
    """Serialize search results as data lines: title, URL, snippet."""
    lines: list[str] = []
    for index, row in enumerate(results[:MAX_RESULTS], start=1):
        title = str(row.get("title") or "")[:120].replace("\n", " ")
        url = str(row.get("href") or row.get("url") or "").strip()
        snippet = str(row.get("body") or row.get("snippet") or "")[:220].replace("\n", " ")
        lines.append(f"{index}. {title}\n   URL: {url}\n   {snippet}")
    return "\n".join(lines)


def _fetch_webhook_answer(query: str) -> str | None:
    """অভ্যন্তরীণ answer webhook (#teach — fallback সোর্স)।

    env ``SUPREMEAI_ANSWER_WEBHOOK_URL`` সেট থাকলে ``?q=<query>`` সহ GET
    করা হয় — SSRF-সুরক্ষিত ``url_open.fetch_url_context`` পুনঃব্যবহার
    (allowlist + kill-switch + redirect re-validation সবই প্রযোজ্য)।
    Fail-open: যেকোনো সমস্যায় None — চ্যাট আগের মতোই চলে।
    """
    import urllib.parse

    base = os.getenv("SUPREMEAI_ANSWER_WEBHOOK_URL", "").strip()
    if not base:
        return None
    url = f"{base}{'&' if '?' in base else '?'}q={urllib.parse.quote(query[:200])}"
    try:
        try:
            from gateway.service.url_open import fetch_url_context
        except ImportError:  # pragma: no cover - flat layout fallback
            from service.url_open import fetch_url_context  # type: ignore[no-redef]
        outcome = fetch_url_context([{"role": "user", "content": url}])
    except Exception as exc:
        logger.warning("[WEB-GROUND] webhook failed (fail-open): %s", type(exc).__name__)
        return None
    if not outcome:
        return None
    page = outcome.get("page") if isinstance(outcome, dict) else None
    if not isinstance(page, dict) or not page.get("success"):
        return None
    answer = str(page.get("content") or "").strip()
    return answer[:2000] or None


def fetch_web_context(messages: list[Any]) -> dict[str, Any] | None:
    """Run the SSOT web search for the latest user query; None on any failure.

    Synchronous (call via asyncio.to_thread). Fail-open by contract. Returns
    ``query_class`` (source-routing decision) plus an optional ``webhook_answer``
    fallback when the search found nothing and a webhook is configured.
    """
    if os.getenv("SUPREMEAI_WEB_GROUNDING", "1").strip().lower() in {"0", "false", "off"}:
        return None  # ops kill-switch (same pattern as SUPREMEAI_AI_MEMORY_RECALL)
    query = _last_user_query(messages)
    if not query or classify_query(query) is None:
        return None
    query_class = classify_query(query)
    cached = _cache_get(query)
    if cached is not None:
        return {"query": query, "results": cached, "cached": True, "query_class": query_class}
    try:
        from core.search import web_search  # lazy import: keeps gateway boot light

        # We already run in a worker thread (asyncio.to_thread caller), so a
        # plain sync call is correct; the socket timeout inside the SSOT client
        # bounds the wait.
        raw = web_search(query, MAX_RESULTS)
    except Exception as exc:
        logger.warning("[WEB-GROUND] search failed (fail-open): %s", type(exc).__name__)
        # সম্পূর্ণ ব্যর্থতা: webhook না থাকলে ঠিক আগের মতোই None (fail-open)।
        webhook_answer = _fetch_webhook_answer(query)
        if webhook_answer:
            return {
                "query": query,
                "results": [],
                "cached": False,
                "query_class": query_class,
                "webhook_answer": webhook_answer,
            }
        return None
    results = raw if isinstance(raw, list) else []
    _cache_put(query, results)
    logger.info("[WEB-GROUND] query=%r class=%s results=%d", query[:80], query_class, len(results))
    out: dict[str, Any] = {"query": query, "results": results, "cached": False, "query_class": query_class}
    # #teach fallback চেইন (শূন্য খরচ): internet → webhook → মডেল-নিজের জ্ঞান।
    if not results:
        webhook_answer = _fetch_webhook_answer(query)
        if webhook_answer:
            out["webhook_answer"] = webhook_answer
    return out
