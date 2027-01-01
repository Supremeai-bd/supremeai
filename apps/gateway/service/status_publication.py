"""status_publication.py — public status payload contracts for the SupremeAI
unified gateway (#1729).

Splits the former single health_check() payload (which leaked operator-grade
fleet detail on every public probe route) into three tiers:

  - public root (GET /): exactly the four consumer-relevant fields
  - liveness probes (GET /health, /healthz, /api/health, /api/v1/health,
    /v1/health): HTTP-200 probe fields only — the documented consumer contract
    (docs/CONSUMERS.md) branches on HTTP status, not body fields, and the
    SEQ453 watchdog + federation CI consume status/chat_ready semantics,
    which are preserved
  - readiness/capability probe (GET /readyz): HTTP-200/503 capability signal
    only — status + chat_ready + timestamp (plus a generic reason on 503).
    #1902: the Oct-23 loud-failure design shipped the stealth posture block
    (stealth_dns detail + stealth_priority1_configured) unauthenticated;
    the 503-on-unresolvable semantics are preserved via status code, the
    posture detail moved behind the operator gate (/internal/status)
  - operator fleet detail (GET /internal/status, GET /webhook/scout/status):
    full inventory behind the strict key gate (_require_operator_key in
    service/app.py — no guest pass-through, fail-closed)

stdlib-only and import-safe without fastapi so the payload contracts are
unit-testable offline (tests/test_status_publication.py).
"""

from __future__ import annotations

import pathlib

PUBLIC_ROOT_FIELDS: tuple[str, ...] = ("status", "service_name", "version", "chat_ready")
LIVENESS_FIELDS: tuple[str, ...] = ("status", "service_name", "version", "chat_ready", "timestamp")

# বাংলা মন্তব্য (#1044): ভার্সন-একক-উৎস (SSOT) — রিপো-রুটের VERSION ফাইল।
# আগে হার্ডকোড "2.0.0" আর রুটের VERSION ফাইল (1.6.0) পরস্পরবিরোধী দুই সত্য-উৎস ছিল;
# এখন প্রতিটি public status পেলোড ফাইল থেকে পড়ে — VERSION অনুপস্থিত/অপাঠ্য হলে
# শেষ-পরিচিত মানে fallback (fail-soft, কোনো নীরব নতুন সত্য-উৎস নয়)।
# Q2 (2026-12-28): fallback-ও SSOT-এর সাথে align — নতুন ড্রিফট-উৎস নয় (ops/ci/sync_versions.py গেট)।
_FALLBACK_VERSION = "2.5.19"


def resolve_version() -> str:
    """রিপো-রুট VERSION ফাইল থেকে ভার্সন পড়ে; ব্যর্থ হলে fallback ফেরত দেয়।

    stdlib-only রাখা হয়েছে — মডিউল-চুক্তি ("import-safe without fastapi")
    অক্ষত; ব্যর্থতা কখনো উঠে আসে না (probe পথ কখনো ভাঙবে না), শুধু fallback।
    """
    try:
        # বাংলা: gateway/service/status_publication.py → parents[2] = রিপো-রুট
        root = pathlib.Path(__file__).resolve().parents[2]
        text = (root / "VERSION").read_text(encoding="utf-8").strip()
        if text:
            return text
    except (OSError, ValueError):
        pass
    return _FALLBACK_VERSION


# Recon-relevant fields that must never appear on an unauthenticated surface (#1729):
# capacity, provider topology, stealth infrastructure posture, internal naming
# conventions and cooldown/captcha states.
OPERATOR_ONLY_FIELDS: tuple[str, ...] = (
    "total_keys",
    "total_healthy_keys",
    "stealth_priority1_configured",
    "stealth_dns",
    "web_sessions_active",
    "web_session_status",
    "webhook_scout",
    "telegram_webhook_configured",
    "active_providers",
    # Per-provider fleet map incl. per-slot bench forensics (#3246): lives ONLY
    # on the key-gated /internal/status; listed here so assert_no_operator_fields
    # structurally blocks it from ever drifting back to the public probes.
    "provider_detail",
    # Where the web engines dispatch, and which env var said so: a relay base
    # URL is infrastructure, not something a public liveness probe may name.
    "web_transport",
)


def build_public_root_payload(
    status: str = "healthy",
    service_name: str = "supremeai-api",
    version: str | None = None,
    chat_ready: bool = False,
) -> dict:
    """Exactly the four public fields of the consumer contract (HTTP 200 unchanged).

    বাংলা মন্তব্য (#1044): version None দিলে VERSION ফাইল থেকে resolve হয় —
    কলার-সাইটের হার্ডকোড আর ড্রিফট করতে পারবে না।
    """
    return {
        "status": status,
        "service_name": service_name,
        "version": version or resolve_version(),
        "chat_ready": bool(chat_ready),
    }


def build_liveness_payload(
    status: str,
    service_name: str,
    version: str,
    chat_ready: bool,
    timestamp: str,
) -> dict:
    """200-OK liveness probe body: watchdog-consumed semantics preserved, no fleet detail."""
    return {
        "status": status,
        "service_name": service_name,
        "version": version,
        "chat_ready": bool(chat_ready),
        "timestamp": timestamp,
    }


def build_readiness_payload(
    status: str,
    chat_ready: bool,
    timestamp: str,
    reason: str | None = None,
) -> dict:
    """Capability-probe body (#1902): capability signal without infra posture.

    200-ready carries exactly (status, chat_ready, timestamp); 503-degraded
    adds one generic `reason` (no env-var names, no host resolution detail —
    operators read the stealth_dns block behind /internal/status). Guarded by
    assert_no_operator_fields so a future posture field cannot silently
    re-appear here (same structural guarantee as the root/liveness tiers).
    """
    payload: dict = {
        "status": status,
        "chat_ready": bool(chat_ready),
        "timestamp": timestamp,
    }
    if reason:
        payload["reason"] = reason
    return assert_no_operator_fields(payload)


def assert_no_operator_fields(payload: dict) -> dict:
    """Guard: raise if any operator-only field leaks into a public payload.

    Called by every public status handler so a future field added to the fleet
    payload cannot silently re-appear on the public surface (the #1729 drift
    class made structural, not procedural).
    """
    leaked = sorted(set(payload) & set(OPERATOR_ONLY_FIELDS))
    if leaked:
        raise ValueError(f"operator-only fields leaked into public payload: {leaked}")
    return payload
