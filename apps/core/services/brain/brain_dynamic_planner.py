"""Bounded, advisory capability ranking and schema-linked planning.

This is deliberately not an executor. Catalog descriptions are untrusted text
and used only for lexical relevance; dependency links require an exact field-name
and type match in registered input/output schemas. Tower/Gateway must still
revalidate every contract, permission, approval, input, and invocation.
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

# বাংলা মন্তব্য: Python \w-তে বাংলা স্বরচিহ্ন/যুক্তবর্ণ (\u0980-\u09ff combining marks) বাদ পড়ে;
# তাই বাংলা শব্দ অক্ষত রাখতে \u0980-\u09ff রেঞ্জ যুক্ত করা হয়েছে।
_TOKEN_RE = re.compile(r"[\w\u0980-\u09ff-]+", re.UNICODE)
_STOP_WORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "for",
        "from", "how", "i", "in", "is", "it", "me", "my", "of", "on", "or",
        "please", "the", "this", "to", "with", "you", "your", "চাই", "করুন",
        "করে", "করো", "কি", "এবং", "একটা", "এটা", "আমার", "আমাকে", "জন্য", "হবে",
    }
)
_MAX_ADAPTATIONS = 2
_MAX_PLAN_STEPS = 3
_MAX_OBSERVED_ATTEMPTS = 3


class PreviousCapabilityAttempt(BaseModel):
    """A bounded, untrusted observation summary from the Gateway caller."""

    model_config = ConfigDict(extra="forbid")

    capability_name: str = Field(..., min_length=1, max_length=96, pattern=r"^[A-Za-z0-9_-]+$")
    outcome: Literal["success", "failure", "partial"]
    evidence_ref: str | None = Field(None, pattern=r"^[a-fA-F0-9]{64}$")


class ReplanBudget(BaseModel):
    max_steps: int = Field(..., ge=0, le=5)
    max_tool_calls: int = Field(..., ge=0, le=3)
    deadline_ms: int = Field(30_000, ge=0, le=30_000)


class DynamicPlanInputBinding(BaseModel):
    input_name: str = Field(..., min_length=1, max_length=96)
    from_step: str = Field(..., min_length=1, max_length=16)
    output_name: str = Field(..., min_length=1, max_length=96)


class DynamicPlanStep(BaseModel):
    step_id: str
    capability_name: str
    risk: Literal["read", "write", "destructive"]
    expected_observation: Literal["gateway_structured_result"] = "gateway_structured_result"
    expected_evidence: Literal["gateway_result_validated_against_live_contract"] = (
        "gateway_result_validated_against_live_contract"
    )
    required_inputs: list[str] = Field(default_factory=list, max_length=32)
    input_bindings: list[DynamicPlanInputBinding] = Field(default_factory=list, max_length=32)
    expected_outputs: list[str] = Field(default_factory=list, max_length=16)
    depends_on: list[str] = Field(default_factory=list, max_length=3)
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
    steps: list[DynamicPlanStep] = Field(default_factory=list, max_length=_MAX_PLAN_STEPS)
    alternatives: list[str] = Field(default_factory=list, max_length=3)
    adaptation_count: int = Field(0, ge=0, le=_MAX_ADAPTATIONS)
    max_adaptations: Literal[2] = _MAX_ADAPTATIONS
    budget: dict[str, int]
    dependency_note: str = (
        "Dependencies are proposals from exact input/output field-name and type matches. "
        "Output schemas are untrusted metadata; Gateway must verify live contracts and data mapping."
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


def _schema_bindings(
    source: DiscoveredCapability,
    target: DiscoveredCapability,
) -> list[tuple[str, str]]:
    """Return (target input, source output) for exact, type-compatible fields."""
    outputs = {
        name: (field.type.casefold(), field.required)
        for name, field in source.outputs.items()
    }
    bindings: list[tuple[str, str]] = []
    for input_name, input_field in target.parameters.items():
        output = outputs.get(input_name)
        if not input_field.required or output is None:
            continue
        output_type, output_is_required = output
        input_type = input_field.type.casefold()
        if output_is_required and input_type != "unknown" and output_type == input_type:
            bindings.append((input_name, input_name))
    return bindings


def _step(
    capability: DiscoveredCapability,
    *,
    step_id: str,
    dependencies: list[str],
    bindings: list[DynamicPlanInputBinding],
) -> DynamicPlanStep:
    return DynamicPlanStep(
        step_id=step_id,
        capability_name=capability.name,
        risk=capability.risk,
        required_inputs=[name for name, field in capability.parameters.items() if field.required][:32],
        input_bindings=bindings[:32],
        expected_outputs=list(capability.outputs)[:16],
        depends_on=dependencies[:3],
        approval_required=capability.risk != "read",
    )


def build_dynamic_plan(
    *,
    goal: str,
    capabilities: list[DiscoveredCapability],
    budget: dict[str, int],
    requires_confirmation: bool,
    security_boundary: str,
    previous_attempts: list[PreviousCapabilityAttempt] | None = None,
    prior_adaptation_count: int = 0,
    remaining_budget: dict[str, int] | None = None,
    clarification_provided: bool = False,
) -> DynamicPlan:
    """Rank authorized snapshot candidates and compose exact-schema dependencies."""
    live_names = {capability.name for capability in capabilities}
    attempts = [
        item
        for item in (previous_attempts or [])
        if item.capability_name in live_names
    ][-_MAX_OBSERVED_ATTEMPTS:]
    attempt_names = {item.capability_name for item in attempts}
    effective_budget = dict(budget)
    if remaining_budget is None:
        effective_budget["max_steps"] = max(0, budget.get("max_steps", 0) - len(attempts))
        effective_budget["max_tool_calls"] = max(
            0, budget.get("max_tool_calls", 0) - len(attempts)
        )
        effective_budget["deadline_ms"] = max(0, budget.get("deadline_ms", 30_000))
    else:
        effective_budget["max_steps"] = min(
            max(0, budget.get("max_steps", 0)), max(0, remaining_budget.get("max_steps", 0))
        )
        effective_budget["max_tool_calls"] = min(
            max(0, budget.get("max_tool_calls", 0)),
            max(0, remaining_budget.get("max_tool_calls", 0)),
        )
        effective_budget["deadline_ms"] = min(
            max(0, budget.get("deadline_ms", 30_000)),
            max(0, remaining_budget.get("deadline_ms", budget.get("deadline_ms", 30_000))),
        )
    remaining_budget = effective_budget
    observed_failures = sum(item.outcome == "failure" for item in attempts)
    adaptation_count = min(max(prior_adaptation_count, observed_failures, 0), _MAX_ADAPTATIONS)

    if security_boundary == "destructive" or requires_confirmation:
        return DynamicPlan(
            status="approval_required",
            adaptation_count=adaptation_count,
            budget={**remaining_budget, "max_tool_calls": 0},
        )
    if attempts and attempts[-1].outcome == "success":
        return DynamicPlan(
            status="awaiting_verification",
            adaptation_count=adaptation_count,
            budget=remaining_budget,
        )
    if any(item.outcome == "partial" for item in attempts) and not clarification_provided:
        return DynamicPlan(
            status="clarification_required",
            adaptation_count=adaptation_count,
            budget=remaining_budget,
        )
    if (
        adaptation_count >= _MAX_ADAPTATIONS
        or remaining_budget["max_tool_calls"] <= 0
        or remaining_budget["max_steps"] <= 0
        or remaining_budget["deadline_ms"] <= 0
    ):
        return DynamicPlan(
            status="blocked",
            adaptation_count=adaptation_count,
            budget=remaining_budget,
        )

    goal_terms = _terms(goal)
    ranked: list[tuple[int, str, DiscoveredCapability]] = []
    for capability in capabilities:
        if capability.name in attempt_names:
            continue
        schema_terms = [
            " ".join((name, field.type, field.description or ""))
            for name, field in [*capability.parameters.items(), *capability.outputs.items()]
        ]
        metadata = " ".join(
            [capability.name, capability.domain, capability.summary, capability.description, *schema_terms]
        )
        score = len(goal_terms & _terms(metadata))
        if score:
            ranked.append((score, capability.name, capability))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    if not ranked:
        return DynamicPlan(
            status="blocked" if attempts else "no_match",
            adaptation_count=adaptation_count,
            budget=remaining_budget,
        )

    by_name = {name: capability for _score, name, capability in ranked}
    relevance = {name: score for score, name, _capability in ranked}
    outgoing = {
        name: sum(
            bool(_schema_bindings(capability, other))
            for other_name, other in by_name.items()
            if other_name != name
        )
        for name, capability in by_name.items()
    }
    # Prefer a relevant producer when its declared output schema feeds another
    # relevant capability. This remains a proposal; metadata cannot authorize use.
    seed_name = min(
        by_name,
        key=lambda name: (-bool(outgoing[name]), -relevance[name], -outgoing[name], name),
    )
    selected = [by_name[seed_name]]
    limit = min(
        _MAX_PLAN_STEPS,
        remaining_budget["max_steps"],
        remaining_budget["max_tool_calls"],
    )
    while len(selected) < limit:
        candidates: list[tuple[int, str, DiscoveredCapability]] = []
        selected_names = {item.name for item in selected}
        for name, candidate in by_name.items():
            if name in selected_names:
                continue
            if any(_schema_bindings(prior, candidate) for prior in selected):
                candidates.append((relevance[name], name, candidate))
        if not candidates:
            break
        _score, _name, candidate = min(candidates, key=lambda item: (-item[0], item[1]))
        selected.append(candidate)

    steps: list[DynamicPlanStep] = []
    for index, capability in enumerate(selected, start=1):
        bindings: list[DynamicPlanInputBinding] = []
        dependencies: list[str] = []
        for prior_index, prior in enumerate(selected[: index - 1], start=1):
            for input_name, output_name in _schema_bindings(prior, capability):
                bindings.append(
                    DynamicPlanInputBinding(
                        input_name=input_name,
                        from_step=f"step-{prior_index}",
                        output_name=output_name,
                    )
                )
                dependencies.append(f"step-{prior_index}")
        steps.append(
            _step(
                capability,
                step_id=f"step-{index}",
                dependencies=sorted(set(dependencies)),
                bindings=bindings,
            )
        )

    selected_names = {item.name for item in selected}
    alternatives = [name for _score, name, _capability in ranked if name not in selected_names][:3]
    needs_approval = any(step.approval_required for step in steps)
    return DynamicPlan(
        status="approval_required" if needs_approval else "proposed",
        steps=steps,
        alternatives=alternatives,
        adaptation_count=adaptation_count,
        budget=remaining_budget,
    )
