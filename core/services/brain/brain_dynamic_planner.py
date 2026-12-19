"""Bounded, advisory capability ranking and failure adaptation for Tiny Brain.

This is deliberately not an executor. Catalog descriptions are treated as
untrusted text and used only for lexical relevance ranking; Tower/Gateway must
revalidate the live contract, authorization, approvals, and every invocation.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

try:
    from .brain_capability_contract import DiscoveredCapability
except ImportError:  # Isolated Docker runtime imports this module top-level.
    from brain_capability_contract import DiscoveredCapability

_TOKEN_RE = re.compile(r"[\w-]+", re.UNICODE)
_STOP_WORDS = frozenset(
    [
        "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "for",
        "from", "how", "i", "in", "is", "it", "me", "my", "of", "on", "or",
        "please", "the", "this", "to", "with", "you", "your", "চাই", "করুন",
        "করে", "করো", "কি", "এবং", "একটা", "এটা", "আমার", "আমাকে", "জন্য", "হবে",
    ]
)
_MAX_ADAPTATIONS = 2


class PreviousCapabilityAttempt(BaseModel):
    """A bounded, untrusted observation summary from the Gateway caller."""

    model_config = ConfigDict(extra="forbid")

    capability_name: str = Field(..., min_length=1, max_length=96, pattern=r"^[A-Za-z0-9_-]+$")
    outcome: Literal["success", "failure", "partial"]
    evidence_ref: str | None = Field(None, pattern=r"^[a-fA-F0-9]{64}$")


class DynamicPlanStep(BaseModel):
    step_id: str
    capability_name: str
    risk: Literal["read", "write", "destructive"]
    expected_observation: Literal["gateway_structured_result"] = "gateway_structured_result"
    depends_on: list[str] = Field(default_factory=list, max_length=5)
    approval_required: bool


class DynamicPlan(BaseModel):
    schema_version: Literal[1] = 1
    status: Literal[
        "proposed",
        "approval_required",
        "clarification_required",
        "awaiting_verification",
        "blocked",
        "no_match",
    ]
    execution_authorized: Literal[False] = False
    execution_boundary: Literal["gateway_mcp_only"] = "gateway_mcp_only"
    steps: list[DynamicPlanStep] = Field(default_factory=list, max_length=1)
    alternatives: list[str] = Field(default_factory=list, max_length=3)
    adaptation_count: int = Field(0, ge=0, le=_MAX_ADAPTATIONS)
    max_adaptations: Literal[2] = _MAX_ADAPTATIONS
    budget: dict[str, int]
    dependency_note: str = (
        "The catalog currently exposes input schemas only; do not infer data dependencies. "
        "Gateway reasoning must establish any dependency before execution."
    )
    note: str = (
        "Advisory proposal only. Revalidate the current catalog, caller permissions, "
        "risk, approvals, inputs, and budgets in Tower/Gateway before every action."
    )


def _terms(text: str) -> set[str]:
    normalized = unicodedata.normalize("NFC", text or "").lower()
    return {
        token
        for token in _TOKEN_RE.findall(normalized)
        if len(token) >= 2 and token not in _STOP_WORDS and not token.isdecimal()
    }


def build_dynamic_plan(
    *,
    goal: str,
    capabilities: list[DiscoveredCapability],
    budget: dict[str, int],
    requires_confirmation: bool,
    security_boundary: str,
    previous_attempts: list[PreviousCapabilityAttempt] | None = None,
) -> DynamicPlan:
    """Rank only the caller-filtered snapshot and suggest at most one next step."""
    live_names = {capability.name for capability in capabilities}
    attempts = [
        item
        for item in (previous_attempts or [])
        if item.capability_name in live_names
    ][-_MAX_ADAPTATIONS:]
    attempt_names = {item.capability_name for item in attempts}

    if security_boundary == "destructive" or requires_confirmation or budget.get("max_tool_calls", 0) <= 0:
        return DynamicPlan(
            status="approval_required",
            adaptation_count=min(len(attempts), _MAX_ADAPTATIONS),
            budget={**budget, "max_tool_calls": 0},
        )
    if any(item.outcome == "success" for item in attempts):
        return DynamicPlan(
            status="awaiting_verification",
            adaptation_count=min(len(attempts), _MAX_ADAPTATIONS),
            budget=budget,
        )
    if attempts and attempts[-1].outcome == "partial":
        return DynamicPlan(
            status="clarification_required",
            adaptation_count=min(len(attempts), _MAX_ADAPTATIONS),
            budget=budget,
        )
    if len(attempts) >= _MAX_ADAPTATIONS:
        return DynamicPlan(
            status="blocked",
            adaptation_count=_MAX_ADAPTATIONS,
            budget=budget,
        )

    goal_terms = _terms(goal)
    ranked: list[tuple[int, str, DiscoveredCapability]] = []
    for capability in capabilities:
        if capability.name in attempt_names:
            continue
        metadata = " ".join(
            [capability.name, capability.domain, capability.summary, capability.description]
            + [
                " ".join((key, field.type, field.description or ""))
                for key, field in capability.parameters.items()
            ]
        )
        score = len(goal_terms & _terms(metadata))
        if score:
            ranked.append((score, capability.name, capability))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    if not ranked:
        return DynamicPlan(
            status="blocked" if attempts else "no_match",
            adaptation_count=min(len(attempts), _MAX_ADAPTATIONS),
            budget=budget,
        )

    _score, _name, selected = ranked[0]
    needs_approval = selected.risk != "read"
    alternatives = [name for _rank, name, _capability in ranked[1:4]]
    return DynamicPlan(
        status="approval_required" if needs_approval else "proposed",
        steps=[
            DynamicPlanStep(
                step_id="step-1",
                capability_name=selected.name,
                risk=selected.risk,
                approval_required=needs_approval,
            )
        ],
        alternatives=alternatives,
        adaptation_count=min(len(attempts), _MAX_ADAPTATIONS),
        budget=budget,
    )
