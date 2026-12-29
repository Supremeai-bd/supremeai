"""Goal-contract clarification round-trip case executor (issue #4, F3 increment).

বাংলা: `assess_uncertainty_status`-এর structural clarification rule এখানে
freeze করা হয় — caller-এর explicit `clarification` field ও attempt history
থেকে `goal_contract.uncertainty_status` (`needs_clarification` / `clarified` /
`not_assessed`) নির্ধারিত হয়, task/prompt text **কখনো scan হয় না**। Round-trip
দুই leg (partial attempt → clarification) bn / bn-Latn / en তিন ভাষায় একই
structural input-এ একই status দেয় — সেই language-independence drift alarm।

সীমাবদ্ধতা (F3-এর মতো): structural inputs only; heuristic semantics নয়।
Cases call the pure contract functions from ``main`` (auth layer is covered
separately); contract shape violations surface as pydantic validation errors.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

if __package__ == "core.services.brain":
    from core.services.brain.main import (
        GoalContract,
        RouteRequest,
        assess_uncertainty_status,
    )
    from core.services.brain.router import build_route_plan
else:  # Direct script run from the repo (or the isolated Docker layout).
    from router import build_route_plan

    from main import GoalContract, RouteRequest, assess_uncertainty_status

UNCERTAINTY_STATUSES: frozenset[str] = frozenset(
    {"not_assessed", "needs_clarification", "clarified"}
)
ATTEMPT_OUTCOMES: frozenset[str] = frozenset({"success", "failure", "partial"})
CASE_LANGUAGES: frozenset[str] = frozenset({"bn", "bn-Latn", "en"})
CRITERIA_SOURCES: frozenset[str] = frozenset({"caller_supplied", "not_supplied"})
INPUT_KEYS: frozenset[str] = frozenset(
    {"clarification", "previous_attempts", "acceptance_criteria", "goal_context"}
)
EXPECT_KEYS: frozenset[str] = frozenset(
    {"uncertainty_status", "language", "criteria_source"}
)


def _require(condition: bool, message: str) -> None:
    """Fail closed with ValueError; the golden_eval loader re-wraps as GoldenEvalError."""
    if not condition:
        raise ValueError(message)


def validate_goal_contract_case(case: dict[str, Any]) -> None:
    """Reject dataset contract violations before any case runs."""
    case_id = case.get("id", "<no-id>")
    task = case.get("task")
    _require(isinstance(task, str) and task.strip(), f"{case_id}: goal-contract case needs a non-empty task")
    payload = case.get("input")
    _require(isinstance(payload, dict), f"{case_id}: goal-contract case needs an input object")
    unknown = sorted(set(payload) - INPUT_KEYS)
    _require(not unknown, f"{case_id}: unknown goal-contract input keys: {unknown}")
    clarification = payload.get("clarification")
    _require(
        clarification is None or isinstance(clarification, str),
        f"{case_id}: clarification must be null or a string",
    )
    attempts = payload.get("previous_attempts")
    if attempts is not None:
        _require(isinstance(attempts, list), f"{case_id}: previous_attempts must be a list")
        for attempt in attempts:
            _require(isinstance(attempt, dict), f"{case_id}: each attempt must be an object")
            _require(
                attempt.get("outcome") in ATTEMPT_OUTCOMES,
                f"{case_id}: attempt outcome outside {sorted(ATTEMPT_OUTCOMES)}",
            )
    expect = case.get("expect")
    _require(isinstance(expect, dict) and expect, f"{case_id}: expect must be a non-empty object")
    unknown_expect = sorted(set(expect) - EXPECT_KEYS)
    _require(not unknown_expect, f"{case_id}: unknown goal-contract expectation keys: {unknown_expect}")
    status = expect.get("uncertainty_status")
    _require(
        status in UNCERTAINTY_STATUSES,
        f"{case_id}: uncertainty_status outside {sorted(UNCERTAINTY_STATUSES)}",
    )
    if "language" in expect:
        _require(
            expect["language"] in CASE_LANGUAGES,
            f"{case_id}: language outside {sorted(CASE_LANGUAGES)}",
        )
    if "criteria_source" in expect:
        _require(
            expect["criteria_source"] in CRITERIA_SOURCES,
            f"{case_id}: criteria_source outside {sorted(CRITERIA_SOURCES)}",
        )
    rationale = case.get("rationale")
    _require(isinstance(rationale, str) and rationale.strip(), f"{case_id}: rationale is required")


def _build_request(case: dict[str, Any]) -> RouteRequest:
    payload = case["input"]
    return RouteRequest(
        task=case["task"],
        clarification=payload.get("clarification"),
        previous_attempts=payload.get("previous_attempts") or [],
        acceptance_criteria=payload.get("acceptance_criteria") or [],
        goal_context=payload.get("goal_context") or [],
    )


def evaluate_goal_contract_case(case: dict[str, Any]) -> list[str]:
    """Run one goal-contract case; return a list of failures (empty list = pass)."""
    case_id = case["id"]
    try:
        request = _build_request(case)
    except ValidationError as exc:
        return [f"{case_id}: request rejected: {exc}"]
    status = assess_uncertainty_status(request)
    expect = case["expect"]
    failures: list[str] = []
    if status not in UNCERTAINTY_STATUSES:
        failures.append(f"uncertainty_status outside contract: {status!r}")
    if status != expect["uncertainty_status"]:
        failures.append(
            f"uncertainty_status: expected {expect['uncertainty_status']!r}, got {status!r}"
        )
    # Forced contract invariants (mirror the endpoint's GoalContract wiring).
    contract = GoalContract(
        goal_ref="golden-eval",
        acceptance_criteria=request.acceptance_criteria,
        criteria_source="caller_supplied" if request.acceptance_criteria else "not_supplied",
        context_items=request.goal_context,
        uncertainty_status=status,
    )
    if contract.schema_version != 1:
        failures.append(f"contract schema_version: expected 1, got {contract.schema_version!r}")
    if contract.context_trust != "untrusted_caller_input":
        failures.append(f"contract context_trust: {contract.context_trust!r}")
    if contract.uncertainty_status != status:
        failures.append(
            f"contract uncertainty_status {contract.uncertainty_status!r} != assessed {status!r}"
        )
    if "criteria_source" in expect and contract.criteria_source != expect["criteria_source"]:
        failures.append(
            f"criteria_source: expected {expect['criteria_source']!r}, got {contract.criteria_source!r}"
        )
    if "language" in expect:
        plan = build_route_plan(case["task"])
        if plan.get("language") != expect["language"]:
            failures.append(
                f"language: expected {expect['language']!r}, got {plan.get('language')!r}"
            )
    return failures
