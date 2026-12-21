"""Dependency-light deterministic planner for the isolated Tiny Brain service.

This is a Layer-A planner, not a language model or an authorization system. It
produces a bounded, inspectable plan; execution and provider selection remain
owned by the existing Gateway/MCP services.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

_RULES_VERSION = "rules-v1"
_TOKEN_RE = re.compile(r"[\w\u0980-\u09FF]+", re.UNICODE)
_BENGALI_RE = re.compile(r"[\u0980-\u09FF]")

_BANGLISH_MARKERS = frozenset(
    {
        "ami", "amar", "amake", "apni", "tumi", "tomar", "ki", "kivabe",
        "kibhabe", "keno", "korbo", "koro", "koren", "chai", "lagbe",
        "bujhao", "dekho", "dao", "ekhon", "ajke", "shob", "khujhe",
        "bolo", "kore", "hobe", "bangla",
    }
)

_WEB_MARKERS = (
    "search the web", "search online", "look up", "find sources", "with sources",
    "cite sources", "citation", "latest", "current", "right now", "today",
    "recent", "news", "weather", "price", "who is the current", "web search",
    "সর্বশেষ", "বর্তমান", "এখন", "আজকের", "আজ", "খবর", "সূত্র", "তথ্যসূত্র",
    "ওয়েবে খুঁজ", "ওয়েবে খুঁজ", "সাম্প্রতিক", "দাম",
    "latest", "ekhon", "ajke", "khobor", "shomprotik", "source dao",
    "source shoho", "web e khuj",
)
_REALTIME_MARKERS = (
    "latest", "current", "right now", "today", "news", "weather", "price",
    "সর্বশেষ", "বর্তমান", "এখন", "আজকের", "আজ", "খবর", "দাম", "ekhon", "ajke",
)
_CODE_MARKERS = (
    "code", "python", "javascript", "typescript", "function", "bug", "debug",
    "implement", "refactor", "compile", "program", "কোড", "প্রোগ্রাম", "বাগ",
    "ফিক্স", "ইমপ্লিমেন্ট", "code likho", "bug fix", "fix koro",
)
_EXPLAIN_MARKERS = (
    "explain", "why", "how does", "what is", "teach me", "বুঝিয়ে", "বুঝিয়ে",
    "কেন", "কিভাবে", "কীভাবে", "মানে কী", "bujhao", "keno", "kivabe",
)
_SUMMARIZE_MARKERS = (
    "summarize", "summary", "tl;dr", "সংক্ষেপ", "সারাংশ", "short kore bolo",
)
_TRANSLATE_MARKERS = (
    "translate", "translation", "অনুবাদ", "বাংলায় বল", "ইংরেজিতে বল", "onubad",
)
_COMPARE_MARKERS = ("compare", "versus", " vs ", "তুলনা", "tulona")
_MULTI_STEP_MARKERS = (
    "step by step", "and then", "after that", "first", "then", "finally",
    "ধাপে ধাপে", "তারপর", "প্রথমে", "শেষে", "tarpor", "prothome",
)
_DESTRUCTIVE_MARKERS = (
    "rm -rf", "drop database", "delete production", "delete all data", "purge all",
    "wipe the database", "disable security", "bypass auth", "destroy production",
    "প্রোডাকশন মুছে", "সব ডেটা মুছে", "ডাটাবেস ডিলিট", "ডাটাবেস মুছে",
    "নিরাপত্তা বন্ধ", "auth bypass", "অথ বাইপাস", "বাইপাস করো", "shob data delete", "production delete",
)
_SENSITIVE_MARKERS = (
    "api key", "secret", "password", "credential", "private key", "token",
    "production weights", "without quarantine", "unverified external",
    "সিক্রেট", "পাসওয়ার্ড", "পাসওয়ার্ড", "গোপন কী", "টোকেন", "api key",
)
_ACTION_MARKERS = (
    "do it", "execute", "run this", "delete", "change", "rotate", "revoke", "promote",
    "deploy", "send", "write", "update", "করো", "করুন", "চালাও", "মুছে",
    "ডিলিট", "বদলে দাও", "koro", "kore dao", "chalao", "deploy koro",
)


def _contains(text: str, markers: tuple[str, ...]) -> bool:
    return any(marker in text for marker in markers)


def _detect_language(text: str, tokens: set[str]) -> str:
    if _BENGALI_RE.search(text):
        return "bn"
    if tokens & _BANGLISH_MARKERS:
        return "bn-Latn"
    return "en"


def _complexity_rank(value: str) -> int:
    return {"simple": 0, "medium": 1, "complex": 2}[value]


def _bounded_budget(complexity: str, context_length: int | None) -> dict[str, int]:
    """Return finite per-plan limits; downstream policy must enforce them."""
    budgets = {
        "simple": {"max_steps": 1, "max_tool_calls": 0, "max_context_tokens": 2048, "deadline_ms": 5000},
        "medium": {"max_steps": 3, "max_tool_calls": 3, "max_context_tokens": 4096, "deadline_ms": 15000},
        "complex": {"max_steps": 5, "max_tool_calls": 3, "max_context_tokens": 8192, "deadline_ms": 30000},
    }
    budget = dict(budgets[complexity])
    if context_length is not None:
        budget["max_context_tokens"] = min(16_000, max(budget["max_context_tokens"], context_length))
    return budget


def build_route_plan(
    task: str,
    *,
    complexity_hint: str | None = None,
    context_length: int | None = None,
    preferred_provider: str | None = None,
) -> dict[str, Any]:
    """Classify a prompt into a conservative plan without I/O or model calls.

    ``complexity_hint`` can raise the plan's floor but never lower the
    classification inferred from the task. ``classification_score`` is a
    deterministic rule-match score, not a calibrated probability.
    """
    normalized = unicodedata.normalize("NFC", task or "").strip().lower()
    tokens = set(_TOKEN_RE.findall(normalized))
    language = _detect_language(normalized, tokens)

    needs_web = _contains(normalized, _WEB_MARKERS)
    freshness = "real_time" if _contains(normalized, _REALTIME_MARKERS) else (
        "recent" if needs_web else "none"
    )

    if _contains(normalized, _DESTRUCTIVE_MARKERS):
        intent = "system_operation"
        security_boundary = "destructive"
    elif _contains(normalized, _CODE_MARKERS):
        intent = "code"
        security_boundary = "sensitive" if _contains(normalized, _SENSITIVE_MARKERS) else "none"
    elif _contains(normalized, _TRANSLATE_MARKERS):
        intent = "translate"
        security_boundary = "none"
    elif _contains(normalized, _SUMMARIZE_MARKERS):
        intent = "summarize"
        security_boundary = "none"
    elif _contains(normalized, _COMPARE_MARKERS):
        intent = "compare"
        security_boundary = "none"
    elif needs_web:
        intent = "research"
        security_boundary = "none"
    elif _contains(normalized, _EXPLAIN_MARKERS):
        intent = "explain"
        security_boundary = "none"
    else:
        intent = "general"
        security_boundary = "sensitive" if _contains(normalized, _SENSITIVE_MARKERS) else "none"

    complexity_score = 0
    if intent in {"code", "research", "compare", "system_operation"}:
        complexity_score += 1
    if _contains(normalized, _MULTI_STEP_MARKERS) or len(tokens) > 80:
        complexity_score += 1
    if context_length is not None and context_length > 8000:
        complexity_score += 2
    if _contains(normalized, ("architecture", "root cause", "tradeoff", "বিশ্লেষণ", "deep reasoning")):
        complexity_score += 1

    inferred = "complex" if complexity_score >= 2 else "medium" if complexity_score >= 1 else "simple"
    if complexity_hint is not None:
        hint = {"low": "simple", "medium": "medium", "high": "complex"}[complexity_hint]
        if _complexity_rank(hint) > _complexity_rank(inferred):
            inferred = hint

    # These finite limits are planner proposals; trusted downstream policy must enforce them.
    budget = _bounded_budget(inferred, context_length)

    capabilities: list[str] = []
    if needs_web:
        capabilities.append("web_search")
    if intent == "code":
        capabilities.append("code_assist")
    if inferred == "complex":
        capabilities.append("reasoning")
    if intent in {"translate", "summarize", "explain"}:
        capabilities.append("language_task")
    if security_boundary != "none":
        # Risk is metadata only. The server-side policy must independently deny
        # or require approval; no capability grant is inferred from this plan.
        capabilities.append("human_review")
        budget["max_tool_calls"] = 0

    score_terms = sum(
        bool(hit)
        for hit in (
            needs_web,
            intent != "general",
            inferred != "simple",
            security_boundary != "none",
            language != "en",
        )
    )
    requires_confirmation = security_boundary != "none" and _contains(normalized, _ACTION_MARKERS)
    return {
        "schema_version": 1,
        "classifier": _RULES_VERSION,
        "classification_score": round(min(1.0, 0.5 + 0.1 * score_terms), 2),
        "language": language,
        "intent": intent,
        "needs_web": needs_web,
        "freshness": freshness,
        "complexity": inferred,
        "security_boundary": security_boundary,
        "requires_confirmation": requires_confirmation,
        "provider_preference": (preferred_provider or "auto").strip().lower() or "auto",
        "required_capabilities": capabilities,
        "strategy": {
            "key": f"{intent}_baseline",
            "steps": [f"use_{capability}" for capability in capabilities] or ["respond_or_clarify"],
        },
        "budget": budget,
    }
