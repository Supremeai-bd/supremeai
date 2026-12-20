"""F1 Chat↔Brain advisory adapter (Refs #2516 → #2514 F1 → #4).

Flag-gated bridge: when ``BRAIN_ADAPTER_ENABLED`` is truthy AND
``TINY_BRAIN_URL`` is set, a bounded ``task`` is sent to the Tiny Brain
planner ``POST /v1/brain/route`` and a compact advisory block is returned
for the UNTRUSTED user-role context data block.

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

import json
import logging
import os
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


def build_route_payload(task: str, context_length: int = 0) -> dict[str, Any]:
    """Minimal, bounded RouteRequest payload (no tenant/catalog snapshot)."""
    cleaned = str(task or "").strip()[:TASK_MAX_CHARS]
    try:
        ctx = int(context_length)
    except (TypeError, ValueError):
        ctx = 0
    ctx = max(0, min(ctx, CONTEXT_LENGTH_MAX))
    return {"task": cleaned, "context_length": ctx}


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
    try:
        block = json.dumps(selected, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return None
    if not block or len(block) > BLOCK_MAX_CHARS:
        return block[:BLOCK_MAX_CHARS] if block else None
    return block


def fetch_advisory_plan(task: str, context_length: int = 0) -> dict[str, Any] | None:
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
    payload = build_route_payload(task_text, context_length)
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
    return {"decision_id": decision_id, "tier": tier, "block": block}


__all__ = [
    "ADVISORY_ENDPOINT",
    "BLOCK_MAX_CHARS",
    "TASK_MAX_CHARS",
    "TIMEOUT_SECONDS",
    "adapter_enabled",
    "build_route_payload",
    "fetch_advisory_plan",
    "format_advisory_block",
]
