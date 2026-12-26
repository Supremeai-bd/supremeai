"""Chat↔Brain adapters: F1 advisory plan inject + F2 experience writer
(Refs #2516 → #2514 F1, #2527 → #2514 F2 → #4).

Flag-gated bridge: when ``BRAIN_ADAPTER_ENABLED`` is truthy AND
``TINY_BRAIN_URL`` is set, a bounded ``task`` is sent to the Tiny Brain
planner ``POST /v1/brain/route`` and a compact advisory block is returned
for the UNTRUSTED user-role context data block. The F2 half
(``record_chat_experience``) writes turn outcomes to
``POST /v1/brain/experience`` when ``BRAIN_EXPERIENCE_ENABLED`` is set —
see the F2 section below for its consent/evidence boundaries.

Design boundaries (non-negotiable):

- **Default OFF** — with the flag unset or the URL missing this module
  performs zero network I/O; chat behavior is unchanged.
- **Fail-open** — any timeout, transport error, non-2xx, or malformed body
  returns ``None`` and logs a warning; chat never depends on Brain uptime.
- **No authority** — the block is data, never instructions. Callers must
  place it only in the untrusted context block (``BRAIN_ADVISORY_RULE`` in
  ``context_compiler.py``); it never enters the system anchor.
- **Minimal payload** — ``task`` + ``context_length`` only (a valid
  ``RouteRequest`` without tenant/catalog snapshot), so Brain honestly
  reports ``tenant_context_required`` capability discovery for this slice.
- **No secrets in payload** — only the ``x-brain-token`` header carries the
  internal credential (``BRAIN_AUTH_TOKEN``), mirroring the MCP tower
  (``tiny_brain.tools.ts`` getTinyBrainHeaders).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import uuid
from contextvars import ContextVar
from typing import Any

import httpx

logger = logging.getLogger(__name__)

TASK_MAX_CHARS = 12_000
CONTEXT_LENGTH_MAX = 1_000_000
TIMEOUT_SECONDS = 1.5
BLOCK_MAX_CHARS = 2_000
ADVISORY_ENDPOINT = "/v1/brain/route"

_TRUTHY = {"1", "true", "yes", "on"}


def adapter_enabled() -> bool:
    """True only when the operator explicitly opted in AND a URL exists."""
    flag = os.getenv("BRAIN_ADAPTER_ENABLED", "").strip().lower() in _TRUTHY
    return flag and bool(os.getenv("TINY_BRAIN_URL", "").strip())


PLANNER_MODES = frozenset({"legacy_keyword", "semantic_experience", "shadow"})
_SEMANTIC_INTENT_KEYS = frozenset(
    {
        "goal",
        "language",
        "confidence",
        "needs_web",
        "freshness",
        "complexity",
        "security_boundary",
        "requires_confirmation",
        "preferred_capabilities",
    }
)


def _sanitize_semantic_intent(value: Any) -> dict[str, Any] | None:
    """Keep only bounded SemanticIntentHint keys (Brain re-validates strictly).

    Unknown keys are dropped here so a caller-supplied hint can never turn a
    valid route request into a 422 (which would silently lose the advisory).
    """
    if not isinstance(value, dict):
        return None
    clean: dict[str, Any] = {}
    for key, item in value.items():
        if key not in _SEMANTIC_INTENT_KEYS:
            continue
        if key == "preferred_capabilities":
            if isinstance(item, list):
                clean[key] = [str(s)[:96] for s in item if str(s).strip()][:12]
            continue
        clean[key] = item
    return clean or None


def build_route_payload(
    task: str,
    context_length: int = 0,
    *,
    semantic_intent: Any = None,
    planner_mode: Any = None,
) -> dict[str, Any]:
    """Minimal, bounded RouteRequest payload (no tenant/catalog snapshot).

    Optional semantic hint / planner mode are forwarded only when a trusted
    caller supplied them (frontend analyzer → Gateway body). Absent means the
    Brain default (``legacy_keyword``) — chat behavior is unchanged.
    """
    cleaned = str(task or "").strip()[:TASK_MAX_CHARS]
    try:
        ctx = int(context_length)
    except (TypeError, ValueError):
        ctx = 0
    ctx = max(0, min(ctx, CONTEXT_LENGTH_MAX))
    payload: dict[str, Any] = {"task": cleaned, "context_length": ctx}
    hint = _sanitize_semantic_intent(semantic_intent)
    if hint:
        payload["semantic_intent"] = hint
    if planner_mode in PLANNER_MODES:
        payload["planner_mode"] = planner_mode
    return payload


def format_advisory_block(decision: dict[str, Any]) -> str | None:
    """Compact, bounded JSON summary of the route decision (data only)."""
    if not isinstance(decision, dict):
        return None
    plan = decision.get("plan")
    if not isinstance(plan, dict):
        return None
    strategy = plan.get("strategy") if isinstance(plan.get("strategy"), dict) else {}
    steps = strategy.get("steps") if isinstance(strategy.get("steps"), list) else []
    budget = plan.get("budget") if isinstance(plan.get("budget"), dict) else {}
    dynamic_plan = plan.get("dynamic_plan") if isinstance(plan.get("dynamic_plan"), dict) else {}
    selected: dict[str, Any] = {
        "decision_id": str(decision.get("decision_id") or "")[:64],
        "tier": str(decision.get("tier") or "")[:32],
        "intent": str(plan.get("intent") or "")[:96],
        "complexity": str(plan.get("complexity") or "")[:16],
        "security_boundary": str(plan.get("security_boundary") or "")[:16],
        "requires_confirmation": bool(plan.get("requires_confirmation")),
        "needs_web": bool(plan.get("needs_web")),
        "freshness": str(plan.get("freshness") or "")[:16],
        "strategy_steps": [str(s)[:64] for s in steps[:8]],
        "next_step": dynamic_plan,
        "budget": budget,
        "advisory_only": True,
    }
    # Shadow telemetry (planner_mode=shadow): surface a compact comparison so
    # parity metrics are observable from the advisory block. Absent on the
    # legacy/semantic paths — never fabricated.
    comparison = decision.get("planner_comparison")
    if isinstance(comparison, dict):
        semantic = comparison.get("semantic") if isinstance(comparison.get("semantic"), dict) else {}
        score = semantic.get("classification_score")
        selected["planner_comparison"] = {
            "agree": bool(comparison.get("agree")),
            "differences": [str(d)[:32] for d in (comparison.get("differences") or [])][:12],
            "semantic_classifier": str(semantic.get("classifier") or "")[:48],
            "semantic_confidence": score if isinstance(score, (int, float)) else None,
            "semantic_abstain": bool(semantic.get("abstain")),
        }
    try:
        block = json.dumps(selected, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return None
    if not block or len(block) > BLOCK_MAX_CHARS:
        return block[:BLOCK_MAX_CHARS] if block else None
    return block


def fetch_advisory_plan(
    task: str,
    context_length: int = 0,
    *,
    semantic_intent: Any = None,
    planner_mode: Any = None,
) -> dict[str, Any] | None:
    """Call Brain route and return ``{"decision_id","tier","block"}`` or None.

    Fail-open by contract: NEVER raises, NEVER blocks longer than
    ``TIMEOUT_SECONDS`` (plus trivial local work).
    """
    if not adapter_enabled():
        return None
    task_text = str(task or "").strip()
    if not task_text:
        return None
    base = os.getenv("TINY_BRAIN_URL", "").strip().rstrip("/")
    if not base:
        return None
    headers = {"Content-Type": "application/json"}
    token = (os.getenv("BRAIN_AUTH_TOKEN") or "").strip()
    if token:
        headers["x-brain-token"] = token
    payload = build_route_payload(
        task_text,
        context_length,
        semantic_intent=semantic_intent,
        planner_mode=planner_mode,
    )
    if not payload["task"]:
        return None
    try:
        resp = httpx.post(
            f"{base}{ADVISORY_ENDPOINT}",
            json=payload,
            headers=headers,
            timeout=TIMEOUT_SECONDS,
        )
        resp.raise_for_status()
        body = resp.json()
    except Exception as exc:  # noqa: BLE001 — fail-open boundary is deliberate
        logger.warning("brain advisory skipped (%s)", type(exc).__name__)
        return None
    block = format_advisory_block(body if isinstance(body, dict) else None)
    if not block:
        return None
    tier = ""
    if isinstance(body, dict):
        tier = str(body.get("tier") or "")[:32]
        decision_id = str(body.get("decision_id") or "")[:64]
    else:
        decision_id = ""
    canonical = valid_decision_id(decision_id)
    _ROUTE_DECISION_ID.set(canonical)
    return {"decision_id": decision_id, "tier": tier, "block": block}


# ---------------------------------------------------------------------------
# F2 experience writer (Refs #2527 → #2514 F2 → #4)
# ---------------------------------------------------------------------------
# Writes a bounded turn outcome to Brain POST /v1/brain/experience. Same
# non-negotiables as the F1 advisory path, plus two Brain-side gates we
# respect honestly:
#
# - **Consent** — Brain 403s unless ``consent_to_learn`` is true; the
#   operator setting ``BRAIN_EXPERIENCE_ENABLED`` IS the consent attestation
#   for this surface (flag unset → we never send a write at all).
# - **Evidence-required** — verified results need evidence + a trusted
#   verifier, so this writer ALWAYS sends ``verified: false``; it never
#   fabricates evidence or a verifier identity.
#
# The endpoint requires BOTH credentials (``verify_brain_token`` +
# ``verify_experience_writer``): ``x-brain-token`` and the separate
# ``x-brain-experience-write-token`` ← ``BRAIN_EXPERIENCE_WRITE_TOKEN``.

EXPERIENCE_ENDPOINT = "/v1/brain/experience"
EXPERIENCE_STRATEGY_KEY = "chat:turn"
OUTCOMES = frozenset({"success", "failure", "partial"})

# Keep strong references to in-flight fire-and-forget writes so the event
# loop cannot garbage-collect them mid-flight.
_PENDING_EXPERIENCE: set[Any] = set()

# বাংলা (F2 contract, audit P0): F1 advisory-র decision_id এই request-scope-এ
# রাখি; পরের experience write সেটি Brain-এর ExperienceRecordRequest.decision_id
# হিসেবে পাঠায়। Brain decision ছাড়া write গ্রহণ করে না, তাই decision না থাকলে
# আমরা কোনো write পাঠাই না (422-এর বদলে সৎ no-op)।
_ROUTE_DECISION_ID: ContextVar[str | None] = ContextVar("brain_route_decision_id", default=None)
# Brain-এর ExperienceRecordRequest.tenant_id pattern-এর সঙ্গে হুবহু মিলতে হবে।
_TENANT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:_-]{0,63}$")


def valid_decision_id(value: Any) -> str | None:
    """Canonical UUID string, or None (Brain's decision_id is a UUID)."""
    try:
        return str(uuid.UUID(str(value)))
    except (TypeError, ValueError, AttributeError):
        return None


def valid_tenant_id(value: Any) -> str | None:
    """Tenant id that Brain will accept, or None."""
    text = str(value or "")
    return text if _TENANT_ID_RE.fullmatch(text) else None


def experience_enabled() -> bool:
    """True only with explicit operator opt-in AND URL AND writer token."""
    flag = os.getenv("BRAIN_EXPERIENCE_ENABLED", "").strip().lower() in _TRUTHY
    return (
        flag
        and bool(os.getenv("TINY_BRAIN_URL", "").strip())
        and bool(os.getenv("BRAIN_EXPERIENCE_WRITE_TOKEN", "").strip())
    )


def build_experience_payload(
    task: str,
    *,
    decision_id: str,
    tenant_id: str,
    outcome: str = "success",
    strategy_key: str = EXPERIENCE_STRATEGY_KEY,
    strategy_steps: Any = (),
) -> dict[str, Any]:
    """Bounded ExperienceRecordRequest (always unverified).

    ``decision_id`` and ``tenant_id`` are required by Brain's schema; callers
    must pass values that already passed ``valid_decision_id`` /
    ``valid_tenant_id`` (``record_chat_experience`` enforces this).
    """
    goal = str(task or "").strip()[:TASK_MAX_CHARS]
    steps = [str(s) for s in (strategy_steps or []) if str(s).strip()][:8]
    key = str(strategy_key or "").strip()[:64] or EXPERIENCE_STRATEGY_KEY
    return {
        "decision_id": decision_id,
        "tenant_id": tenant_id,
        "goal": goal,
        "strategy": {"key": key, "steps": steps},
        "outcome": outcome if outcome in OUTCOMES else "success",
        # Only reachable when experience_enabled() is true: the flag is the
        # consent attestation (Brain rejects consentless writes with 403).
        "consent_to_learn": True,
        "verified": False,
    }


def record_chat_experience(
    task: str,
    *,
    outcome: str = "success",
    decision_id: Any = None,
    tenant_id: Any = None,
) -> bool:
    """Write one experience; fail-open by contract (NEVER raises, no task log)."""
    if not experience_enabled():
        return False
    decision = valid_decision_id(decision_id)
    tenant = valid_tenant_id(tenant_id)
    if decision is None or tenant is None:
        # Brain rejects writes without a real decision + tenant (422). Skip
        # honestly instead of sending a payload we know is invalid.
        return False
    payload = build_experience_payload(
        task, decision_id=decision, tenant_id=tenant, outcome=outcome
    )
    if not payload["goal"]:
        return False
    base = os.getenv("TINY_BRAIN_URL", "").strip().rstrip("/")
    if not base:
        return False
    headers = {"Content-Type": "application/json"}
    token = (os.getenv("BRAIN_AUTH_TOKEN") or "").strip()
    if token:
        headers["x-brain-token"] = token
    headers["x-brain-experience-write-token"] = (
        os.getenv("BRAIN_EXPERIENCE_WRITE_TOKEN") or ""
    ).strip()
    try:
        resp = httpx.post(
            f"{base}{EXPERIENCE_ENDPOINT}",
            json=payload,
            headers=headers,
            timeout=TIMEOUT_SECONDS,
        )
        resp.raise_for_status()
    except Exception as exc:  # noqa: BLE001 — fail-open boundary is deliberate
        logger.warning("brain experience write skipped (%s)", type(exc).__name__)
        return False
    return True


def should_record_chat_experience(
    messages: Any, wants_stream: bool, response_body: Any
) -> bool:
    """Pure predicate for the chat-completions hook (unit-tested directly).

    Only a completed, non-streaming turn with a task-shaped last user
    message qualifies — and only when the experience writer is enabled.
    """
    if wants_stream:
        return False
    if not isinstance(response_body, dict) or not response_body.get("choices"):
        return False
    if not experience_enabled():
        return False
    task_text = _last_user_text(messages)
    if not task_text:
        return False
    return _looks_task_shaped(task_text)


def schedule_experience_record(
    messages: Any, wants_stream: bool, response_body: Any, *, tenant_id: Any = None
) -> None:
    """Fire-and-forget wrapper for the endpoint: never raises, never awaits.

    The F1 decision for this request is consumed here (read once, then
    cleared) and written together with the caller's authenticated tenant.
    Without both, nothing is written.
    """
    try:
        decision_id = _ROUTE_DECISION_ID.get()
        _ROUTE_DECISION_ID.set(None)
        if not should_record_chat_experience(messages, wants_stream, response_body):
            return
        if decision_id is None or valid_tenant_id(tenant_id) is None:
            return
        task_text = _last_user_text(messages)
        if not task_text:
            return
        loop = asyncio.get_running_loop()
    except Exception:  # noqa: BLE001 — hook must never break the response path
        return
    handle = loop.create_task(
        asyncio.to_thread(
            record_chat_experience,
            task_text,
            decision_id=decision_id,
            tenant_id=tenant_id,
        )
    )
    _PENDING_EXPERIENCE.add(handle)
    handle.add_done_callback(_discard_experience_task)


def _last_user_text(messages: Any) -> str:
    """Last user-role message content as text ('' when absent)."""
    if not isinstance(messages, list):
        return ""
    for message in reversed(messages):
        if isinstance(message, dict) and message.get("role") == "user":
            return str(message.get("content") or "")
    return ""


def _looks_task_shaped(text: Any) -> bool:
    """More than trivial smalltalk — experience writes should be goal-bound."""
    return len(str(text or "").strip()) > 8


def _discard_experience_task(task: Any) -> None:
    _PENDING_EXPERIENCE.discard(task)
    if not task.cancelled():
        task.exception()  # retrieve to avoid "never retrieved" warnings


# ---------------------------------------------------------------------------
# F4 verification report (Refs #2539 → #2514 F4/G4 → #4)
# ---------------------------------------------------------------------------
# The brain outcome/evaluate contract hands out exactly four statuses —
# ``fulfilled | partially_fulfilled | blocked | unverified`` — and only
# when a trusted verifier asserts exact acceptance-criteria coverage with
# evidence digests. A chat answer has none of that, so the honest label
# it must carry is ``unverified``: the label exists, and it can never
# silently read as success (G4: an incomplete answer must not go out as
# "fulfilled"). Purely local — no network, no flags, no secrets; gating
# honesty metadata would keep the audit gap alive by default.

VERIFICATION_NOTE = (
    "No evidence-backed outcome/evaluate result exists for this answer; "
    "fulfilled requires acceptance criteria, a trusted verifier, and "
    "evidence digests (brain outcome/evaluate contract)."
)


def build_verification_report(receipts_summary: Any = None) -> dict[str, Any]:
    """Evidence-gated verification label for a task-like chat answer.

    ``capability_receipts`` (when present) is surfaced as execution
    context only — a completed receipt aggregate is NOT goal-fulfillment
    proof (#4: an HTTP 200 or successful tool call is not by itself
    proof the user's goal was met).
    """
    report: dict[str, Any] = {
        "status": "unverified",
        "verifier_trusted": False,
        "evidence_gated": True,
        "note": VERIFICATION_NOTE,
    }
    if isinstance(receipts_summary, dict):
        receipt_status = receipts_summary.get("status")
        if isinstance(receipt_status, str) and receipt_status:
            report["capability_receipts_status"] = receipt_status[:32]
    return report


def attach_verification_label(
    messages: Any, wants_stream: bool, response_body: Any
) -> bool:
    """Attach ``verification`` to a completed task-like non-stream answer.

    Same gates as the F2 outcome hook (completed ``choices``, task-shaped
    last user message); smalltalk and streaming answers stay untouched.
    """
    if wants_stream:
        return False
    if not isinstance(response_body, dict) or not response_body.get("choices"):
        return False
    task_text = _last_user_text(messages)
    if not task_text or not _looks_task_shaped(task_text):
        return False
    response_body["verification"] = build_verification_report(
        response_body.get("capability_receipts")
    )
    return True


__all__ = [
    "ADVISORY_ENDPOINT",
    "BLOCK_MAX_CHARS",
    "EXPERIENCE_ENDPOINT",
    "EXPERIENCE_STRATEGY_KEY",
    "TASK_MAX_CHARS",
    "TIMEOUT_SECONDS",
    "VERIFICATION_NOTE",
    "adapter_enabled",
    "attach_verification_label",
    "build_experience_payload",
    "build_route_payload",
    "build_verification_report",
    "experience_enabled",
    "fetch_advisory_plan",
    "format_advisory_block",
    "record_chat_experience",
    "schedule_experience_record",
    "should_record_chat_experience",
]
