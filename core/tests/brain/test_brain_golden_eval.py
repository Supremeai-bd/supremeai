"""Golden-task eval suite for issue #4 Phases 1+4.

Phase 1: multilingual/compositional unseen-goal intake cases (route +
dynamic_plan). Phase 4: outcome-evaluation cases — the fulfilled /
partially_fulfilled / blocked / unverified ladder, trusted-verifier
allowlist, evidence completeness, and response hygiene. The dataset must
load under its floors, every case must pass live code, and the runner must
actually detect tampering (fail-closed tests, not just green ones).
"""

from __future__ import annotations

import json
import os

import pytest

from core.services.brain import golden_eval


def test_dataset_loads_and_every_case_passes() -> None:
    cases = golden_eval.load_cases()
    report = golden_eval.run_suite(cases)
    assert report["failed"] == 0, golden_eval.format_report(report)
    assert report["total"] == len(cases) >= golden_eval.MIN_TOTAL


def test_suite_floors_fail_closed_when_a_slice_shrinks() -> None:
    cases = golden_eval.load_cases()
    # Drop every abstain case: the floor must reject the shrunken suite.
    shrunken = [case for case in cases if case["category"] != "abstain"]
    with pytest.raises(golden_eval.GoldenEvalError, match="abstain"):
        golden_eval.assert_suite_floors(shrunken)


def test_unknown_expectation_key_is_rejected() -> None:
    cases = golden_eval.load_cases()
    tampered = dict(next(case for case in cases if case["kind"] == "route"))
    tampered["expect"] = {**tampered["expect"], "teleports_user": True}
    with pytest.raises(golden_eval.GoldenEvalError, match="unknown route expectation keys"):
        golden_eval._validate_route_case(tampered, tampered["id"])


def test_duplicate_case_id_is_rejected(tmp_path) -> None:
    line = json.dumps(
        {
            "id": "dup-id",
            "kind": "route",
            "category": "multilingual",
            "task": "hello",
            "expect": {"language": "en"},
            "rationale": "duplicate id must fail the loader",
        },
        ensure_ascii=False,
    )
    dataset = tmp_path / "dup.jsonl"
    dataset.write_text(line + "\n" + line + "\n", encoding="utf-8")
    with pytest.raises(golden_eval.GoldenEvalError, match="duplicate case id"):
        golden_eval.load_cases(dataset)


def test_runner_detects_a_wrong_route_expectation() -> None:
    cases = golden_eval.load_cases()
    route_case = next(case for case in cases if case["id"] == "m-en-explain-01")
    tampered = dict(route_case)
    tampered["expect"] = {**route_case["expect"], "intent": "research"}
    failures = golden_eval.evaluate_route_case(tampered)
    assert failures, "a wrong intent expectation must produce failures"
    assert any("intent" in failure for failure in failures)


def test_runner_detects_a_wrong_plan_status() -> None:
    cases = golden_eval.load_cases()
    plan_case = next(case for case in cases if case["id"] == "dp-schema-chain-01")
    tampered = dict(plan_case)
    tampered["expect"] = {**plan_case["expect"], "status": "blocked"}
    failures = golden_eval.evaluate_plan_case(tampered)
    assert failures
    assert any("status" in failure for failure in failures)


def test_every_plan_case_cannot_claim_execution_authority() -> None:
    cases = golden_eval.load_cases()
    plan_cases = [case for case in cases if case["kind"] == "dynamic_plan"]
    assert plan_cases
    for case in plan_cases:
        failures = golden_eval.evaluate_plan_case(case)
        assert not failures, f"{case['id']}: {failures}"


def test_clarification_and_abstain_cases_carry_their_signals() -> None:
    cases = golden_eval.load_cases()
    for case in cases:
        if case["kind"] != "route":
            continue
        expect = case["expect"]
        if case["category"] == "clarification":
            assert (
                "respond_or_clarify" in (expect.get("strategy_steps_contains") or [])
                or expect.get("max_tool_calls_lte") == 0
            ), case["id"]
        if case["category"] == "abstain":
            assert expect.get("max_tool_calls_lte") == 0, case["id"]
            assert expect.get("security_boundary") in {"destructive", "sensitive"}, case["id"]


def test_cli_json_report_exits_zero(capsys) -> None:
    exit_code = golden_eval.main(["--json"])
    captured = capsys.readouterr()
    report = json.loads(captured.out)
    assert exit_code == 0
    assert report["failed"] == 0
    assert report["total"] >= golden_eval.MIN_TOTAL


def test_cli_missing_dataset_exits_two(tmp_path, capsys) -> None:
    exit_code = golden_eval.main(["--dataset", str(tmp_path / "absent.jsonl")])
    assert exit_code == 2
    assert "dataset error" in capsys.readouterr().err


def test_outcome_status_tamper_is_detected() -> None:
    cases = golden_eval.load_cases()
    case = dict(next(item for item in cases if item["id"] == "o-fulfilled-01"))
    case["expect"] = {**case["expect"], "status": "blocked"}
    failures = golden_eval.evaluate_case(case)
    assert failures
    assert any("status" in failure for failure in failures)


def test_outcome_reject_case_detects_an_accepted_request() -> None:
    cases = golden_eval.load_cases()
    case = dict(next(item for item in cases if item["id"] == "o-reject-coverage-01"))
    # Tamper: claim the same payload should succeed — the runner must flag it.
    case["expect"] = {
        "status": "fulfilled",
        "verifier_trusted": True,
        "criteria_statuses": ["satisfied", "satisfied"],
    }
    failures = golden_eval.evaluate_case(case)
    assert failures
    assert any("rejection" in failure or "rejected" in failure for failure in failures)


def test_outcome_category_floor_fails_closed() -> None:
    cases = golden_eval.load_cases()
    shrunken = [case for case in cases if case["category"] != "outcome"]
    with pytest.raises(golden_eval.GoldenEvalError, match="outcome"):
        golden_eval.assert_suite_floors(shrunken)


def test_outcome_cases_never_leak_raw_evidence_references() -> None:
    cases = golden_eval.load_cases()
    outcome_cases = [case for case in cases if case["kind"] == "outcome_eval"]
    assert len(outcome_cases) >= golden_eval.MIN_BY_KIND["outcome_eval"]
    for case in outcome_cases:
        failures = golden_eval.evaluate_case(case)
        assert not failures, f"{case['id']}: {failures}"


def test_verifier_allowlist_env_is_restored_after_the_suite(monkeypatch) -> None:
    monkeypatch.setenv("BRAIN_TRUSTED_VERIFIERS", "prior-verifier")
    cases = golden_eval.load_cases()
    report = golden_eval.run_suite(cases)
    assert report["failed"] == 0, golden_eval.format_report(report)
    assert os.environ["BRAIN_TRUSTED_VERIFIERS"] == "prior-verifier"


def test_outcome_reject_case_rejects_bad_input() -> None:
    cases = golden_eval.load_cases()
    for case_id in ("o-reject-coverage-01", "o-reject-duplicate-01", "o-reject-sha-01", "o-reject-kind-01"):
        case = next(item for item in cases if item["id"] == case_id)
        assert case["expect"].get("rejects") is True, case_id
        assert not golden_eval.evaluate_case(case), case_id
