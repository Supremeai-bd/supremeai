"""service/chat_completion.py — the chat-completion engine, extracted from app.py.

Batch 5 of the maintainability plan. ``_execute_chat_completion()`` was 1,018
contiguous lines inside ``gateway/service/app.py`` -- the largest single hotspot
in the repository. Its transitive closure was 37 definitions / 1,556 lines: the
stealth-webhook config, the route-and-timeout budget math, the Bengali fast-lane
preference, the SSE helpers, the safe-stream-error allowlist, the server-side
tool loop and the upstream forwarders.

Why a straight move is safe here, measured rather than assumed:

  * The closure needed **zero** module-level names defined in the rest of
    ``app.py``. Every free name it used that was not part of the closure was an
    import from another module, re-created below. There is no partial-split
    residue and therefore no two-way dependency.
  * The blocks below are the original source slices in their original order, so
    module-level execution order, and hence behaviour, is unchanged.

Two names are deliberately *not* imported eagerly:

  * ``trivial_reply`` is defined in app.py under a two-tier try/except that can
    fall back to ``None``. The engine already imported it locally inside the
    function body; that local import is preserved verbatim, so the fallback
    still applies exactly where it did.
  * ``squad`` is imported from ``.pool``. ``_adaptive_routes`` takes ``squad``
    as a parameter; the module-level import here is only for the default.

``gateway/service/app.py`` re-exports every name from here, so
``gateway.service.app._execute_chat_completion`` still resolves. That matters:
``gateway/tests/test_capability_relay.py`` patches it by that path.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import uuid
from typing import Any, Optional

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from .pool import squad
from .providers.adapters import (
    PROVIDER_CONFIGS,
    forward_chat_completion,
    forward_stealth_webhook,
    has_image_input,
    stream_chat_completion_events,
)
from .attachments import collect_attachments, content_text, inject_image_parts
try:
    from .chat_tool_loop import openai_tool_schemas, should_run_tool_loop
except ImportError:  # pragma: no cover - flat layout fallback
    from service.chat_tool_loop import (  # type: ignore[no-redef]
        openai_tool_schemas,
        should_run_tool_loop,
    )

# ── Fails-soft imports, mirroring app.py's two-tier resolution exactly ───────
# বাংলা: app.py-তে এই মডিউলগুলো try/except দিয়ে আনা হয়, failure-এ None stub।
# এখানেও একই চুক্তি — নাহলে import-time crash হতো যেখানে আগে হতো না।
try:
    from .request_trace import RequestTrace
except (ImportError, ModuleNotFoundError):  # flat-layout imports (service.app)
    try:
        from request_trace import RequestTrace  # type: ignore[no-redef]
    except (ImportError, ModuleNotFoundError):
        RequestTrace = None  # type: ignore[assignment]

try:
    from .branding import build_brand
except ImportError:
    try:
        from gateway.service.branding import build_brand  # type: ignore[no-redef]
    except ImportError:
        build_brand = None  # type: ignore[assignment]

try:
    from .context_compiler import compile_chat_context, resolve_sampling_knobs
    from .web_grounding import fetch_web_context
    from .url_open import fetch_url_context
    from .memory_store import (
        append_canonical_message,
        ingest_consented_personal_memory,
        log_provider_attempt,
    )
    from .response_guard import (
        DEGENERATE_STREAM_TAIL_CHARS,
        is_degenerate_repetition,
        validate_and_sanitize,
    )
    from .storage import add_message
except ImportError:  # pragma: no cover - flat-layout fallback, same as app.py
    from gateway.service.context_compiler import (  # type: ignore[no-redef]
        compile_chat_context,
        resolve_sampling_knobs,
    )
    from gateway.service.web_grounding import fetch_web_context  # type: ignore[no-redef]
    from gateway.service.url_open import fetch_url_context  # type: ignore[no-redef]
    from gateway.service.memory_store import (  # type: ignore[no-redef]
        append_canonical_message,
        ingest_consented_personal_memory,
        log_provider_attempt,
    )
    from gateway.service.response_guard import (  # type: ignore[no-redef]
        DEGENERATE_STREAM_TAIL_CHARS,
        is_degenerate_repetition,
        validate_and_sanitize,
    )
    from gateway.service.storage import add_message  # type: ignore[no-redef]

# বাংলা: trivial_reply app.py-তে try/except দিয়ে আসে; এখানেও একই দুই-ধাপ
# fallback রাখা হলো। মিস হলে NameError হতো — আর সেটা fast-path-এর নিজের
# `except Exception`-এ গিলে যেত, ফলে greeting upstream-এ চলে যেত (নীরব
# রিগ্রেশন)। তাই import টা বাধ্যতামূলক, আর টেস্ট সেটাই পাহারা দেয়।
try:
    from .trivial_input import trivial_reply
except (ImportError, ModuleNotFoundError):  # flat-layout imports
    from trivial_input import trivial_reply  # type: ignore[no-redef]

try:
    from .adaptive_routing import RouteState
except ImportError:  # pragma: no cover - package-relative fallback
    from gateway.service.adaptive_routing import RouteState  # type: ignore[no-redef]

try:
    from .auth_verification import (
        GUEST_RATE_LIMIT_PER_MIN,
        _extract_token,
        _guest_rate_limit,
        _is_guest_cost_guard_signal,
        _verify_client_auth,
    )
except ImportError:  # pragma: no cover
    from gateway.service.auth_verification import (  # type: ignore[no-redef]
        GUEST_RATE_LIMIT_PER_MIN,
        _extract_token,
        _guest_rate_limit,
        _is_guest_cost_guard_signal,
        _verify_client_auth,
    )

logger = logging.getLogger("supremeai.gateway")


# ── Seam resolution: honour patches made on `gateway.service.app` ───────────
# Before the extraction these names and _execute_chat_completion lived in one
# module, so `monkeypatch.setattr(app_module, "_verify_client_auth", ...)` took
# effect on the engine. After the split the engine resolves its own globals, so
# those patches stopped applying -- real production code, silently untestable.
# The suite does this in roughly ten files.
#
# Nothing in the engine reads a seam name directly any more. The moved blocks
# were rewritten in one mechanical way:
#
#     _verify_client_auth      -> _seam('_verify_client_auth')
#     forward_chat_completion  -> _seam('forward_chat_completion')
#
# _seam returns app's attribute when app is already in sys.modules, else this
# module's own value:
#
#   * No import of app at module scope -> no import cycle, so the architecture
#     guardian stays green and known_cycles does not grow.
#   * At request time app is always loaded (the routes live there), so patches
#     on app are honoured -- the historical contract is preserved exactly.
#   * Loaded standalone (a unit test importing this module directly), each name
#     falls back to this module's own binding and still works.
import sys as _sys

# app.py loads under two names here: `gateway.service.app` (package import) and
# `service.app` (flat layout, when gateway/service is on sys.path -- that is how
# several test modules import it). Those are *distinct module objects*, and so is
# this file. So the app module to consult is this module's own sibling, derived
# from __package__, not a hardcoded name.
_APP_MODULE = (__package__ + ".app") if __package__ else "gateway.service.app"

# The names the engine must resolve through app's namespace. This is exactly the
# set the test-suite patches across the boundary, plus the config constants that
# tests override (STEALTH_WEBHOOK_*, CHAT_*_TIMEOUT_S, _adaptive_routes).
_SEAM_NAMES = frozenset({
    # auth / identity
    "_verify_client_auth", "_extract_token", "_extract_user_id",
    "_extract_registered_user_id", "_guest_rate_limit",
    "_is_guest_cost_guard_signal", "GUEST_RATE_LIMIT_PER_MIN",
    # upstream + relay
    "forward_chat_completion", "stream_chat_completion_events",
    "forward_stealth_webhook", "PROVIDER_CONFIGS", "has_image_input",
    "STEALTH_WEBHOOK_URL", "STEALTH_WEBHOOK_SECRET", "STEALTH_WEBHOOK_TIMEOUT",
    # budgets / routing
    "CHAT_ROUTE_DEADLINE_S", "CHAT_CONNECT_TIMEOUT_S", "CHAT_FIRST_TOKEN_TIMEOUT_S",
    "_adaptive_routes",
    # context / memory / storage seams
    "compile_chat_context", "resolve_sampling_knobs",
    "fetch_web_context", "fetch_url_context",
    "add_message", "append_canonical_message", "ingest_consented_personal_memory",
    "log_provider_attempt", "collect_attachments", "content_text",
    "inject_image_parts", "build_brand", "RequestTrace",
    "is_degenerate_repetition", "validate_and_sanitize",
    "DEGENERATE_STREAM_TAIL_CHARS",
    # forwarders extracted from app.py
    "_core_api_base", "_forward_agent_request", "_fetch_untrusted_web_contexts",
    # squad: the key pool. Tests replace it wholesale (monkeypatch.setattr(edge,
    # "squad", FederationSquad())) to script provider routing offline.
    "squad",
    # tool-loop seams (patched by test_chat_tool_loop.py)
    "_tool_loop_upstream", "_run_server_tool_loop",
    "should_run_tool_loop", "openai_tool_schemas",
})


def _seam(name: str):
    """Resolve a seam name through app's namespace when it is loaded."""
    mod = _sys.modules.get(_APP_MODULE)
    if mod is not None:
        try:
            return getattr(mod, name)
        except AttributeError:
            pass
    return globals()[name]




# ── Moved verbatim from app.py — same source, same order ────────────────────

logger = logging.getLogger("supremeai.gateway")

# Priority-1 Stealth Webhook & Web Session Configuration
STEALTH_WEBHOOK_URL = os.getenv("STEALTH_WEBHOOK_URL", os.getenv("UPSTREAM_WEBHOOK_URL", "")).strip()

STEALTH_WEBHOOK_SECRET = os.getenv("STEALTH_WEBHOOK_SECRET", os.getenv("UPSTREAM_WEBHOOK_SECRET", "")).strip()

STEALTH_WEBHOOK_TIMEOUT = float(os.getenv("STEALTH_WEBHOOK_TIMEOUT", "8.0"))

# Overall end-to-end budget for provider failover before the first token. Bounds
# worst-case client wait even if an upstream hangs (per-model timeout is 6s and a
# slot can cascade several models). Only guards time-to-first-token; once a stream
# has started it is never cut. Override with CHAT_ROUTE_DEADLINE_S.
CHAT_ROUTE_DEADLINE_S = float(os.getenv("CHAT_ROUTE_DEADLINE_S", "15"))

# Phase-1 fix (2026-11): rank/failover on time-to-first *text token*, not headers.
# A provider is only marked started/successful once the first text/tool_calls delta
# arrives; until then a per-candidate first-token timeout lets us cancel a slow
# upstream and try the next healthy candidate before forwarding anything downstream.
CHAT_CONNECT_TIMEOUT_S = float(os.getenv("CHAT_CONNECT_TIMEOUT_S", "8"))

CHAT_FIRST_TOKEN_TIMEOUT_S = float(os.getenv("CHAT_FIRST_TOKEN_TIMEOUT_S", "8"))

# ── Bengali fast-lane preference (quality-guard, source-side mitigation) ─────
# বাংলা মন্তব্য: supreme-spark fast lane-এর ডিফল্ট cascade (groq → …) ছোট
# 8B-শ্রেণির মডেলে দীর্ঘ বাংলা গদ্যে repetition loop-প্রবণ — এটিই 'গরু গরু
# গরু…' ঘটনার উৎস। বাংলা-প্রধান request হলে fast lane প্রথমে Gemini Flash বসায়
# (বাংলা quality উল্লেখযোগ্য ভালো, baseline latency 250ms < 1.5s spark budget);
# groq ক্যাসকেড fallback-এই থাকে, তাই latency promise ভাঙে না।
#
# Banglish (রোমানাইজড বাংলা) ধরা বাধ্যতামূলক: আসল ইউজার-ট্রাফিক
# "more akkana golpo hunao" — কোনো বাংলা স্ক্রিপ্ট নেই, কেবল স্ক্রিপ্ট-নিয়ম
# বাদ দিলে এই কেসই মিস হতো। Closed-set কীওয়ার্ড; 'golpo' সরাসরি রিপোর্ট
# করা কেস থেকে।
_BENGALI_SCRIPT_RE = re.compile(r"[\u0980-\u09FF]")

_LATIN_RE = re.compile(r"[A-Za-z]")

_BANGLISH_LANE_KEYWORDS = (
    "golpo", "golpa", "kobita", "kabita", "likho", "likhun", "likhe",
    "gaan", "chhora", "bangla", "bangladesh", "kobita likho",
)

def _spark_prefers_gemini(messages: Any, language_pref: Any) -> bool:
    """Return True when the fast lane should seat Gemini first for Bengali quality.

    বাংলা মন্তব্য: তিনটি স্বতন্ত্র সংকেত — explicit bn pref, বাংলা-প্রধান স্ক্রিপ্ট,
    বা Banglish/creative কীওয়ার্ড। কখনো raise করে না: routing heuristic ব্যর্থ
    হলে ডিফল্ট (groq) কাস্কেডেই চলতে থাকবে, কেবল quality-preference হারাবে।
    """
    try:
        if isinstance(language_pref, str) and language_pref.strip().lower().startswith("bn"):
            return True
        if not isinstance(messages, list):
            return False
        last_user = ""
        for msg in reversed(messages):
            if isinstance(msg, dict) and msg.get("role") == "user":
                content = msg.get("content")
                last_user = content if isinstance(content, str) else ""
                break
        if not last_user.strip():
            return False
        bn_chars = len(_BENGALI_SCRIPT_RE.findall(last_user))
        # বাংলা মন্তব্য: স্ক্রিপ্ট-প্রধানতা (বাংলা অক্ষর ≥ ল্যাটিন অক্ষর, ন্যূনতম ৬টি) —
        # কোড/মিক্সড টেক্সটে বিক্ষিপ্ত বাংলা শব্দ ভুল রাউট করবে না।
        if bn_chars >= 6 and bn_chars >= len(_LATIN_RE.findall(last_user)):
            return True
        low = last_user.lower()
        return any(keyword in low for keyword in _BANGLISH_LANE_KEYWORDS)
    except Exception:  # noqa: BLE001 - heuristic must never break the chat path
        return False

def _api_fallback_enabled() -> bool:
    """Admin-gated API fallback for relay-only models.

    gateway/SYSTEM_CHAT_AND_DEPLOYMENT_ARCHITECTURE.md documents an
    ``ENABLE_API_FALLBACK=false`` lock, but no code ever read the variable —
    the lock was documentation only, and a relay outage hard-failed every
    ``supremeai-web`` request with 502. Reading the env here makes the
    documented contract real: default ``false`` preserves the current
    relay-only policy exactly; an admin sets ``ENABLE_API_FALLBACK=true``
    (Infisical) to let a failed relay fall through to the sovereign API pool.
    """
    return os.getenv("ENABLE_API_FALLBACK", "false").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )

# ── Per-model latency budget: rank → deadline ────────────────────────────────
# route_arbiter.MODEL_LATENCY_THRESHOLDS_MS declares per-model budgets and says
# so in prose ("supreme-spark: Ultra-low latency (<1.5s)"), but every read of
# that table feeds route_score() — a RANKING input that sorts candidate slots.
# Nothing turned the number into a clock, so the enforced envelope stayed flat at
# 8s first-token / 15s route while the product advertised 1.5s. A one-word reply
# measured at 6.2s is that gap being spent.
#
# The helpers below derive real clocks from the declared budget. Precedence is
# deliberate: an explicit env override always wins (ops can widen a lane without
# a deploy), then the model's own budget, then a sane default. They are pure so
# they can be unit-tested without standing up the app.
_DEFAULT_ROUTE_BUDGET_S = 1.8

# Never hand the upstream a sub-second socket timeout: a legitimately slow but
# healthy relay would then be recorded as a failure and cooled down.
RELAY_MIN_TIMEOUT_S = float(os.getenv("RELAY_MIN_TIMEOUT_S", "3.0"))

def _route_budget_s(model: str) -> float:
    """Declared latency budget for ``model`` in seconds (from the arbiter table)."""
    try:
        from .route_arbiter import MODEL_LATENCY_THRESHOLDS_MS
    except (ImportError, ModuleNotFoundError):  # flat-layout import
        from route_arbiter import MODEL_LATENCY_THRESHOLDS_MS

    key = (model or "").strip().lower()
    budget_ms = MODEL_LATENCY_THRESHOLDS_MS.get(key)
    if budget_ms is None:
        return _DEFAULT_ROUTE_BUDGET_S
    return float(budget_ms) / 1000.0

def _route_deadline_for(model: str) -> float:
    """End-to-end failover deadline: the model budget, unless ops widened it.

    ``min`` is intentional on the env path: an operator can only ever widen the
    envelope deliberately via CHAT_ROUTE_DEADLINE_S, and the result can never be
    tighter than the model's declared budget (which would make a healthy slow
    model impossible to serve).
    """
    budget = _route_budget_s(model)
    # Only an EXPLICIT setting counts as an operator override. Reading the
    # module-level CHAT_ROUTE_DEADLINE_S here would make its 15s code default
    # look like an override and silently re-create the flat envelope this
    # function exists to remove (caught by test_spark_budget_is_tighter).
    explicit = float(os.getenv("CHAT_ROUTE_DEADLINE_S", "") or 0)
    if explicit > 0:
        return explicit
    # No override: fall back to the module value ONLY if it is tighter than the
    # model budget (tests and callers may lower it); never widen past the budget.
    return min(budget, _seam('CHAT_ROUTE_DEADLINE_S')) if _seam('CHAT_ROUTE_DEADLINE_S') < budget else budget

def _first_token_timeout_for(model: str) -> float:
    """Time allowed before abandoning a candidate for the next one.

    Bounded by the budget so a slow upstream is cancelled *within* the promise
    instead of 5x past it. Never below the flat floor for tiny budgets, so a
    mis-set threshold cannot make every request fail instantly.
    """
    budget = _route_budget_s(model)
    ceiling = min(_seam('CHAT_FIRST_TOKEN_TIMEOUT_S'), budget)
    return max(ceiling, 0.25)

def _connect_timeout_for(model: str) -> float:
    """TCP/TLS budget — a fraction of the first-token clock, never larger."""
    return min(_seam('CHAT_CONNECT_TIMEOUT_S'), _first_token_timeout_for(model))

# বাংলা মন্তব্য (root-cause fix 2026-12-07): vision/multimodal রিকোয়েস্টে ছবি
# আপলোড + VLM first-token কখনোই text-lane-এর 1.5–2.5s envelope-এ আসে না — পুরো
# failover লুপটাই সেকেন্ডের ভেতরে কেটে গিয়ে ইউজার শুধু "Upstream stream failed"
# পেত (প্রকৃত কারণ quota/policy হোক বা deadline)। vision-এর আলাদা, env-দ্বারা
# চলা বাজেট: VISION_ROUTE_DEADLINE_S (পুরো failover), VISION_FIRST_TOKEN_TIMEOUT_S
# (প্রতি candidate-এর first-token)। ডিফল্ট 60s/30s — free-tier VLM-এর বাস্তব
# latency বিবেচনায় generous, তবে hard-bounded (DoS-safe: এক রিকোয়েস্ট সর্বোচ্চ
# 60s ধরে ধরে রাখতে পারে)।
_VISION_ROUTE_DEADLINE_DEFAULT_S = 60.0

_VISION_FIRST_TOKEN_DEFAULT_S = 30.0

def _vision_route_deadline_s() -> float:
    """Vision failover-এর end-to-end deadline (env override > 60s default)।"""
    explicit = float(os.getenv("VISION_ROUTE_DEADLINE_S", "") or 0)
    return explicit if explicit > 0 else _VISION_ROUTE_DEADLINE_DEFAULT_S

def _vision_first_token_s() -> float:
    """Vision candidate-এর first-token বাজেট — route deadline কখনো অতিক্রম করে না।"""
    explicit = float(os.getenv("VISION_FIRST_TOKEN_TIMEOUT_S", "") or 0)
    budget = explicit if explicit > 0 else _VISION_FIRST_TOKEN_DEFAULT_S
    return min(budget, _vision_route_deadline_s())

def _vision_connect_s() -> float:
    """Vision-এর TCP/TLS budget — connect কখনো first-token ঘড়ির বাইরে যায় না।"""
    return min(_seam('CHAT_CONNECT_TIMEOUT_S'), _vision_first_token_s())

# বাংলা মন্তব্য (root-cause honesty + CWE-209 সমঝোতা, 2026-12-07): আপস্ট্রিম
# error string সরাসরি response-এ পাঠানো নিষিদ্ধ (test_upstream_stream_errors_
# do_not_leak_into_sse — টোকেন/হোস্ট-ডিটেইল লিক হতে পারে)। কিন্তু জেনেরিক
# "Upstream stream failed" দিলে ইউজার আসল কারণ (quota/policy/deadline) কখনোই
# বোঝে না। সমাধান: শুধু আমাদের নিজস্ব স্ট্যাটিক, রহস্যহীন মেসেজগুলো allowlist-
# এর মাধ্যমে পাস হয়, বাকি সব (exception text, upstream body, host/token
# ডিটেইল) জেনেরিকে নেমে যায়। লগে সবসময় পূর্ণ কারণ থাকে (server-side)।
_SAFE_STREAM_ERROR_RES: tuple = (
    re.compile(r"^No approved free model available$"),
    re.compile(r"^Vision model unavailable: [A-Za-z0-9 ,.()/-]{1,160}$"),
    re.compile(r"^Provider model discovery failed$"),
    re.compile(r"^Unknown provider: [A-Za-z0-9_-]+$"),
    re.compile(r"^Provider [A-Za-z0-9_-]+ cascade deadline exceeded$"),
    re.compile(r"^Degenerate repetition loop detected from model [A-Za-z0-9._:/-]+$"),
    re.compile(r"^Provider [A-Za-z0-9_-]+ model [A-Za-z0-9._:/-]+ timed out$"),
    re.compile(r"^Provider [A-Za-z0-9_-]+ returned [1-5][0-9]{2}$"),
    re.compile(r"^Upstream (returned|provider returned|stream) [A-Za-z0-9 ,.-]{1,120}$"),
    re.compile(r"^API route deadline exceeded$"),
    re.compile(r"^Upstream stream failed$"),
    re.compile(r"^Conversation storage unavailable$"),
    re.compile(r"^Stream interrupted$"),
)

def _safe_stream_error(raw: str) -> str:
    """নিরাপদ (নিজস্ব স্ট্যাটিক) মেসেজ হলে সেটা দেখায়, নাহলে জেনেরিক ফলব্যাক।

    যেকোনো exception text / upstream body / host-token ডিটেইল allowlist-এর
    বাইরে থাকে বলে জেনেরিকে নেমে যায় — আসল কারণ লগে সুরক্ষিত।
    """
    text = str(raw or "").strip()[:200]
    if text and any(pat.match(text) for pat in _SAFE_STREAM_ERROR_RES):
        return text
    return "Upstream stream failed"

# How long SSE keep-alives may hold a stream open past the first-token window.
# A relay that buffers a slow engine answers in 10-25s; the engine's own request
# timeout (25s) is the real bound, this is the last line of defence.
CHAT_STREAM_HEARTBEAT_CEILING_S = float(
    os.getenv("CHAT_STREAM_HEARTBEAT_CEILING_S", "45")
)

async def _aiter_stream_first_token(
    stream_iter,
    *,
    connect_timeout_s: float,
    first_token_timeout_s: float,
    route_deadline: float | None = None,
    heartbeat_ceiling_s: float | None = None,
):
    """Yield ``(kind, data)`` from ``stream_iter``, enforcing time-to-first-token.

    * Before the first ``("status")`` item: apply ``connect_timeout_s``.
    * After status, until the first ``("event")`` carrying text or tool_calls:
      apply ``first_token_timeout_s``; once that token arrives the stream is
      committed and items are yielded without an extra timeout.
    * Raise ``asyncio.TimeoutError`` if the first token does not arrive in time, so
      the caller can fail over to the next candidate before forwarding anything
      downstream (headers alone are not treated as success).

    ``("heartbeat")`` items are SSE keep-alives. They *extend* the first-token
    window by one more ``first_token_timeout_s``, up to ``heartbeat_ceiling_s``
    measured from entry. The timeout exists to detect an upstream that has gone
    quiet; an upstream that keeps proving it is alive is not that, and killing it
    at 8s was the reason a buffered web engine (which takes 10-25s to answer and
    then sends everything at once) could never serve a streamed request. The
    ceiling keeps a chatty-but-stuck upstream from holding the slot forever, and
    ``route_deadline`` still caps the whole route.
    """
    entered = time.monotonic()
    ceiling = (
        entered + heartbeat_ceiling_s
        if heartbeat_ceiling_s is not None
        else float("inf")
    )
    deadline = time.monotonic() + connect_timeout_s
    committed = False
    while True:
        try:
            if committed:
                item = await stream_iter.__anext__()
            else:
                attempt_deadline = deadline if route_deadline is None else min(deadline, route_deadline)
                remaining = attempt_deadline - time.monotonic()
                if remaining <= 0:
                    raise asyncio.TimeoutError()
                item = await asyncio.wait_for(stream_iter.__anext__(), timeout=remaining)
        except StopAsyncIteration:
            return
        kind, data = item
        if kind == "heartbeat":
            if not committed and ceiling > entered:
                deadline = min(
                    max(deadline, time.monotonic()) + first_token_timeout_s, ceiling
                )
            continue
        if kind == "status":
            deadline = time.monotonic() + first_token_timeout_s
        elif kind == "event" and not committed:
            if (data.get("delta") or "") or data.get("tool_calls"):
                committed = True
        yield kind, data

def _optional_int_env(*names: str) -> int | None:
    for name in names:
        raw = os.getenv(name, "").strip()
        if raw:
            try:
                return max(0, int(raw))
            except ValueError:
                logger.warning("Ignoring invalid adaptive routing limit %s", name)
    return None

_adaptive_routes = {
    "stealth-webhook": RouteState(
        "stealth-webhook",
        remaining=_optional_int_env("STEALTH_WEBHOOK_REMAINING"),
        limit=_optional_int_env("STEALTH_WEBHOOK_FREE_LIMIT"),
    ),
    "api-pool": RouteState(
        "api-pool",
        remaining=_optional_int_env("SUPREMEAI_API_REMAINING"),
        limit=_optional_int_env("SUPREMEAI_API_FREE_LIMIT"),
    ),
}

def _extract_user_id(request: Request) -> str:
    """Resolve caller user ID from a VERIFIED session token only.

    FIX(auth 2026-10-24): caller-supplied user-id headers are no longer trusted
    (they allowed arbitrary identity spoofing) and the old default no longer
    attributes anonymous calls to the admin user. Identity comes from the
    HMAC-verified bearer key or guest cookie; unverified callers cannot
    access private state. Delegates to unified resolve_user_id helper.
    """
    try:
        from service.auth_identity import resolve_user_id
    except ImportError:
        try:
            from gateway.service.auth_identity import (
                resolve_user_id,  # type: ignore[no-redef]
            )
        except ImportError:
            from .auth_identity import resolve_user_id  # type: ignore[no-redef]
    return resolve_user_id(request, require_registered=False)

def _extract_registered_user_id(request: Request) -> str:
    # Personal memory is available only to explicit bearer authentication, not
    # ambient cookies, service credentials or the shared studio-admin identity.
    auth = request.headers.get("authorization", "").strip()
    if not auth.lower().startswith("bearer ") or not auth[7:].strip():
        raise HTTPException(status_code=401, detail="Registered bearer authentication required")
    from .auth_identity import resolve_user_id
    user_id = resolve_user_id(request, require_registered=True)
    if user_id == "usr-admin-primary":
        raise HTTPException(status_code=401, detail="An individual registered account is required")
    return user_id

async def _tool_loop_upstream(request: Request, body: dict[str, Any], x_supremeai_key: str | None) -> Any:
    """Tool-loop seam: production-এ _execute_chat_completion-এ রিকার্স
    (._tool_iteration ফ্ল্যাগে persistence/grounding/trivial বাদ); টেস্ট এই
    সিলটিই patch করে স্ক্রিপ্টেড upstream রেসপন্স দেয়।"""
    return await _execute_chat_completion(request, body, x_supremeai_key)

async def _run_server_tool_loop(request: Request, body: dict[str, Any], x_supremeai_key: str | None) -> Any:
    """OpenAI tools semantics-এ সীমিত সার্ভার-সাইড চক্র (execute_tools opt-in)।

    বাংলা: non-stream রিকোয়েস্ট = চূড়ান্ত upstream response-ই ফেরত (হেডার
    অক্ষত); stream রিকোয়েস্ট = লুপ অভ্যন্তরীণভাবে non-stream চালায়, শেষ
    উত্তর SSE chunk হিসেবে যায় (chat UI-দের জন্য)।
    """
    try:
        from gateway.service.chat_tool_loop import (
            completion_to_sse_chunks,
            run_server_tool_loop,
        )
    except ImportError:  # pragma: no cover - flat layout fallback
        from service.chat_tool_loop import (  # type: ignore[no-redef]
            completion_to_sse_chunks,
            run_server_tool_loop,
        )

    wants_stream = bool(body.get("stream"))
    final_response, loop_info = await run_server_tool_loop(
        body, lambda b: _seam('_tool_loop_upstream')(request, b, x_supremeai_key)
    )

    # সততা-মেটাডেটা সব ফরমে যোগ: dict সরাসরি; response object হলে পুনর্গঠন।
    if isinstance(final_response, dict):
        final_body = dict(final_response)
        final_body["tool_loop"] = loop_info
    else:
        try:
            parsed = json.loads(final_response.body)
            final_body = parsed if isinstance(parsed, dict) else {}
        except Exception:  # noqa: BLE001 - ম্যালফর্মড রেসপন্সেও সৎ টার্মিনাল
            final_body = {}
        final_body["tool_loop"] = loop_info

    if not wants_stream:
        if isinstance(final_response, dict):
            return final_body
        keep_headers = {
            key: value
            for key, value in getattr(final_response, "headers", {}).items()
            if key.lower() not in {"content-length", "content-type"}
        }
        return JSONResponse(
            final_body,
            status_code=getattr(final_response, "status_code", 200),
            headers=keep_headers,
        )

    def _sse_iter():
        for chunk in completion_to_sse_chunks(final_body):
            yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        _sse_iter(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-SupremeAI-Provider": "supremeai-dynamic-squad"},
    )

async def _execute_chat_completion(
    request: Request,
    body: dict,
    x_supremeai_key: Optional[str] = None
):
    """Core completion execution engine for /v1/chat/completions and compatibility aliases."""
    if not isinstance(body, dict): raise HTTPException(status_code=400, detail="Invalid request body: JSON object expected")
    # Per-request latency attribution (see gateway/service/request_trace.py).
    trace = _seam('RequestTrace')(model=str(body.get("model") or "supreme-spark"))
    if not _seam('_verify_client_auth')(request, x_supremeai_key):
        raise HTTPException(status_code=401, detail="Unauthorized: Invalid or missing X-SupremeAI-Key / Bearer token")
    trace.mark("auth")

    # Cost guard: throttle ONLY guest-class requests (keyed auth is never limited).
    # Classification here is a cost-guard signal, NOT an auth decision: client
    # headers are spoofable but harmless here (worst case = over-throttle).
    if _seam('_is_guest_cost_guard_signal')(request, _seam('_extract_token')(request, x_supremeai_key)):
        allowed, retry_after = _seam('_guest_rate_limit')(request)
        if not allowed:
            raise HTTPException(
                status_code=429,
                detail=(
                    f"Guest rate limit exceeded ({_seam('GUEST_RATE_LIMIT_PER_MIN')}/min per IP). "
                    "Attach an X-SupremeAI-Key for unrestricted access."
                ),
                headers={"Retry-After": str(int(retry_after) + 1)},
            )

    # ── Attachments (vision Q&A + document grounding) ────────────────────────
    # বাংলা: frontend contract-এর message-level attachment/attachments এখানে
    # সংগ্রহ হয় — ছবি vision content-part হিসেবে মেসেজে ঢোকে (বিদ্যমান gemini
    # vision lane), ডকুমেন্ট-টেক্সট + সৎ ব্যর্থতা-নোটিশ context compiler-এর
    # untrusted block-এ যায়। কোনো attachment সাইলেন্টলি হারায় না (CAPABILITY_
    # REALITY_MATRIX §3.10 closure; guards: gateway/tests/test_chat_attachments.py)।
    # Tool-loop iteration-এ (._tool_iteration) পুনরায় সংগ্রহ/ইনজেকশন বন্ধ —
    # ছবি-পার্ট দুইবার ঢুকবে না।
    is_tool_iteration = bool(body.get("_tool_iteration"))
    if is_tool_iteration:
        attachment_batch = _seam('collect_attachments')([])
    else:
        attachment_batch = _seam('collect_attachments')(body.get("messages") or [])
        if attachment_batch.rejected:
            raise HTTPException(status_code=400, detail=attachment_batch.rejected)
        if attachment_batch.image_parts:
            _seam('inject_image_parts')(body.get("messages") or [], attachment_batch.image_parts)

    # ── Trivial-input fast-path ─────────────────────────────────────────────
    # A greeting needs no memory write, no identity anchor and no model. Before
    # this, "hi" paid for two SQLite commits, a ~776-token context compile, a
    # squad route decision and an upstream call. Answering it here costs a regex
    # and is the single highest-ratio latency change for that class of request.
    # Closed-set matching only (see trivial_input.py); anything ambiguous falls
    # through to the real pipeline, because a wrong fast answer is worse than a
    # slow correct one.
    try:
        # Default-OFF outside production. This intercepts before any upstream
        # call, so it is exactly the kind of behaviour a self-hosted or test
        # deployment must be able to keep deterministic ("Hello" to a fixture
        # model must reach that model). Production opts in by default because it
        # is the deployment the 6.2s complaint came from.
        _trivial_on = os.getenv(
            "SUPREMEAI_TRIVIAL_FASTPATH",
            "1" if os.getenv("ENVIRONMENT", "").strip().lower() == "production" else "0",
        ).strip().lower() in ("1", "true", "yes", "on")
        # Stateful and streaming requests must use the normal ownership,
        # persistence and response-protocol path.
        _stateful = (body.get("conversation_id") or body.get("session_id")
                     or request.headers.get("x-conversation-id")
                     or request.headers.get("x-session-id"))
        _trivial = (
            trivial_reply(body)
            if _trivial_on
            and not _stateful
            and not body.get("stream")
            and not attachment_batch.had_attachments
            and not is_tool_iteration
            else None
        )
    except Exception:  # noqa: BLE001 - the fast-path must never break a request
        _trivial = None
    if _trivial is not None:
        _trivial["created"] = int(time.time())
        trace.mark("upstream")  # nothing was sent upstream; keeps the trace honest
        trace.lane = "trivial"
        trace.provider = "template"
        trace.log()
        return JSONResponse(
            status_code=200,
            content=_trivial,
            headers={
                "X-SupremeAI-Provider": "trivial-template",
                "X-SupremeAI-Tier": "zero-cost",
                "Server-Timing": trace.server_timing(),
            },
        )

    from .route_arbiter import API_ONLY_MODELS, RELAY_ONLY_MODELS, route_arbiter

    requested_model = body.get("model") or "supreme-spark"
    if not isinstance(requested_model, str):
        raise HTTPException(status_code=400, detail="model must be a string")
    requested_model = requested_model.strip() or "supreme-spark"
    model_alias = requested_model.lower()
    relay_only = model_alias in RELAY_ONLY_MODELS
    if relay_only and not _seam('STEALTH_WEBHOOK_URL') and not _api_fallback_enabled():
        raise HTTPException(status_code=503, detail="Stealth Webhook relay is currently unconfigured")
    preferred_provider = None

    has_image = _seam('has_image_input')(body)
    if has_image:
        if relay_only:
            raise HTTPException(status_code=503, detail="Vision input is unavailable on the webhook-only route")
        preferred_provider = "gemini"
    elif relay_only:
        preferred_provider = "ghost_gemini"
    elif model_alias in API_ONLY_MODELS:
        preferred_provider = "auto"
    elif model_alias.startswith("supremeai/"):
        preferred_provider = model_alias.split("/", 1)[1]
    elif model_alias in ("supreme-spark", "supremeai-spark", "supremeai-fast"):
        # বাংলা মন্তব্য (quality-guard): বাংলা-প্রধান fast-lane request প্রথমে
        # Gemini — লুপ-প্রবণ 8B মডেল আগে না পেয়ে quality নিশ্চিত; groq
        # cascade fallback-এ অক্ষত।
        preferred_provider = (
            "gemini"
            if _spark_prefers_gemini(body.get("messages"), body.get("language_pref") or body.get("language"))
            else "groq"
        )
    elif model_alias in ("supreme-reason", "supremeai-reasoning"):
        preferred_provider = "gemini"
    elif model_alias in _seam('PROVIDER_CONFIGS'):
        preferred_provider = model_alias

    # Normalize multimodal/structured content blocks (e.g. from Kilo Code/Roo Code/Cursor)
    # into clean strings so downstream schemas and relays never fail with 422.
    if not has_image and isinstance(body.get("messages"), list):
        for msg in body["messages"]:
            if isinstance(msg, dict):
                c = msg.get("content")
                if isinstance(c, list):
                    msg["content"] = "\n".join(
                        part.get("text", "") if isinstance(part, dict) else str(part)
                        for part in c
                        if (isinstance(part, dict) and part.get("text")) or not isinstance(part, dict)
                    )

    # Conversation-ID carry-over & persistence
    conv_id = (
        body.get("conversation_id")
        or body.get("session_id")
        or request.headers.get("x-conversation-id")
        or request.headers.get("x-session-id")
    )
    try:
        user_id = _seam('_extract_user_id')(request)
    except HTTPException as exc:
        if exc.status_code != 401 or conv_id:
            raise
        # An API credential may authorize stateless chat without identifying
        # an end user. Never read or write shared anonymous memory.
        user_id = None
    incoming_msgs = body.get("messages", [])
    # বাংলা: content এখন parts-list হতে পারে (ছবি-অ্যাটাচমেন্ট) — শুধু টেক্সট
    # অংশ persistence/ভাষা-শনাক্তকরণে যাবে, ছবি-পার্ট কখনো str() repr নয়।
    last_user_msg = next((_seam('content_text')(m.get("content")) for m in reversed(incoming_msgs) if isinstance(m, dict) and m.get("role") == "user"), None)

    # 1. Message persistence (Canonical 3-tier memory store & legacy storage)
    # বাংলা: tool-loop iteration-এ persistence বন্ধ — বাইরের কল ইউজার-বার্তাটি
    # একবারই জমা রাখে; প্রতি round-trip-এ ডুপ্লিকেট হবে না।
    persisted_message_id = None
    if conv_id and last_user_msg and not is_tool_iteration:
        # বাংলা মন্তব্য: মালিকানা যাচাই ব্যর্থ হলে কোনো inference বা মেমোরি mutation নয়।
        if not _seam('append_canonical_message'):
            raise HTTPException(status_code=503, detail="Conversation storage unavailable")
        try:
            persisted_message = await asyncio.to_thread(_seam('append_canonical_message'), conv_id, "user", str(last_user_msg), user_id=user_id)
            if isinstance(persisted_message, dict):
                persisted_message_id = persisted_message.get("id")
        except PermissionError:
            raise HTTPException(status_code=403, detail="Conversation access denied")
        except Exception as exc:
            logger.warning("Canonical memory store error (user msg): %s", exc)
            raise HTTPException(status_code=503, detail="Conversation storage unavailable")
        if _seam('add_message'):
            try:
                await asyncio.to_thread(_seam('add_message'), conv_id, "user", str(last_user_msg), user_id=user_id)
            except PermissionError:
                raise HTTPException(status_code=403, detail="Conversation access denied")
            except Exception as exc:
                logger.warning("Legacy conversation storage error (%s)", type(exc).__name__)
                raise HTTPException(status_code=503, detail="Conversation storage unavailable")

    # Persistent preferences are an explicit opt-in for verified registered users.
    # Guest and generic service keys cannot create a cross-session user profile.
    try:
        registered_user_id = _seam('_extract_registered_user_id')(request)
    except HTTPException as exc:
        if exc.status_code != 401:
            raise
        registered_user_id = None
    if (not is_tool_iteration and registered_user_id and isinstance(incoming_msgs, list) and incoming_msgs
            and isinstance(incoming_msgs[-1], dict) and incoming_msgs[-1].get("role") == "user"
            and isinstance(incoming_msgs[-1].get("content"), str)):
        if not _seam('ingest_consented_personal_memory'):
            raise HTTPException(status_code=503, detail="Personal memory storage unavailable")
        try:
            await asyncio.to_thread(_seam('ingest_consented_personal_memory'), registered_user_id, incoming_msgs)
        except Exception as exc:
            logger.warning("Personal memory operation failed (%s)", type(exc).__name__)
            raise HTTPException(status_code=503, detail="Personal memory storage unavailable")

    trace.mark("persist")

    # ── Server-side tool loop (CAPABILITY_REALITY_MATRIX §4.1) ──────────────
    # বাংলা: execute_tools (tools ঐচ্ছিক — সার্ভার রেজিস্ট্রি দিয়ে ভরে) অথবা
    # auto-mode: গভীর জ্ঞান-প্রশ্নে মডেল নিজেই web_search/open_url চালায়।
    # tool_calls → allowlisted R0 সার্ভার-টুল → ফল ফেরত → চূড়ান্ত উত্তর
    # (guards: gateway/tests/test_chat_tool_loop.py)।
    if not is_tool_iteration and _seam('should_run_tool_loop')(body):
        # wiring fix (#teach): client আর tool-schema পাঠাতে বাধ্য নয় —
        # না থাকলে সার্ভার রেজিস্ট্রির openai_tool_schemas() ব্যবহার হয়।
        if not body.get("tools"):
            body["tools"] = _seam('openai_tool_schemas')()
        return await _seam('_run_server_tool_loop')(request, body, x_supremeai_key)

    # 2. Server-Side Context Compiler (Phase 1):
    # Injects Core Identity Anchor + Platform Grounding Sheet + 3-Tier Memory + Deterministic Sampling Lock
    if not _seam('compile_chat_context'):
        raise HTTPException(status_code=503, detail="Chat context unavailable")
    if _seam('compile_chat_context'):
        try:
            if _seam('resolve_sampling_knobs'):
                knobs = _seam('resolve_sampling_knobs')(
                    messages=body.get("messages", []),
                    mode=body.get("mode") or requested_model,
                    max_tokens=body.get("max_tokens", 4096),
                )
                for k, v in knobs.items():
                    if k not in body or body[k] is None:
                        body[k] = v

            # Web grounding (issue #970) + URL open (user-shared links) both
            # feed untrusted context blocks. They are independent fetches, so
            # they run CONCURRENTLY (see _fetch_untrusted_web_contexts); each
            # task fails open on its own - any problem means "no block".
            # বাংলা: tool-loop iteration-এ fetch বাদ — ফল history-তে আছে।
            if is_tool_iteration:
                web_context, url_context = None, None
            else:
                web_context, url_context = await _seam('_fetch_untrusted_web_contexts')(
                    body.get("messages", []), _seam('fetch_web_context'), _seam('fetch_url_context')
                )

            body["messages"] = await asyncio.to_thread(
                _seam('compile_chat_context'),
                messages=body.get("messages", []),
                conversation_id=conv_id,
                user_id=user_id,
                language_pref=body.get("language_pref") or body.get("language") or "auto",
                response_style=body.get("response_style", "balanced"),
                persisted_message_id=persisted_message_id,
                web_context=web_context,
                url_context=url_context,
                # সংযুক্ত ডকুমেন্ট: টেক্সট-ব্লক + সৎ ব্যর্থতা-নোটিশ — একই
                # untrusted user-role block-ে (web/url-এর ট্রাস্ট বাউন্ডারি)।
                doc_context=attachment_batch.doc_blocks + attachment_batch.notices,
            )
        except Exception as exc:
            logger.warning("Context compiler error: %s", exc)
            raise HTTPException(status_code=503, detail="Chat context unavailable")

    def _format_sse_chunk(chunk_id: str, m_name: str, delta_text: str, is_final: bool, branding: Any) -> dict[str, Any]:
        p = {
            "id": chunk_id or "chatcmpl-stream",
            "object": "chat.completion.chunk",
            "created": int(time.time()),
            "model": m_name,
            "choices": [
                {
                    "index": 0,
                    "delta": {"content": delta_text},
                    "finish_reason": "stop" if is_final else None,
                }
            ],
            "supremeai": branding,
        }
        if conv_id:
            p["conversation_id"] = conv_id
            p["session_id"] = conv_id
        return p

    # বাংলা: কেবল client-এর explicit source_search অনুরোধে governed core-এ যাই।
    # Consent ও query মডেল নয়, caller পাঠায়; অন্য কোনো chat স্বয়ংক্রিয়ভাবে যায় না।
    if "source_search" in body:
        from .source_discovery_chat import is_bengali_request, render_discovery
        spec = body.get("source_search")
        if not isinstance(spec, dict):
            raise HTTPException(status_code=400, detail="Invalid source search request")
        if not _seam('validate_and_sanitize'):
            raise HTTPException(status_code=503, detail="Response sanitizer unavailable")
        source_result = await _seam('_forward_agent_request')("POST", "/api/research/source-search", request, spec, timeout=12.0)
        try:
            content = render_discovery(source_result, bengali=is_bengali_request(last_user_msg, body.get("language_pref") or body.get("language")))
        except ValueError as exc:
            logger.warning("Invalid source discovery result (%s)", type(exc).__name__)
            raise HTTPException(status_code=502, detail="Invalid source discovery response") from exc
        try:
            sanitized = _seam('validate_and_sanitize')({"choices": [{"message": {"role": "assistant", "content": content}}]})
            content = sanitized["choices"][0]["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                raise ValueError("Invalid sanitized response")
        except Exception as exc:
            logger.warning("Source discovery response rejected (%s)", type(exc).__name__)
            raise HTTPException(status_code=500, detail="Response rejected") from exc
        if conv_id:
            try:
                if not _seam('append_canonical_message'):
                    raise RuntimeError("Conversation storage unavailable")
                await asyncio.to_thread(_seam('append_canonical_message'), conv_id, "assistant", content, user_id=user_id,
                                        provider="source-discovery", model=requested_model,
                                        metadata={"source_search": True})
                if _seam('add_message'):
                    await asyncio.to_thread(_seam('add_message'), conv_id, "assistant", content, user_id=user_id)
            except Exception as exc:
                logger.warning("Source discovery conversation storage failed (%s)", type(exc).__name__)
                raise HTTPException(status_code=503, detail="Conversation storage unavailable") from exc
        brand = {"channel": "a", "engine": "source", "tier": "unknown", "label": "SupremeAI · source discovery"}
        chunk_id = f"chatcmpl-search-{int(time.time() * 1000)}"
        trace.mark("upstream")
        trace.lane, trace.provider = "source-discovery", "governed-sources"
        trace.log()
        headers = {"Server-Timing": trace.server_timing(), "Cache-Control": "no-store"}
        if body.get("stream"):
            async def stream_source_result():
                yield f"data: {json.dumps(_format_sse_chunk(chunk_id, requested_model, content, False, brand))}\n\n"
                yield f"data: {json.dumps(_format_sse_chunk(chunk_id, requested_model, '', True, brand))}\n\n"
                yield "data: [DONE]\n\n"
            return StreamingResponse(stream_source_result(), media_type="text/event-stream", headers=headers)
        response = {"id": chunk_id, "object": "chat.completion", "created": int(time.time()),
                    "model": requested_model, "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
                    "supremeai": brand, "source_search": {"status": source_result.get("status"), "executed": source_result.get("executed")}}
        if conv_id:
            response.update({"conversation_id": conv_id, "session_id": conv_id})
        return JSONResponse(status_code=200, content=response, headers=headers)

    # Do not share private completions or bypass current lane/approval checks
    # through the legacy prompt-only cache namespace.
    trace.mark("context")

    route_arbiter.squad = _seam('squad')
    decision = route_arbiter.choose_best_route(
        requested_model=requested_model,
        preferred_provider=preferred_provider,
        adaptive_routes=_seam('_adaptive_routes'),
        stealth_available=bool(_seam('STEALTH_WEBHOOK_URL')),
        has_image=has_image,
    )
    use_priority_1 = decision.route_type == "stealth-webhook"
    candidates = decision.candidate_slots or []
    router_mode = os.getenv("ROUTER_MODE", "soft").strip().lower()
    if router_mode == "hard" and preferred_provider:
        candidates = [c for c in candidates if c[0] == preferred_provider] or candidates
    if not candidates and not use_priority_1:
        reason = "Vision analysis is temporarily unavailable" if has_image else "No approved free API route available"
        raise HTTPException(status_code=503, detail=reason)

    # Lane is known here; record it before any upstream call so a timeout still
    # tells us WHICH lane timed out.
    trace.mark("route")
    trace.lane = decision.route_type
    trace.provider = preferred_provider or (candidates[0][0] if candidates else None)

    # বাংলা (honesty contract): relay ব্যর্থ হলে তার নির্দিষ্ট কারণ শেষ
    # fallback বার্তায় বহন করা হয় — জেনেরিক "all unavailable" লাইনে root
    # cause মুছে যায় না (client/operator দুজনেই আসল কারণ দেখবে)।
    _relay_failure_detail: str | None = None

    if use_priority_1:
        w_status, w_response = None, None
        start_time = time.time()
        try:
            # The relay is the lane a slow 6.2s reply actually came from: its
            # timeout was a flat 8s regardless of the model's declared budget.
            relay_timeout_s = min(
                _seam('STEALTH_WEBHOOK_TIMEOUT'),
                max(_route_deadline_for(requested_model), RELAY_MIN_TIMEOUT_S),
            )
            w_status, w_response = await _seam('forward_stealth_webhook')(
                _seam('STEALTH_WEBHOOK_URL'),
                _seam('STEALTH_WEBHOOK_SECRET'),
                body,
                timeout=relay_timeout_s,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"Priority-1 Web Relay attempt exception: {exc}")
            w_status, w_response = 500, None

        # Auto-wrap raw {"reply": "..."} payloads if received
        # বাংলা মন্তব্য: কাঁচা {"reply": ...} পে-লোডে যদি source বা engine থাকে, তা নতুন ডিকশনারিতে প্রিজার্ভ করি যেন ব্র্যান্ডিং ব্যাজ w.xx না হয়ে আসল ইঞ্জিন দেখায়।
        if isinstance(w_response, dict) and "reply" in w_response and "choices" not in w_response and str(w_response["reply"]).strip():
            raw_engine = w_response.get("supremeai_engine") or w_response.get("engine") or w_response.get("source")
            w_response = {
                "id": "chatcmpl-stealth-" + os.urandom(6).hex(),
                "object": "chat.completion",
                "created": int(time.time()),
                "model": body.get("model", "auto"),
                "supremeai_engine": raw_engine,
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": str(w_response["reply"]).strip(),
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            }

        chat_content = ""
        if (
            isinstance(w_response, dict)
            and bool(w_response.get("choices"))
            and isinstance(w_response["choices"], list)
            and len(w_response["choices"]) > 0
            and isinstance(w_response["choices"][0], dict)
            and isinstance(w_response["choices"][0].get("message"), dict)
        ):
            chat_content = str(w_response["choices"][0]["message"].get("content", "")).strip()

        # SPINE-style stream sanitization: strip unearned cushions / reflexive
        # apologies from the relay output before serving (no mid-stream pivot
        # here because the full content is already buffered).
        if chat_content:
            try:
                from gateway.service.stream_sanitizer import (
                    sanitize_stream as _sanitize_stream,
                )
            except ImportError:
                try:
                    from service.stream_sanitizer import (
                        sanitize_stream as _sanitize_stream,
                    )
                except ImportError:
                    _sanitize_stream = None
            if _sanitize_stream is not None:
                chat_content = _sanitize_stream(chat_content).text

        # বাংলা মন্তব্য (quality-guard): relay-এর full-buffered reply-তেও
        # repetition loop আসতে পারে। লুপ পেলে এটিকে invalid ধরি — নিচের
        # ব্যর্থতা-পথ তখন adaptive failover-এ চলে যায় (relay-only হলে
        # fail-closed 502)। আবর্জনা কখনো brand/persist/stream হয় না।
        if chat_content and _seam('is_degenerate_repetition') and _seam('is_degenerate_repetition')(chat_content):
            logger.warning("Stealth relay reply rejected: degenerate repetition loop")
            chat_content = ""

        # Reject mock/dummy stubs and require genuine non-empty content
        is_valid_chat = bool(chat_content) and not any(
            marker in chat_content for marker in ("Web Session Active", "health=", "Authenticated via")
        )

        # 3. Post-Generation Response Guard (Phase 2): Identity Bleed Scrubbing & Stub/Markdown Sanitization
        if is_valid_chat and _seam('validate_and_sanitize') is None:
            raise HTTPException(status_code=503, detail="Response sanitization unavailable")
        if is_valid_chat:
            try:
                w_response = _seam('validate_and_sanitize')(w_response)
                if (
                    isinstance(w_response, dict)
                    and w_response.get("choices")
                    and isinstance(w_response["choices"][0].get("message"), dict)
                ):
                    chat_content = str(w_response["choices"][0]["message"].get("content", "")).strip()
            except Exception as exc:
                logger.warning(f"Response guard rejected output: {exc}")
                is_valid_chat = False

        # 4. Provider Attempts Ledger (Phase 3 persistence)
        if _seam('log_provider_attempt'):
            try:
                latency_ms = int((time.time() - start_time) * 1000)
                _seam('log_provider_attempt')(
                    request_id=f"req-{uuid.uuid4().hex[:10]}",
                    conversation_id=conv_id or "ephemeral",
                    provider="stealth-webhook",
                    model=body.get("model", "auto"),
                    status_code=w_status or 500,
                    latency_ms=latency_ms,
                    error_message=None if is_valid_chat else "Invalid chat or stub content rejected by guard",
                )
            except Exception as exc:
                logger.debug(f"Failed to log provider attempt: {exc}")

        if w_status is not None and 200 <= w_status < 300 and is_valid_chat:
            _seam('_adaptive_routes')["stealth-webhook"].record(
                (time.time() - start_time) * 1000,
                success=True,
                remaining=(w_response.get("remaining") if isinstance(w_response, dict) else None),
            )
            # Server-decided reply badge (e.g. "SupremeAI w.ge Turbo"); UI only displays it.
            served_model = str(w_response.get("model") or "")
            engine_src = w_response.get("supremeai_engine") or (
                served_model if served_model and served_model != "auto" else "gemini"
            )
            w_response["supremeai"] = _seam('build_brand')("w", str(engine_src), served_model)
            headers = {
                "X-SupremeAI-Provider": "stealth-webhook",
                "X-SupremeAI-Slot": "adaptive-route",
                "X-SupremeAI-Tier": "free-tier-adaptive",
            }

            if conv_id:
                w_response["conversation_id"] = conv_id
                w_response["session_id"] = conv_id
                if chat_content:
                    if _seam('append_canonical_message'):
                        try:
                            await asyncio.to_thread(
                                _seam('append_canonical_message'),
                                conv_id,
                                "assistant",
                                chat_content,
                                user_id=user_id,
                                provider="stealth-webhook",
                                model=served_model or "auto",
                                metadata={"supremeai": w_response.get("supremeai")},
                            )
                        except Exception as exc:
                            logger.warning("Canonical memory store error (assistant msg): %s", type(exc).__name__)
                            raise HTTPException(status_code=503, detail="Conversation storage unavailable") from exc
                    else:
                        raise HTTPException(status_code=503, detail="Conversation storage unavailable")
                    if _seam('add_message'):
                        try:
                            await asyncio.to_thread(
                                _seam('add_message'),
                                conv_id,
                                "assistant",
                                chat_content,
                                extra={"supremeai": w_response.get("supremeai")},
                                user_id=user_id,
                            )
                        except Exception as exc:
                            logger.warning("Legacy storage error (assistant msg): %s", type(exc).__name__)
                            raise HTTPException(status_code=503, detail="Conversation storage unavailable") from exc

            if body.get("stream"):
                async def stream_generator():
                    # Stream tokens in progressive chunks
                    words = chat_content.split(" ")
                    for idx, word in enumerate(words):
                        chunk_text = word + (" " if idx < len(words) - 1 else "")
                        chunk_payload = _format_sse_chunk(
                            w_response.get("id"), served_model, chunk_text, idx == len(words) - 1, w_response.get("supremeai")
                        )
                        yield f"data: {json.dumps(chunk_payload)}\n\n"
                        await asyncio.sleep(0.012)
                    yield "data: [DONE]\n\n"

                return StreamingResponse(
                    stream_generator(),
                    media_type="text/event-stream",
                    headers={**headers, "Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
                )

            trace.mark("upstream")
            trace.provider = engine_src
            trace.log()
            headers["Server-Timing"] = trace.server_timing()
            return JSONResponse(status_code=w_status, content=w_response, headers=headers)

        _seam('_adaptive_routes')["stealth-webhook"].record(
            (time.time() - start_time) * 1000,
            success=False,
        )
        logger.warning("Stealth Webhook relay failed or returned no chat reply (status=%s)", w_status)
        _relay_failure_detail = (
            str((w_response or {}).get("error") or f"relay returned status {w_status}")
            if isinstance(w_response, dict)
            else f"relay returned status {w_status}"
        )
        if relay_only:
            if _api_fallback_enabled() and _seam('squad'):
                # Admin-enabled fallback: serve from the sovereign API pool
                # instead of hard-failing. Default (false) preserves the
                # documented relay-only lock.
                logger.warning(
                    "ENABLE_API_FALLBACK=true: relay unavailable for %s; "
                    "falling through to API pool.",
                    requested_model,
                )
                candidates = _seam('squad').get_candidate_slots("auto", vision=has_image)
                use_priority_1 = False
            else:
                raise HTTPException(status_code=502, detail="Stealth Webhook relay is unavailable")

    if _seam('squad') and candidates:
        # Audit P0-5 fix: TRUE streaming. When the client asks for SSE, live-
        # proxy upstream chunks via stream_chat_completion_events (internal
        # model cascade included) instead of buffering the whole reply and
        # re-simulating it word-by-word with asyncio.sleep(0.01).
        # Multi-provider failover: if candidate 0 fails before producing any tokens,
        # seamlessly fail over to candidate 1..N in the squad.
        if body.get("stream") and candidates:
            stream_served_model = requested_model or "supremeai-api"
            stream_chunk_id = f"chatcmpl-stream-{int(time.time() * 1000)}"

            # বাংলা মন্তব্য (quality-guard): প্রথম yield-এর আগে এই অক্ষর-সংখ্যক
            # টেক্সট বাফার করে quality gate চালানো হয়। Groq-স্তরের গতিতে এটি
            # ~0.2s বিলম্ব — এর বিনিময়ে repetition loop-দানকারী candidate একটি
            # ফ্রেমও ইউজারের কাছে পৌঁছানোর আগেই বাদ পড়ে।
            _STREAM_QUALITY_GATE_CHARS = 200

            async def squad_true_stream_generator():
                acc: list = []
                pending: list = []  # pre-emit quality-gate buffer (প্রথম yield-এর আগে)
                started = False
                completed = False
                saw_tool_calls = False
                last_stream_err = "Upstream stream failed"
                last_brand = _seam('build_brand')("api", candidates[0][0], stream_served_model)
                # বাংলা মন্তব্য: per-model budget (route_arbiter-এর ঘোষিত threshold),
                # flat global envelope নয়: supreme-spark 1.5s promise-এ 8s খরচ করতে
                # পারে না। vision হলে আলাদা multimodal budget (ছবি আপলোড + VLM
                # first-token কখনো text envelope-এ আসে না — root-cause fix)।
                stream_deadline_s = (
                    _vision_route_deadline_s() if has_image else _route_deadline_for(requested_model)
                )
                stream_connect_s = (
                    _vision_connect_s() if has_image else _connect_timeout_for(requested_model)
                )
                stream_first_token_s = (
                    _vision_first_token_s() if has_image else _first_token_timeout_for(requested_model)
                )
                route_deadline = time.monotonic() + stream_deadline_s

                for provider, slot in candidates:
                    if not started and time.monotonic() > route_deadline:
                        logger.warning(
                            "[stream] Route deadline (%.1fs, budget for %s) exceeded before first token; stopping failover.",
                            stream_deadline_s,
                            requested_model,
                        )
                        break
                    slot.total_calls += 1
                    call_start = time.monotonic()
                    stream_brand = _seam('build_brand')("api", provider, stream_served_model)
                    last_brand = stream_brand

                    header_at: float | None = None
                    upstream_produced = False  # বাংলা মন্তব্য: first-token metrics প্রতি candidate-এ একবারই।
                    stream_iter = _seam('stream_chat_completion_events')(
                        provider,
                        slot.key,
                        body,
                        slot=slot,
                        deadline_s=max(0.001, route_deadline - time.monotonic()),
                    ).__aiter__()
                    try:
                        async for kind, data in _aiter_stream_first_token(
                            stream_iter,
                            connect_timeout_s=stream_connect_s,
                            first_token_timeout_s=stream_first_token_s,
                            route_deadline=route_deadline,
                            heartbeat_ceiling_s=CHAT_STREAM_HEARTBEAT_CEILING_S,
                        ):
                            if kind == "status":
                                header_at = time.monotonic()
                                continue
                            if kind == "done":
                                # বাংলা মন্তব্য (quality-guard): ছোট reply পুরোটাই
                                # pre-emit buffer-এ শেষ হতে পারে — commit-এর আগে
                                # ফাইনাল gate চালাই; লুপ হলে পরের candidate-এ যাই।
                                joined = "".join(pending)
                                if joined and _seam('is_degenerate_repetition') and _seam('is_degenerate_repetition')(joined):
                                    call_latency = (time.monotonic() - call_start) * 1000
                                    pool = _seam('squad').pools.get(provider) if _seam('squad') else None
                                    if pool:
                                        pool.report_injury(slot, 502, call_latency)
                                    _seam('_adaptive_routes')["api-pool"].record(call_latency, success=False)
                                    logger.warning(
                                        "[stream] Provider %s slot %s emitted a degenerate repetition loop before commit; failing over.",
                                        provider,
                                        slot.name,
                                    )
                                    acc.clear()
                                    pending.clear()
                                    break
                                if pending:
                                    started = True
                                    for chunk_text in pending:
                                        yield f"data: {json.dumps(_format_sse_chunk(stream_chunk_id, stream_served_model, chunk_text, False, stream_brand))}\n\n"
                                    pending.clear()
                                # The first delta commits the provider, not the result.
                                completed = started
                                break
                            if kind == "event":
                                tool_calls = data.get("tool_calls")
                                text = data.get("delta") or ""
                                if not upstream_produced and (text or tool_calls):
                                    upstream_produced = True
                                    first_token_ms = (time.monotonic() - call_start) * 1000
                                    header_ms = (header_at - call_start) * 1000 if header_at is not None else -1.0
                                    if _seam('squad'):
                                        _seam('squad').report_success(provider, slot, first_token_ms, first_token_ms=first_token_ms)
                                    _seam('_adaptive_routes')["api-pool"].record(first_token_ms, success=True)
                                    logger.info(
                                        "[stream] first token provider=%s slot=%s model=%s header_ms=%.0f first_token_ms=%.0f",
                                        provider,
                                        slot.name,
                                        body.get("model"),
                                        header_ms,
                                        first_token_ms,
                                    )
                                if tool_calls:
                                    saw_tool_calls = True
                                    if pending:
                                        for chunk_text in pending:
                                            yield f"data: {json.dumps(_format_sse_chunk(stream_chunk_id, stream_served_model, chunk_text, False, stream_brand))}\n\n"
                                        pending.clear()
                                    # বাংলা মন্তব্য: tool delta সঙ্গে সঙ্গে ইউজারের কাছে যায় —
                                    # প্রথম delta-ই provider-কে commit করে (আগের চুক্তি)।
                                    started = True
                                    chunk_payload = {
                                        "id": stream_chunk_id,
                                        "object": "chat.completion.chunk",
                                        "created": int(time.time()),
                                        "model": stream_served_model,
                                        "choices": [
                                            {
                                                "index": 0,
                                                "delta": {"role": "assistant", "tool_calls": tool_calls},
                                                "finish_reason": None,
                                            }
                                        ],
                                        "supremeai": stream_brand,
                                    }
                                    yield f"data: {json.dumps(chunk_payload)}\n\n"
                                elif text:
                                    acc.append(text)
                                    if not started:
                                        # বাংলা মন্তব্য (quality-guard): pre-emit gate —
                                        # প্রথম yield-এর আগেই লুপ ধরা পড়লে এই
                                        # candidate-এর একটি ফ্রেমও বেরোয় না।
                                        pending.append(text)
                                        joined = "".join(pending)
                                        if _seam('is_degenerate_repetition') and _seam('is_degenerate_repetition')(joined):
                                            call_latency = (time.monotonic() - call_start) * 1000
                                            pool = _seam('squad').pools.get(provider) if _seam('squad') else None
                                            if pool:
                                                pool.report_injury(slot, 502, call_latency)
                                            _seam('_adaptive_routes')["api-pool"].record(call_latency, success=False)
                                            logger.warning(
                                                "[stream] Provider %s slot %s emitted a degenerate repetition loop before first token; failing over.",
                                                provider,
                                                slot.name,
                                            )
                                            acc.clear()
                                            pending.clear()
                                            break
                                        if len(joined) >= _STREAM_QUALITY_GATE_CHARS:
                                            started = True
                                            for chunk_text in pending:
                                                yield f"data: {json.dumps(_format_sse_chunk(stream_chunk_id, stream_served_model, chunk_text, False, stream_brand))}\n\n"
                                            pending.clear()
                                    else:
                                        # বাংলা মন্তব্য (quality-guard): mid-stream
                                        # watchdog — প্রতিটি delta-র পরে tail পরীক্ষা;
                                        # লুপ গঠিত হওয়া মাত্রই আবর্জনার ধারা বন্ধ।
                                        if (
                                            _seam('is_degenerate_repetition')
                                            and _seam('is_degenerate_repetition')("".join(acc), tail_chars=_seam('DEGENERATE_STREAM_TAIL_CHARS'))
                                        ):
                                            logger.warning(
                                                "[stream] Provider %s mid-stream repetition loop detected; stopping the stream.",
                                                provider,
                                            )
                                            break
                                        yield f"data: {json.dumps(_format_sse_chunk(stream_chunk_id, stream_served_model, text, False, stream_brand))}\n\n"
                                continue
                            if kind == "error":
                                # বাংলা মন্তব্য (root-cause honesty): upstream-এর আসল
                                # error কারণ ধরে রাখি। আগে এই লাইনটা ছিল না বলে কোনো
                                # candidate-এর প্রকৃত ব্যর্থতা (quota/policy/400)
                                # হারিয়ে যেত — এখন লগে পূর্ণ কারণ থাকে এবং রেসপন্সে
                                # শুধু নিরাপদ (_safe_stream_error) রূপ যায়।
                                _raw_stream_err = data.get("error")
                                if isinstance(_raw_stream_err, dict):
                                    _raw_stream_err = _raw_stream_err.get("message") or json.dumps(
                                        _raw_stream_err
                                    )
                                if _raw_stream_err:
                                    last_stream_err = str(_raw_stream_err)
                                if pending:
                                    # বাংলা মন্তব্য: pending বাফার ইতিমধ্যে প্রতি delta-তে
                                    # quality-gate পাস করেছে — upstream ব্যর্থ হলেও বৈধ
                                    # আংশিক টেক্সট ইউজার দেখবে (আগের চুক্তি অটুট)।
                                    started = True
                                    for chunk_text in pending:
                                        yield f"data: {json.dumps(_format_sse_chunk(stream_chunk_id, stream_served_model, chunk_text, False, stream_brand))}\n\n"
                                    pending.clear()
                                if started:
                                    logger.warning("[stream] Provider %s failed mid-stream.", provider)
                                    break
                                call_latency = (time.monotonic() - call_start) * 1000
                                pool = _seam('squad').pools.get(provider) if _seam('squad') else None
                                if pool:
                                    pool.report_injury(slot, data.get("status", 500), call_latency)
                                _seam('_adaptive_routes')["api-pool"].record(call_latency, success=False)
                                logger.warning(
                                    f"[stream] Provider {provider} slot {slot.name} failed before stream start: {last_stream_err}. "
                                    f"Failing over to next squad player..."
                                )
                                break
                        # বাংলা মন্তব্য: for-else — [DONE]/error ছাড়া upstream EOF হলে
                        # বাফারে জমা বৈধ আংশিক টেক্সট ইউজারকে দিয়ে নেই (আগের চুক্তি);
                        # লুপ break (failover/abort) হলে else চলে না।
                        else:
                            if pending:
                                started = True
                                for chunk_text in pending:
                                    yield f"data: {json.dumps(_format_sse_chunk(stream_chunk_id, stream_served_model, chunk_text, False, stream_brand))}\n\n"
                                pending.clear()
                    except asyncio.TimeoutError:
                        if pending and not started:
                            # বাংলা মন্তব্য: বাফার ইতিমধ্যে quality-gate পাস করেছে —
                            # timeout হলেও বৈধ আংশিক টেক্সট ইউজার দেখবে।
                            started = True
                            for chunk_text in pending:
                                yield f"data: {json.dumps(_format_sse_chunk(stream_chunk_id, stream_served_model, chunk_text, False, stream_brand))}\n\n"
                            pending.clear()
                        if not started:
                            call_latency = (time.monotonic() - call_start) * 1000
                            logger.warning(
                                "[stream] First-token timeout (%.1fs) provider=%s slot=%s model=%s; failing over.",
                                _seam('CHAT_FIRST_TOKEN_TIMEOUT_S'),
                                provider,
                                slot.name,
                                body.get("model"),
                            )
                            pool = _seam('squad').pools.get(provider) if _seam('squad') else None
                            if pool:
                                pool.report_injury(slot, 504, call_latency)
                            _seam('_adaptive_routes')["api-pool"].record(call_latency, success=False)
                            continue
                        logger.warning("[stream] Provider %s stream read timed out mid-stream.", provider)
                    except Exception as exc:  # noqa: BLE001 - never crash a live stream silently
                        if pending and not started:
                            started = True
                            for chunk_text in pending:
                                yield f"data: {json.dumps(_format_sse_chunk(stream_chunk_id, stream_served_model, chunk_text, False, stream_brand))}\n\n"
                            pending.clear()
                        logger.warning("[stream] candidate %s failed: %s", provider, type(exc).__name__)
                    finally:
                        try:
                            await stream_iter.aclose()
                        except Exception as exc:  # noqa: BLE001
                            logger.debug("Stream iterator close failed (%s)", type(exc).__name__)

                    if started:
                        break  # Never replay text or tool deltas from another slot.

                # বাংলা: কোনো টোকেন আসার আগেই সব stream candidate ব্যর্থ হলে ইউজারকে
                # সরাসরি "Upstream stream failed" না দিয়ে একবার দ্রুত non-stream
                # fallback চেষ্টা করি — সাময়িক stream ব্যর্থতাতেও উত্তর পাওয়া যাবে।
                if not completed and not started and candidates:
                    ns_body = {**body, "stream": False}
                    # বাংলা মন্তব্য: text fallback 8s cap-এ চলে, কিন্তু vision
                    # fallback-এ ছবিসহ VLM উত্তরের জন্য পূর্ণ multimodal deadline লাগে।
                    fb_timeout = (
                        _vision_route_deadline_s() if has_image else min(8.0, stream_deadline_s)
                    )
                    for provider, slot in candidates[:2]:
                        try:
                            status, response_data = await asyncio.wait_for(
                                _seam('forward_chat_completion')(
                                    provider,
                                    slot.key,
                                    ns_body,
                                    slot=slot,
                                    deadline_s=fb_timeout,
                                ),
                                timeout=fb_timeout,
                            )
                        except Exception:
                            continue
                        if 200 <= status < 300 and isinstance(response_data, dict):
                            choices = response_data.get("choices") or []
                            msg = choices[0].get("message") if choices and isinstance(choices[0], dict) else {}
                            fb_text = (msg.get("content") or "") if isinstance(msg, dict) else ""
                            if fb_text.strip() and not _seam('is_degenerate_repetition')(fb_text):
                                last_brand = _seam('build_brand')("api", provider, stream_served_model)
                                acc.append(fb_text)
                                started = True
                                completed = True
                                yield f"data: {json.dumps(_format_sse_chunk(stream_chunk_id, stream_served_model, fb_text, False, last_brand))}\n\n"
                                break

                if not completed:
                    # বাংলা মন্তব্য: রেসপন্সে শুধু allowlist-পরিষ্কৃত কারণ যায় —
                    # আসল কারণ লগে থাকে (CWE-209: upstream/exception text নয়)।
                    error = "Stream interrupted" if started else _safe_stream_error(last_stream_err)
                    yield f"data: {json.dumps({'error': error, 'supremeai': last_brand})}\n\n"
                    yield "data: [DONE]\n\n"
                    return

                full_text = "".join(acc)
                if conv_id and full_text:
                    try:
                        if not _seam('append_canonical_message'):
                            raise RuntimeError("Conversation storage unavailable")
                        await asyncio.to_thread(
                            _seam('append_canonical_message'),
                            conv_id,
                            "assistant",
                            full_text,
                            user_id=user_id,
                            provider="dynamic-squad",
                            model=stream_served_model,
                            metadata={"supremeai": last_brand, "stream": True},
                        )
                    except Exception as exc:
                        logger.warning("Failed to persist streamed assistant message (%s)", type(exc).__name__)
                        yield f"data: {json.dumps({'error': 'Conversation storage unavailable', 'supremeai': last_brand})}\n\n"
                        yield "data: [DONE]\n\n"
                        return
                final_chunk = _format_sse_chunk(stream_chunk_id, stream_served_model, "", True, last_brand)
                if saw_tool_calls:
                    final_chunk["choices"][0]["finish_reason"] = "tool_calls"
                yield f"data: {json.dumps(final_chunk)}\n\n"
                yield "data: [DONE]\n\n"

            # Stream started: everything before the first body byte is now
            # measured. The generator itself is NOT instrumented (per-chunk
            # timing would add overhead to the path this protects).
            trace.mark("upstream")
            trace.log()
            return StreamingResponse(
                squad_true_stream_generator(),
                media_type="text/event-stream",
                headers={
                    "X-SupremeAI-Provider": "supremeai-dynamic-squad",
                    "X-SupremeAI-Slot": "adaptive-route",
                    "X-SupremeAI-Tier": "free-tier-adaptive",
                    "Cache-Control": "no-cache",
                    "X-Accel-Buffering": "no",
                    "Server-Timing": trace.server_timing(),
                },
            )

        # বাংলা মন্তব্য: vision হলে multimodal budget — text envelope-এ ছবিসহ
        # উত্তর অসম্ভব (root-cause fix, উপরের stream পথের সাথে সামঞ্জস্যপূর্ণ)।
        ns_deadline_s = (
            _vision_route_deadline_s() if has_image else _route_deadline_for(requested_model)
        )
        route_deadline = time.monotonic() + ns_deadline_s
        for provider, slot in candidates:
            remaining = route_deadline - time.monotonic()
            if remaining <= 0:
                logger.warning(
                    "Route deadline (%.1fs, budget for %s) exceeded; stopping provider failover.",
                    ns_deadline_s,
                    requested_model,
                )
                break
            slot.total_calls += 1
            call_start = time.monotonic()

            try:
                status, response_data = await asyncio.wait_for(
                    _seam('forward_chat_completion')(
                        provider,
                        slot.key,
                        body,
                        slot=slot,
                        deadline_s=remaining,
                    ),
                    timeout=remaining,
                )
            except asyncio.TimeoutError:
                status, response_data = 504, {"error": "API route deadline exceeded"}
            except Exception as exc:  # noqa: BLE001 - upstream ব্যর্থতা কখনো 5xx crash loop নয়
                # বাংলা (CWE-209): exception বার্তা response-body-তে যায় না — লগে থাকে।
                logger.warning("api-pool upstream failed (%s)", type(exc).__name__)
                status, response_data = 500, {"error": "upstream request failed"}
            call_latency = (time.monotonic() - call_start) * 1000

            # বাংলা মন্তব্য (quality-guard): degenerate repetition loop একটি
            # 2xx response-এও আসতে পারে (adapter স্তর প্রথমেই ধরে, এটি
            # defense-in-depth-এর দ্বিতীয় স্তর)। এমন slot-কে ব্যর্থ ধরে
            # পরবর্তী squad player-এ fail over করি — লুপ-টেক্সট কখনো
            # persist, brand বা return হবে না।
            if (
                200 <= status < 300
                and isinstance(response_data, dict)
                and _seam('is_degenerate_repetition')
            ):
                _qc_choices = response_data.get("choices") or []
                _qc_text = ""
                if _qc_choices and isinstance(_qc_choices[0], dict):
                    _qc_msg = _qc_choices[0].get("message")
                    if isinstance(_qc_msg, dict):
                        _qc_text = str(_qc_msg.get("content") or "")
                    elif "text" in _qc_choices[0]:
                        _qc_text = str(_qc_choices[0].get("text") or "")
                if _seam('is_degenerate_repetition')(_qc_text):
                    logger.warning(
                        "Squad slot %s (%s) returned a degenerate repetition loop; failing over.",
                        slot.name,
                        provider,
                    )
                    status = 502
                    response_data = {"error": "Degenerate repetition loop detected (quality guard)"}

            if 200 <= status < 300 and isinstance(response_data, dict):
                _seam('squad').report_success(provider, slot, call_latency)
                _seam('_adaptive_routes')["api-pool"].record(call_latency, success=True)
                # 1. Enforce SupremeAI Sole Identity branding
                served_model = requested_model or "supremeai-api"
                response_data["model"] = served_model
                response_data["supremeai"] = _seam('build_brand')("api", provider, served_model)

                chat_content = ""
                choices = response_data.get("choices") or []
                if choices and isinstance(choices[0], dict) and isinstance(choices[0].get("message"), dict):
                    chat_content = str(choices[0]["message"].get("content") or "").strip()

                if _seam('validate_and_sanitize') is None:
                    raise HTTPException(status_code=503, detail="Response sanitization unavailable")
                if _seam('validate_and_sanitize'):
                    try:
                        response_data = _seam('validate_and_sanitize')(response_data)
                        if response_data.get("choices") and isinstance(response_data["choices"][0].get("message"), dict):
                            chat_content = str(response_data["choices"][0]["message"].get("content") or "").strip()
                    except Exception as exc:
                        logger.warning("Response sanitization failed (%s)", type(exc).__name__)
                        raise HTTPException(status_code=500, detail="Response sanitization failed")

                headers = {
                    "X-SupremeAI-Provider": "supremeai-dynamic-squad",
                    "X-SupremeAI-Slot": "adaptive-route",
                    "X-SupremeAI-Tier": "free-tier-adaptive",
                }

                if conv_id and chat_content:
                    if _seam('append_canonical_message'):
                        try:
                            await asyncio.to_thread(
                                _seam('append_canonical_message'),
                                conv_id,
                                "assistant",
                                chat_content,
                                user_id=user_id,
                                provider="dynamic-squad",
                                model=served_model,
                                metadata={"supremeai": response_data.get("supremeai")},
                            )
                        except Exception as exc:
                            logger.warning("Failed to persist assistant message (%s)", type(exc).__name__)
                            raise HTTPException(status_code=503, detail="Conversation storage unavailable") from exc
                    else:
                        raise HTTPException(status_code=503, detail="Conversation storage unavailable")

                # Streaming chunk generator for Kilo Code / IDEs
                # (Audit P0-5: removed the fake word-by-word re-simulation —
                # streaming clients are now served by the live upstream proxy
                # branch above, before any buffering happens.)
                trace.mark("upstream")
                trace.provider = provider
                trace.log()
                headers["Server-Timing"] = trace.server_timing()
                return JSONResponse(status_code=status, content=response_data, headers=headers)

            pool = _seam('squad').pools.get(provider)
            if pool:
                pool.report_injury(slot, status, call_latency)
            _seam('_adaptive_routes')["api-pool"].record(call_latency, success=False)

            logger.warning(f"Squad slot {slot.name} failed ({status}), failing over to next squad player...")

    _fallback_detail = "All sovereign AI providers and stealth relays are currently unavailable"
    if _relay_failure_detail:
        # বাংলা: relay ব্যর্থতার আসল কারণ (timeout/HTTP status) সৎভাবে surface হয়।
        _fallback_detail = f"{_fallback_detail}; last stealth relay failure: {_relay_failure_detail}"
    raise HTTPException(
        status_code=502,
        detail=_fallback_detail
    )

def _core_api_base() -> Optional[str]:
    """Core API base URL. Fail-closed: unset ⇒ None in production (no fake success)."""
    raw = os.getenv("CORE_API_URL", "").strip().rstrip("/")
    if raw:
        return raw
    env = os.getenv("ENVIRONMENT", os.getenv("ENV", "")).strip().lower()
    if env in ("production", "prod"):
        logger.error(
            "CORE_API_URL is not configured — the agent tool surface cannot reach "
            "core in production."
        )
        return None
    # Local development only (same policy as core/services/worker/main.py).
    return "http://localhost:8000"

async def _forward_agent_request(
    method: str,
    path: str,
    request: Request,
    body: Optional[dict] = None,
    timeout: float = 30.0,
) -> dict:
    """Forward one agent-tool request to core; never invent a result."""
    base = _seam('_core_api_base')()
    if base is None:
        raise HTTPException(
            status_code=503,
            detail="agent tool surface unavailable: CORE_API_URL is not configured",
        )
    import httpx

    headers = {"Accept": "application/json"}
    bearer = request.headers.get("authorization")
    if bearer:
        headers["Authorization"] = bearer
    core_key = request.headers.get("x-supremeai-key")
    if core_key:
        headers["X-SupremeAI-Key"] = core_key

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.request(method, f"{base}{path}", headers=headers, json=body)
    except httpx.HTTPError as exc:
        logger.error(f"agent tool proxy: core unreachable at {base}{path}: {type(exc).__name__}")
        raise HTTPException(
            status_code=503,
            detail=f"core API unreachable for agent tools ({type(exc).__name__})",
        )

    try:
        payload = resp.json()
    except ValueError:
        raise HTTPException(status_code=502, detail="core API returned a non-JSON agent response")

    if resp.status_code >= 500:
        raise HTTPException(
            status_code=502,
            detail="core API failed while handling the agent tool request",
        )
    if resp.status_code >= 400:
        detail = payload.get("detail") if isinstance(payload, dict) else payload
        raise HTTPException(status_code=resp.status_code, detail=detail)
    if not isinstance(payload, dict):
        raise HTTPException(status_code=502, detail="core API returned an unexpected agent payload")
    return payload

async def _fetch_untrusted_web_contexts(
    messages: Any,
    fetch_web_context: Any,
    fetch_url_context: Any,
) -> tuple[Any, Any]:
    """Run the web-grounding and URL-open context fetches concurrently.

    Both fetchers are independent ``to_thread`` jobs feeding untrusted
    context blocks, so a slow page scrape must never delay a fresh-info
    search (or vice versa). Each task fails open on its own: any problem
    means "no block", never a failed chat request.
    """
    web_task = asyncio.to_thread(fetch_web_context, messages) if fetch_web_context else None
    url_task = asyncio.to_thread(fetch_url_context, messages) if fetch_url_context else None
    if web_task is None and url_task is None:
        return None, None
    results = await asyncio.gather(
        *[t for t in (web_task, url_task) if t is not None], return_exceptions=True
    )
    # Positional map back: results cover only the submitted tasks, in order.
    if web_task is not None and url_task is not None:
        web_res, url_res = results[0], results[1]
    elif web_task is not None:
        web_res, url_res = results[0], None
    else:
        web_res, url_res = None, results[0]
    web_context = None if isinstance(web_res, BaseException) else web_res
    url_context = None if isinstance(url_res, BaseException) else url_res
    if isinstance(web_res, BaseException):
        logger.warning("Web grounding skipped (%s)", type(web_res).__name__)
    if isinstance(url_res, BaseException):
        logger.warning("URL open skipped (%s)", type(url_res).__name__)
    return web_context, url_context
