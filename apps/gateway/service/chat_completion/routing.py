"""routing slice of gateway.service.chat_completion — moved verbatim (E1 split, #2081)."""
from __future__ import annotations

import logging
import os
import re
from typing import Any

from . import _seam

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
