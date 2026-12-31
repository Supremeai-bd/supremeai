"""Outcome-evaluation case executor for the Tiny Brain golden suite (issue #4 Phase 4).

বাংলা: `/v1/brain/outcome/evaluate`-এর deterministic aggregation contract এখানে
freeze করা হয় — fulfilled / partially_fulfilled / blocked / unverified-এর
status ladder, trusted-verifier allowlist, evidence-digest completeness, এবং
response hygiene (raw evidence reference কখনো echo হয় না)।

সীমাবদ্ধতা (হুবহু endpoint-এর মতো): এটি allowlisted verifier assertion-এর
deterministic aggregator — evidence নিজে inspect করে না, goal completion-এর
স্বাধীন প্রমাণ দেয় না। Cases directly call the endpoint function (auth layer
is covered separately by ``test_brain_auth_fail_closed``); contract rejections
surface as pydantic validation errors, which FastAPI maps to HTTP 422.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Any, Iterator

from pydantic import ValidationError

if __package__ == "core.services.brain":
    from core.services.brain.main import (
        OutcomeEvaluationRequest,
        evaluate_goal_outcome,
    )
    from core.services.brain.trusted_verifiers import TRUSTED_VERIFIERS_ENV
else:  # Direct script run from the repo (or the isolated Docker layout).
    from main import OutcomeEvaluationRequest, evaluate_goal_outcome
    from trusted_verifiers import TRUSTED_VERIFIERS_ENV
OUTCOME_STATUSES: frozenset[str] = frozenset(
    {"fulfilled", "partially_fulfilled", "blocked", "unverified"}
)
EVIDENCE_KINDS: frozenset[str] = frozenset(
    {"test", "metric", "user_acceptance", "external_observation"}
)
BLOCKER_CODES: frozenset[str] = frozenset(
    {
        "permission_denied",
        "capability_unavailable",
        "missing_input",
        "budget_exhausted",
        "user_cancelled",
        "external_dependency_failed",
    }
)
INPUT_KEYS: frozenset[str] = frozenset(
    {"trusted_verifiers", "verified_by", "acceptance_criteria", "results", "blocker_code"}
)
EXPECT_KEYS: frozenset[str] = frozenset(
    {"status", "verifier_trusted", "criteria_statuses", "rejects", "error_contains"}
)


@contextmanager
def _verifier_allowlist(names: list[str]) -> Iterator[None]:
    """Set the allowlist for one case and always restore the prior value."""
    previous = os.environ.get(TRUSTED_VERIFIERS_ENV)
    os.environ[TRUSTED_VERIFIERS_ENV] = ",".join(names)
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop(TRUSTED_VERIFIERS_ENV, None)
        else:
            os.environ[TRUSTED_VERIFIERS_ENV] = previous


def _require(condition: bool, message: str) -> None:
    """Fail closed with ValueError; the golden_eval loader re-wraps as GoldenEvalError."""
    if not condition:
        raise ValueError(message)


def validate_outcome_case(case: dict[str, Any]) -> None:
    """Dataset contract for one outcome case (raises ValueError on violations)."""

    payload = case.get("input")
    _require(isinstance(payload, dict), f"{case['id']}: outcome case needs an input object")
    unknown = sorted(set(payload) - INPUT_KEYS)
    _require(not unknown, f"{case['id']}: unknown outcome input keys: {unknown}")
    _require(
        isinstance(payload.get("trusted_verifiers"), list)
        and all(isinstance(item, str) and item for item in payload["trusted_verifiers"]),
        f"{case['id']}: trusted_verifiers must be a non-empty list of names",
    )
    _require(
        isinstance(payload.get("verified_by"), str) and payload["verified_by"],
        f"{case['id']}: verified_by is required",
    )
    criteria = payload.get("acceptance_criteria")
    results = payload.get("results")
    _require(
        isinstance(criteria, list) and criteria and isinstance(results, list) and results,
        f"{case['id']}: acceptance_criteria and results are required",
    )
    blocker = payload.get("blocker_code")
    _require(
        blocker is None or blocker in BLOCKER_CODES,
        f"{case['id']}: blocker_code must be one of {sorted(BLOCKER_CODES)}",
    )

    expect = case.get("expect")
    _require(isinstance(expect, dict) and expect, f"{case['id']}: expect must be a non-empty object")
    unknown_expect = sorted(set(expect) - EXPECT_KEYS)
    _require(not unknown_expect, f"{case['id']}: unknown outcome expectation keys: {unknown_expect}")

    rejects = bool(expect.get("rejects"))
    if rejects:
        _require(
            "status" not in expect and "criteria_statuses" not in expect,
            f"{case['id']}: rejecting cases cannot also assert a status",
        )
        _require(
            isinstance(expect.get("error_contains"), str) and expect["error_contains"],
            f"{case['id']}: rejecting cases must pin error_contains",
        )
        return
    _require(
        expect.get("status") in OUTCOME_STATUSES,
        f"{case['id']}: status must be one of {sorted(OUTCOME_STATUSES)}",
    )
    _require(
        isinstance(expect.get("verifier_trusted"), bool),
        f"{case['id']}: verifier_trusted must be asserted explicitly",
    )
    statuses = expect.get("criteria_statuses")
    _require(
        isinstance(statuses, list)
        and statuses
        and all(
            item in {"satisfied", "partially_satisfied", "not_satisfied", "unverified"}
            for item in statuses
        ),
        f"{case['id']}: criteria_statuses must list the per-criterion verdicts",
    )
    _require(
        len(statuses) == len(criteria),
        f"{case['id']}: criteria_statuses length must match acceptance_criteria",
    )


def _format_validation_error(exc: ValidationError) -> str:
    parts: list[str] = []
    for error in exc.errors():
        location = ".".join(str(item) for item in error.get("loc", ()))
        parts.append(f"{location}: {error.get('msg', '')}")
    return " | ".join(parts)


def evaluate_outcome_case(case: dict[str, Any]) -> list[str]:
    """Run one outcome case; return failures (empty list = pass)."""
    payload = case["input"]
    expect = case["expect"]
    request_payload = {
        "decision_id": "00000000-0000-4000-8000-000000000001",
        "tenant_id": "tenant-golden",
        "acceptance_criteria": payload["acceptance_criteria"],
        "results": payload["results"],
        "verified_by": payload["verified_by"],
        "blocker_code": payload.get("blocker_code"),
    }

    references = [
        evidence.get("reference", "")
        for result in payload["results"]
        for evidence in result.get("evidence", [])
        if isinstance(evidence, dict) and evidence.get("reference")
    ]

    with _verifier_allowlist(payload["trusted_verifiers"]):
        if expect.get("rejects"):
            try:
                OutcomeEvaluationRequest(**request_payload)
            except ValidationError as exc:
                message = _format_validation_error(exc)
                if expect["error_contains"] not in message:
                    return [
                        f"rejection message missing {expect['error_contains']!r}: {message[:200]}"
                    ]
                return []
            except ValueError as exc:  # model-level validators surface as ValueError too
                if expect["error_contains"] not in str(exc):
                    return [f"rejection message missing {expect['error_contains']!r}: {exc}"]
                return []
            return ["expected a contract rejection, but the request was accepted"]

        try:
            request = OutcomeEvaluationRequest(**request_payload)
        except (ValidationError, ValueError) as exc:
            message = _format_validation_error(exc) if isinstance(exc, ValidationError) else str(exc)
            return [f"valid case rejected: {message[:200]}"]
        response = evaluate_goal_outcome(request, authorized=True)

    failures: list[str] = []
    dump = response.model_dump()
    if response.status != expect["status"]:
        failures.append(f"status mismatch (expected {expect['status']!r} from dataset)")
    # বাংলা (CodeQL py/clear-text-logging-sensitive-data): failure strings থেকে
    # response-derived (endpoint request থেকে এসেছে) values বাদ — শুধু dataset-side
    # expected values/structural hints print হয়। Debug-এ case id যথেষ্ট।
    if response.verifier_trusted is not expect["verifier_trusted"]:
        # বাংলা: 'verifier_trusted' key CodeQL maybeSecret ("trusted") heuristic-এ
        # sensitive source — value কখনো printed string-এ flow করানো যাবে না।
        failures.append("verifier_trusted mismatch (dataset expectation differs from response)")
    if response.status not in OUTCOME_STATUSES:
        failures.append("status outside contract enum")
    if response.blocker_code != payload.get("blocker_code"):
        failures.append(
            f"blocker_code echo mismatch (payload {payload.get('blocker_code')!r} from dataset)"
        )
    actual_statuses = [item.status for item in response.criteria]
    if actual_statuses != expect["criteria_statuses"]:
        failures.append(
            f"criteria_statuses mismatch (expected {expect['criteria_statuses']!r} from dataset)"
        )
    if [item.criterion_id for item in response.criteria] != [
        item["criterion_id"] for item in payload["acceptance_criteria"]
    ]:
        failures.append("criteria order/ids must follow acceptance_criteria order")

    # Hygiene: raw evidence references must never leave the endpoint.
    serialized = str(dump)
    for reference in references:
        if reference in serialized:
            failures.append(f"raw evidence reference leaked into response: {reference!r}")
    for criterion in response.criteria:
        for digest in criterion.evidence_digests:
            if digest != digest.lower() or len(digest) != 64 or any(
                char not in "0123456789abcdef" for char in digest
            ):
                # Digest value is endpoint-request-derived; never print it (CodeQL).
                failures.append("evidence digest not normalized lowercase sha256")
    if not isinstance(dump.get("note"), str) or "not an independent inspection" not in dump["note"]:
        failures.append("response must keep the honest aggregator note")
    return failures
