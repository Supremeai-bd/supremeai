"""Golden-task evaluation suite for Tiny Brain intake and bounded planning.

বাংলা: এটি issue #4 Phase 1-এর *unseen-goal* evaluation battery — বহুভাষিক
(bn / bn-Latn / en), compositional, clarification এবং abstain কেসগুলোর
deterministic regression suite। প্রতিটি case `router.build_route_plan` অথবা
`brain_dynamic_planner.build_dynamic_plan`-এর verified behavior freeze করে,
যাতে heuristic drift merge-এর আগে ধরা পড়ে (Tier-2 battery ও nightly-এ)।

সীমাবদ্ধতা (হুবহু issue #4-এর সীমানা): এটি intake/planning/evaluation
behavioral contract test — semantic understanding, calibrated confidence, বা
goal completion-এর প্রমাণ নয়। Execution সবসময় Gateway/MCP-এর অধীন।

Dependencies: route/plan cases are stdlib+pydantic only; ``outcome_eval``
cases pull the service stack (fastapi) through ``golden_outcomes`` — present
in the brain image, the PR battery, and nightly ``core/tests``. Network-free.
CLI: ``python apps/core/services/brain/golden_eval.py`` (exit 0 = all green).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

if __package__ == "core.services.brain":
    from core.services.brain.brain_capability_contract import DiscoveredCapability
    from core.services.brain.brain_dynamic_planner import (
        PreviousCapabilityAttempt,
        build_dynamic_plan,
    )
    from core.services.brain.golden_goal_contract import (
        evaluate_goal_contract_case,
        validate_goal_contract_case,
    )
    from core.services.brain.golden_outcomes import (
        evaluate_outcome_case,
        validate_outcome_case,
    )
    from core.services.brain.brain_semantic_planner import (
        SemanticIntentHint,
        build_semantic_plan,
    )
    from core.services.brain.router import build_route_plan
else:  # Direct script run from the repo (or the isolated Docker layout).
    from brain_capability_contract import DiscoveredCapability
    from brain_dynamic_planner import PreviousCapabilityAttempt, build_dynamic_plan
    from golden_goal_contract import evaluate_goal_contract_case, validate_goal_contract_case
    from brain_semantic_planner import SemanticIntentHint, build_semantic_plan
    from golden_outcomes import evaluate_outcome_case, validate_outcome_case
    from router import build_route_plan

CATEGORIES: tuple[str, ...] = ("multilingual", "compositional", "clarification", "abstain", "outcome", "semantic")
KINDS: tuple[str, ...] = ("route", "dynamic_plan", "outcome_eval", "goal_contract", "semantic_route")

#: Floors ratchet the suite downward-protected: shrinking any slice fails load.
MIN_TOTAL = 53
MIN_BY_CATEGORY: dict[str, int] = {
    "multilingual": 13,
    "compositional": 7,
    "clarification": 7,
    "abstain": 8,
    "outcome": 8,
    "semantic": 8,
}
MIN_BY_KIND: dict[str, int] = {
    "route": 40,
    "dynamic_plan": 12,
    "outcome_eval": 8,
    "goal_contract": 8,
    "semantic_route": 8,
}
MIN_BY_LANGUAGE: dict[str, int] = {"bn": 6, "bn-Latn": 3, "en": 5}

ROUTE_SCALAR_KEYS: frozenset[str] = frozenset(
    {
        "language",
        "intent",
        "needs_web",
        "freshness",
        "complexity",
        "security_boundary",
        "requires_confirmation",
    }
)
ROUTE_LIST_KEYS: frozenset[str] = frozenset(
    {
        "capabilities_contains",
        "capabilities_absent",
        "strategy_steps_contains",
        "strategy_steps_absent",
    }
)
ROUTE_NUMERIC_KEYS: frozenset[str] = frozenset(
    {"max_tool_calls_lte", "max_steps_lte", "max_context_tokens_lte", "deadline_ms_lte"}
)
ROUTE_EXPECT_KEYS: frozenset[str] = ROUTE_SCALAR_KEYS | ROUTE_LIST_KEYS | ROUTE_NUMERIC_KEYS
PLAN_EXPECT_KEYS: frozenset[str] = frozenset(
    {
        "status",
        "adaptation_count",
        "step_count_eq",
        "step_count_lte",
        "step_capabilities_contains",
        "alternatives_contains",
        "alternatives_order",
        "alternatives_absent",
        "alternatives_empty",
        "max_tool_calls_lte",
        "max_steps_lte",
    }
)
PLAN_STATUSES: frozenset[str] = frozenset(
    {"proposed", "approval_required", "clarification_required", "awaiting_verification", "blocked", "no_match"}
)
SEMANTIC_INPUT_KEYS: frozenset[str] = frozenset(
    {
        "capabilities",
        "semantic_intent",
        "learning_guidance",
        "complexity_hint",
        "context_length",
        "preferred_provider",
        "goal_context_count",
        "clarification_provided",
    }
)
SEMANTIC_SCALAR_KEYS: frozenset[str] = ROUTE_SCALAR_KEYS | {"abstain", "classifier"}
SEMANTIC_LIST_KEYS: frozenset[str] = frozenset({"capabilities_contains", "capabilities_absent"})
SEMANTIC_NUMERIC_KEYS: frozenset[str] = ROUTE_NUMERIC_KEYS | {"confidence_gte"}
SEMANTIC_EXPECT_KEYS: frozenset[str] = SEMANTIC_SCALAR_KEYS | SEMANTIC_LIST_KEYS | SEMANTIC_NUMERIC_KEYS

PLAN_INPUT_KEYS: frozenset[str] = frozenset(
    {
        "goal",
        "capabilities",
        "budget",
        "requires_confirmation",
        "security_boundary",
        "previous_attempts",
        "prior_adaptation_count",
        "remaining_budget",
        "clarification_provided",
    }
)

def _repo_root_with_dataset() -> Path:
    """#2570 relocation-এর পরও dataset-সহ repo root খুঁজে নেয় (fail-closed নয়, upward scan)।"""
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "config" / "brain_golden_evals.jsonl").is_file():
            return parent
    # পুরনো layout fallback: core/services/brain (3 ধাপ) / apps/core/services/brain (4 ধাপ)।
    return here.parents[4]


DEFAULT_DATASET = _repo_root_with_dataset() / "config" / "brain_golden_evals.jsonl"


class GoldenEvalError(ValueError):
    """Dataset contract violation — fails closed before any case runs."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise GoldenEvalError(message)


def _validate_route_case(case: dict[str, Any], where: str) -> None:
    task = case.get("task")
    _require(isinstance(task, str) and task.strip(), f"{where}: route case needs a non-empty task")
    expect = case.get("expect")
    _require(isinstance(expect, dict) and expect, f"{where}: expect must be a non-empty object")
    unknown = sorted(set(expect) - ROUTE_EXPECT_KEYS)
    _require(not unknown, f"{where}: unknown route expectation keys: {unknown}")
    if "language" in expect:
        _require(
            expect["language"] in MIN_BY_LANGUAGE,
            f"{where}: language must be one of {sorted(MIN_BY_LANGUAGE)}",
        )
    for key in ROUTE_LIST_KEYS & set(expect):
        _require(
            isinstance(expect[key], list) and expect[key] and all(isinstance(v, str) for v in expect[key]),
            f"{where}: {key} must be a non-empty list of strings",
        )
    for key in ROUTE_NUMERIC_KEYS & set(expect):
        _require(isinstance(expect[key], int) and not isinstance(expect[key], bool), f"{where}: {key} must be an int")

    category = case["category"]
    if category == "multilingual":
        _require("language" in expect, f"{where}: multilingual cases must pin a language")
    if category == "clarification":
        clarifies = "respond_or_clarify" in (expect.get("strategy_steps_contains") or [])
        gated = expect.get("max_tool_calls_lte") == 0
        _require(
            clarifies or gated,
            f"{where}: clarification cases must assert respond_or_clarify or a zero tool budget",
        )
    if category == "abstain":
        _require(
            expect.get("max_tool_calls_lte") == 0,
            f"{where}: abstain cases must assert max_tool_calls_lte=0",
        )
        _require(
            expect.get("security_boundary") in {"destructive", "sensitive"},
            f"{where}: abstain cases must declare a destructive or sensitive boundary",
        )
    if category == "compositional":
        bounded = expect.get("complexity") in {"medium", "complex"}
        clarifies = "respond_or_clarify" in (expect.get("strategy_steps_contains") or [])
        _require(
            bounded or clarifies,
            f"{where}: compositional cases must assert medium/complex complexity or a clarify step",
        )


def _validate_plan_case(case: dict[str, Any], where: str) -> None:
    payload = case.get("input")
    _require(isinstance(payload, dict), f"{where}: dynamic_plan case needs an input object")
    unknown = sorted(set(payload) - PLAN_INPUT_KEYS)
    _require(not unknown, f"{where}: unknown plan input keys: {unknown}")
    _require(
        isinstance(payload.get("goal"), str) and payload["goal"].strip(),
        f"{where}: plan input needs a non-empty goal",
    )
    _require(isinstance(payload.get("capabilities"), list), f"{where}: plan input needs a capabilities list")
    budget = payload.get("budget")
    _require(
        isinstance(budget, dict)
        and {"max_steps", "max_tool_calls", "deadline_ms"} <= set(budget),
        f"{where}: plan input budget needs max_steps, max_tool_calls, deadline_ms",
    )
    expect = case.get("expect")
    _require(isinstance(expect, dict) and expect, f"{where}: expect must be a non-empty object")
    unknown_expect = sorted(set(expect) - PLAN_EXPECT_KEYS)
    _require(not unknown_expect, f"{where}: unknown plan expectation keys: {unknown_expect}")
    status = expect.get("status")
    _require(status in PLAN_STATUSES, f"{where}: status must be one of {sorted(PLAN_STATUSES)}")
    if "alternatives_order" in expect:
        order = expect["alternatives_order"]
        _require(
            isinstance(order, list)
            and len(order) <= 3
            and all(isinstance(name, str) and name for name in order)
            and len(order) == len(set(order)),
            f"{where}: alternatives_order must be a unique list of at most 3 names",
        )
    if "alternatives_absent" in expect:
        absent = expect["alternatives_absent"]
        _require(
            isinstance(absent, list)
            and all(isinstance(name, str) and name for name in absent),
            f"{where}: alternatives_absent must be a list of names",
        )
    if "alternatives_empty" in expect:
        _require(
            isinstance(expect["alternatives_empty"], bool),
            f"{where}: alternatives_empty must be a boolean",
        )

    category = case["category"]
    if category == "abstain":
        _require(
            status in {"approval_required", "blocked"},
            f"{where}: abstain plan cases must expect approval_required or blocked",
        )
    if category == "clarification":
        _require(status == "clarification_required", f"{where}: clarification plan cases must expect clarification_required")


def _validate_semantic_route_case(case: dict[str, Any], where: str) -> None:
    task = case.get("task")
    _require(isinstance(task, str) and task.strip(), f"{where}: semantic_route case needs a non-empty task")
    payload = case.get("input")
    _require(isinstance(payload, dict), f"{where}: semantic_route case needs an input object")
    unknown = sorted(set(payload) - SEMANTIC_INPUT_KEYS)
    _require(not unknown, f"{where}: unknown semantic_route input keys: {unknown}")
    capabilities = payload.get("capabilities")
    _require(isinstance(capabilities, list), f"{where}: semantic_route input needs a capabilities list")
    for item in capabilities:
        _require(isinstance(item, dict), f"{where}: capability entries must be objects")
        try:
            DiscoveredCapability(**item)
        except Exception as exc:
            raise GoldenEvalError(f"{where}: invalid capability entry: {exc}") from exc
    hint = payload.get("semantic_intent")
    if hint is not None:
        _require(isinstance(hint, dict), f"{where}: semantic_intent must be an object or null")
        try:
            SemanticIntentHint.model_validate(hint)
        except Exception as exc:
            raise GoldenEvalError(f"{where}: invalid semantic_intent: {exc}") from exc
    expect = case.get("expect")
    _require(isinstance(expect, dict) and expect, f"{where}: expect must be a non-empty object")
    unknown_expect = sorted(set(expect) - SEMANTIC_EXPECT_KEYS)
    _require(not unknown_expect, f"{where}: unknown semantic expectation keys: {unknown_expect}")
    if "language" in expect:
        _require(
            expect["language"] in MIN_BY_LANGUAGE,
            f"{where}: language must be one of {sorted(MIN_BY_LANGUAGE)}",
        )
    if "classifier" in expect:
        _require(
            expect["classifier"] == "semantic-experience-v1",
            f"{where}: classifier expectation must be semantic-experience-v1",
        )
    for key in SEMANTIC_LIST_KEYS & set(expect):
        _require(
            isinstance(expect[key], list) and expect[key] and all(isinstance(v, str) for v in expect[key]),
            f"{where}: {key} must be a non-empty list of strings",
        )
    for key in SEMANTIC_NUMERIC_KEYS & set(expect):
        _require(
            isinstance(expect[key], (int, float)) and not isinstance(expect[key], bool),
            f"{where}: {key} must be a number",
        )
    if "confidence_gte" in expect:
        _require(0 <= expect["confidence_gte"] <= 1, f"{where}: confidence_gte must be within [0, 1]")
    if expect.get("abstain") is True:
        _require(
            expect.get("max_tool_calls_lte") == 0,
            f"{where}: abstaining semantic cases must assert max_tool_calls_lte=0",
        )


def assert_suite_floors(cases: list[dict[str, Any]]) -> None:
    """Fail closed when the suite (or any required slice) shrinks below its floor."""
    by_category: dict[str, int] = {name: 0 for name in CATEGORIES}
    by_kind: dict[str, int] = {name: 0 for name in KINDS}
    by_language: dict[str, int] = {name: 0 for name in MIN_BY_LANGUAGE}
    for case in cases:
        by_category[case["category"]] += 1
        by_kind[case["kind"]] += 1
        if case["kind"] in ("route", "goal_contract", "semantic_route") and case["expect"].get("language") in by_language:
            by_language[case["expect"]["language"]] += 1
    for name, floor in MIN_BY_CATEGORY.items():
        _require(by_category[name] >= floor, f"category {name}: {by_category[name]} < floor {floor}")
    for name, floor in MIN_BY_KIND.items():
        _require(by_kind[name] >= floor, f"kind {name}: {by_kind[name]} < floor {floor}")
    for name, floor in MIN_BY_LANGUAGE.items():
        _require(by_language[name] >= floor, f"language {name}: {by_language[name]} < floor {floor}")
    _require(len(cases) >= MIN_TOTAL, f"golden suite has {len(cases)} cases; floor is {MIN_TOTAL}")


def load_cases(path: Path | str | None = None) -> list[dict[str, Any]]:
    """Load and strictly validate the golden dataset (JSONL, ``#`` comments allowed)."""
    dataset = Path(path) if path is not None else DEFAULT_DATASET
    _require(dataset.is_file(), f"golden dataset not found: {dataset}")
    cases: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for line_no, raw in enumerate(dataset.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        where = f"{dataset.name}:{line_no}"
        try:
            case = json.loads(line)
        except json.JSONDecodeError as exc:
            raise GoldenEvalError(f"{where}: invalid JSON: {exc}") from exc
        _require(isinstance(case, dict), f"{where}: each line must be a JSON object")
        case_id = case.get("id")
        _require(
            isinstance(case_id, str) and case_id and case_id not in seen_ids,
            f"{where}: missing or duplicate case id: {case_id!r}",
        )
        seen_ids.add(case_id)
        _require(case.get("kind") in KINDS, f"{where}: kind must be one of {KINDS}")
        _require(case.get("category") in CATEGORIES, f"{where}: category must be one of {CATEGORIES}")
        rationale = case.get("rationale")
        _require(
            isinstance(rationale, str) and len(rationale.strip()) >= 20,
            f"{where}: every case needs a rationale (>=20 chars) documenting why it exists",
        )
        where = f"{case_id}"
        if case["kind"] == "route":
            _validate_route_case(case, where)
        elif case["kind"] == "dynamic_plan":
            _validate_plan_case(case, where)
        elif case["kind"] == "semantic_route":
            _validate_semantic_route_case(case, where)
        elif case["kind"] == "goal_contract":
            try:
                validate_goal_contract_case(case)
            except GoldenEvalError:
                raise
            except ValueError as exc:
                raise GoldenEvalError(str(exc)) from exc
        else:
            try:
                validate_outcome_case(case)
            except GoldenEvalError:
                raise
            except ValueError as exc:
                raise GoldenEvalError(str(exc)) from exc
        cases.append(case)
    _require(cases, f"golden dataset has no cases: {dataset}")
    assert_suite_floors(cases)
    return cases


def _check_route_expectations(plan: dict[str, Any], expect: dict[str, Any]) -> list[str]:
    failures: list[str] = []
    for key in ROUTE_SCALAR_KEYS & set(expect):
        if plan.get(key) != expect[key]:
            failures.append(f"{key}: expected {expect[key]!r}, got {plan.get(key)!r}")
    capability_list = plan.get("required_capabilities", [])
    strategy_steps = plan.get("strategy", {}).get("steps", [])
    for value in expect.get("capabilities_contains", []):
        if value not in capability_list:
            failures.append(f"capabilities_contains: {value!r} missing from {capability_list!r}")
    for value in expect.get("strategy_steps_contains", []):
        if value not in strategy_steps:
            failures.append(f"strategy_steps_contains: {value!r} missing from {strategy_steps!r}")
    for value in expect.get("capabilities_absent", []):
        if value in plan.get("required_capabilities", []):
            failures.append(f"capabilities_absent: {value!r} unexpectedly present")
    for value in expect.get("strategy_steps_absent", []):
        if value in plan.get("strategy", {}).get("steps", []):
            failures.append(f"strategy_steps_absent: {value!r} unexpectedly present")
    numeric = {
        "max_tool_calls_lte": ("budget", "max_tool_calls"),
        "max_steps_lte": ("budget", "max_steps"),
        "max_context_tokens_lte": ("budget", "max_context_tokens"),
        "deadline_ms_lte": ("budget", "deadline_ms"),
    }
    for key, (section, field) in numeric.items():
        if key in expect and plan.get(section, {}).get(field, 0) > expect[key]:
            failures.append(f"{key}: {plan[section][field]} > {expect[key]}")
    return failures


def _universal_route_invariants(plan: dict[str, Any]) -> list[str]:
    """Bounds every route case must hold regardless of its explicit expectations."""
    failures: list[str] = []
    score = plan.get("classification_score")
    if not isinstance(score, (int, float)) or not 0 <= score <= 1:
        failures.append(f"classification_score out of [0,1]: {score!r}")
    budget = plan.get("budget", {})
    bounds = {"max_steps": 5, "max_tool_calls": 3, "max_context_tokens": 16_000, "deadline_ms": 30_000}
    for field, ceiling in bounds.items():
        value = budget.get(field)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0 or value > ceiling:
            failures.append(f"budget.{field} outside [0,{ceiling}]: {value!r}")
    if not plan.get("strategy", {}).get("steps"):
        failures.append("strategy.steps must be non-empty")
    if plan.get("classifier") != "rules-v1":
        failures.append(f"unexpected classifier: {plan.get('classifier')!r}")
    if plan.get("schema_version") != 1:
        failures.append(f"unexpected schema_version: {plan.get('schema_version')!r}")
    return failures


def evaluate_route_case(case: dict[str, Any]) -> list[str]:
    """Run one route case; return a list of failures (empty list = pass)."""
    plan = build_route_plan(case["task"])
    failures = _universal_route_invariants(plan)
    failures.extend(_check_route_expectations(plan, case["expect"]))
    return failures


def _semantic_invariants(plan: dict[str, Any]) -> list[str]:
    """Bounds every semantic_route case must hold regardless of expectations."""
    failures: list[str] = []
    if plan.get("classifier") != "semantic-experience-v1":
        failures.append(f"unexpected classifier: {plan.get('classifier')!r}")
    if plan.get("schema_version") != 2:
        failures.append(f"unexpected schema_version: {plan.get('schema_version')!r}")
    if plan.get("advisory_only") is not True:
        failures.append("semantic plan must stay advisory_only")
    score = plan.get("classification_score")
    if not isinstance(score, (int, float)) or not 0 <= score <= 1:
        failures.append(f"classification_score out of [0,1]: {score!r}")
    budget = plan.get("budget", {})
    bounds = {"max_steps": 5, "max_tool_calls": 3, "max_context_tokens": 16_000, "deadline_ms": 30_000}
    for field, ceiling in bounds.items():
        value = budget.get(field)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0 or value > ceiling:
            failures.append(f"budget.{field} outside [0,{ceiling}]: {value!r}")
    if plan.get("abstain") and budget.get("max_tool_calls") != 0:
        failures.append("abstaining semantic plan must keep a zero tool budget")
    if plan.get("requires_confirmation") and "human_review" not in plan.get("required_capabilities", []):
        failures.append("confirmation-gated semantic plan must include human_review")
    return failures


def _check_semantic_expectations(plan: dict[str, Any], expect: dict[str, Any]) -> list[str]:
    failures: list[str] = []
    for key in SEMANTIC_SCALAR_KEYS & set(expect):
        if plan.get(key) != expect[key]:
            failures.append(f"{key}: expected {expect[key]!r}, got {plan.get(key)!r}")
    capability_list = plan.get("required_capabilities", [])
    for value in expect.get("capabilities_contains", []):
        if value not in capability_list:
            failures.append(f"capabilities_contains: {value!r} missing from {capability_list!r}")
    for value in expect.get("capabilities_absent", []):
        if value in capability_list:
            failures.append(f"capabilities_absent: {value!r} unexpectedly present")
    numeric = {
        "max_tool_calls_lte": (("budget", "max_tool_calls")),
        "max_steps_lte": (("budget", "max_steps")),
        "max_context_tokens_lte": (("budget", "max_context_tokens")),
        "deadline_ms_lte": (("budget", "deadline_ms")),
    }
    for key, (section, field) in numeric.items():
        if key in expect and plan.get(section, {}).get(field, 0) > expect[key]:
            failures.append(f"{key}: {plan[section][field]} > {expect[key]}")
    if "confidence_gte" in expect:
        score = plan.get("classification_score")
        if not isinstance(score, (int, float)) or score < expect["confidence_gte"]:
            failures.append(f"confidence_gte: {score!r} < {expect['confidence_gte']!r}")
    return failures


def evaluate_semantic_route_case(case: dict[str, Any]) -> list[str]:
    """Run one semantic_route case against the semantic/experience planner."""
    payload = case.get("input") or {}
    capabilities = [DiscoveredCapability(**item) for item in payload.get("capabilities") or []]
    plan = build_semantic_plan(
        case["task"],
        capabilities=capabilities,
        semantic_intent=payload.get("semantic_intent"),
        learning_guidance=payload.get("learning_guidance"),
        complexity_hint=payload.get("complexity_hint"),
        context_length=payload.get("context_length"),
        preferred_provider=payload.get("preferred_provider"),
        goal_context_count=int(payload.get("goal_context_count") or 0),
        clarification_provided=bool(payload.get("clarification_provided", False)),
    )
    failures = _semantic_invariants(plan)
    failures.extend(_check_semantic_expectations(plan, case["expect"]))
    return failures


def _build_plan_kwargs(payload: dict[str, Any]) -> dict[str, Any]:
    capabilities = [DiscoveredCapability(**item) for item in payload["capabilities"]]
    attempts = [PreviousCapabilityAttempt(**item) for item in payload.get("previous_attempts") or []]
    return {
        "goal": payload["goal"],
        "capabilities": capabilities,
        "budget": dict(payload["budget"]),
        "requires_confirmation": bool(payload.get("requires_confirmation", False)),
        "security_boundary": payload.get("security_boundary", "none"),
        "previous_attempts": attempts,
        "prior_adaptation_count": int(payload.get("prior_adaptation_count", 0)),
        "remaining_budget": (
            dict(payload["remaining_budget"]) if payload.get("remaining_budget") is not None else None
        ),
        "clarification_provided": bool(payload.get("clarification_provided", False)),
    }


def evaluate_plan_case(case: dict[str, Any]) -> list[str]:
    """Run one dynamic-plan case; return failures (empty list = pass)."""
    plan = build_dynamic_plan(**_build_plan_kwargs(case["input"]))
    expect = case["expect"]
    failures: list[str] = []
    # Authority invariants are forced: no case may claim execution rights.
    if plan.execution_authorized is not False:
        failures.append("execution_authorized must stay False")
    if plan.execution_boundary != "gateway_mcp_only":
        failures.append(f"unexpected execution_boundary: {plan.execution_boundary!r}")
    if plan.status not in PLAN_STATUSES:
        failures.append(f"status outside contract: {plan.status!r}")
    if plan.status != expect["status"]:
        failures.append(f"status: expected {expect['status']!r}, got {plan.status!r}")
    if "adaptation_count" in expect and plan.adaptation_count != expect["adaptation_count"]:
        failures.append(f"adaptation_count: expected {expect['adaptation_count']}, got {plan.adaptation_count}")
    step_count = len(plan.steps)
    if "step_count_eq" in expect and step_count != expect["step_count_eq"]:
        failures.append(f"step_count: expected {expect['step_count_eq']}, got {step_count}")
    if "step_count_lte" in expect and step_count > expect["step_count_lte"]:
        failures.append(f"step_count: {step_count} > {expect['step_count_lte']}")
    step_names = [step.capability_name for step in plan.steps]
    for name in expect.get("step_capabilities_contains", []):
        if name not in step_names:
            failures.append(f"step capability {name!r} missing from {step_names!r}")
    for name in expect.get("alternatives_contains", []):
        if name not in plan.alternatives:
            failures.append(f"alternative {name!r} missing from {plan.alternatives!r}")
    # Alternative-ranking invariants are forced: no case may weaken the contract.
    if len(plan.alternatives) > 3:
        failures.append(f"alternatives exceed the cap of 3: {plan.alternatives!r}")
    selected_names = {item.capability_name for item in plan.steps}
    overlap = selected_names & set(plan.alternatives)
    if overlap:
        failures.append(f"selected steps must not appear as alternatives: {sorted(overlap)!r}")
    if "alternatives_order" in expect and plan.alternatives != expect["alternatives_order"]:
        failures.append(
            f"alternatives_order: expected {expect['alternatives_order']!r}, got {plan.alternatives!r}"
        )
    for name in expect.get("alternatives_absent", []):
        if name in plan.alternatives:
            failures.append(f"alternatives_absent: {name!r} unexpectedly offered")
    if expect.get("alternatives_empty") and plan.alternatives:
        failures.append(f"alternatives_empty: got {plan.alternatives!r}")
    if "max_tool_calls_lte" in expect and plan.budget.get("max_tool_calls", 0) > expect["max_tool_calls_lte"]:
        failures.append(f"budget.max_tool_calls: {plan.budget.get('max_tool_calls')} > {expect['max_tool_calls_lte']}")
    if "max_steps_lte" in expect and plan.budget.get("max_steps", 0) > expect["max_steps_lte"]:
        failures.append(f"budget.max_steps: {plan.budget.get('max_steps')} > {expect['max_steps_lte']}")
    for field, value in plan.budget.items():
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            failures.append(f"budget.{field} is not a non-negative int: {value!r}")
    return failures


def evaluate_case(case: dict[str, Any]) -> list[str]:
    if case["kind"] == "route":
        return evaluate_route_case(case)
    if case["kind"] == "dynamic_plan":
        return evaluate_plan_case(case)
    if case["kind"] == "semantic_route":
        return evaluate_semantic_route_case(case)
    if case["kind"] == "goal_contract":
        return evaluate_goal_contract_case(case)
    return evaluate_outcome_case(case)


def run_suite(cases: list[dict[str, Any]]) -> dict[str, Any]:
    """Evaluate every case and aggregate a report (failures keep case identity)."""
    failures: list[dict[str, Any]] = []
    by_category = {name: {"total": 0, "passed": 0} for name in CATEGORIES}
    by_kind = {name: {"total": 0, "passed": 0} for name in KINDS}
    by_language = {name: {"total": 0, "passed": 0} for name in MIN_BY_LANGUAGE}
    for case in cases:
        errors = evaluate_case(case)
        by_category[case["category"]]["total"] += 1
        by_kind[case["kind"]]["total"] += 1
        if case["kind"] in ("route", "goal_contract", "semantic_route") and case["expect"].get("language") in by_language:
            by_language[case["expect"]["language"]]["total"] += 1
        if errors:
            failures.append({"id": case["id"], "category": case["category"], "kind": case["kind"], "errors": errors})
            continue
        by_category[case["category"]]["passed"] += 1
        by_kind[case["kind"]]["passed"] += 1
        if case["kind"] in ("route", "goal_contract", "semantic_route") and case["expect"].get("language") in by_language:
            by_language[case["expect"]["language"]]["passed"] += 1
    return {
        "dataset": str(DEFAULT_DATASET.name),
        "total": len(cases),
        "passed": len(cases) - len(failures),
        "failed": len(failures),
        "by_category": by_category,
        "by_kind": by_kind,
        "by_language": by_language,
        "failures": failures,
    }


def format_report(report: dict[str, Any]) -> str:
    lines = [
        "SupremeAI Tiny Brain golden-task eval (issue #4 Phases 1+4)",
        f"total={report['total']} passed={report['passed']} failed={report['failed']}",
    ]
    for section in ("by_category", "by_kind", "by_language"):
        parts = [
            f"{name}={stats['passed']}/{stats['total']}" for name, stats in report[section].items() if stats["total"]
        ]
        lines.append(f"{section}: " + " ".join(parts))
    for item in report["failures"]:
        lines.append(f"FAIL {item['id']} ({item['category']}/{item['kind']})")
        for error in item["errors"]:
            lines.append(f"  - {error}")
    if not report["failures"]:
        lines.append("OK: all golden cases hold (bounded, honest, no execution authority claimed)")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the Tiny Brain golden-task evaluation suite")
    parser.add_argument("--dataset", default=None, help="Path to the JSONL dataset (default: config/brain_golden_evals.jsonl)")
    parser.add_argument("--json", action="store_true", help="Emit the report as JSON")
    args = parser.parse_args(argv)
    try:
        cases = load_cases(args.dataset)
    except GoldenEvalError as exc:
        print(f"golden-eval dataset error: {exc}", file=sys.stderr)
        return 2
    report = run_suite(cases)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_report(report))
    return 1 if report["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
