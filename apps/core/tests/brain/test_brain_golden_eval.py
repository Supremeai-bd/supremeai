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


def test_goal_contract_cases_all_pass_and_meet_floor() -> None:
    cases = golden_eval.load_cases()
    contract_cases = [case for case in cases if case["kind"] == "goal_contract"]
    assert len(contract_cases) >= golden_eval.MIN_BY_KIND["goal_contract"]
    for case in contract_cases:
        failures = golden_eval.evaluate_case(case)
        assert not failures, f"{case['id']}: {failures}"


def test_goal_contract_wrong_status_is_detected() -> None:
    cases = golden_eval.load_cases()
    case = dict(next(item for item in cases if item["id"] == "gc-en-roundtrip-leg1-01"))
    case["expect"] = {**case["expect"], "uncertainty_status": "clarified"}
    failures = golden_eval.evaluate_case(case)
    assert failures
    assert any("uncertainty_status" in failure for failure in failures)


def test_goal_contract_roundtrip_is_language_independent() -> None:
    cases = golden_eval.load_cases()
    legs = {
        language: [
            item
            for item in cases
            if item["kind"] == "goal_contract" and item["expect"].get("language") == language
            and "roundtrip" in item["id"]
        ]
        for language in ("bn", "bn-Latn", "en")
    }
    for language, items in legs.items():
        assert len(items) == 2, f"{language}: expected a leg1+leg2 pair, got {len(items)}"
    # Leg 1s carry identical structural input across languages: same status must follow.
    leg1_structures = {
        language: next(item for item in items if "leg1" in item["id"])["input"]
        for language, items in legs.items()
    }
    assert leg1_structures["bn"] == leg1_structures["bn-Latn"] == leg1_structures["en"]
    for language, items in legs.items():
        statuses = {
            "leg1": next(item for item in items if "leg1" in item["id"])["expect"]["uncertainty_status"],
            "leg2": next(item for item in items if "leg2" in item["id"])["expect"]["uncertainty_status"],
        }
        assert statuses == {"leg1": "needs_clarification", "leg2": "clarified"}, language


def test_goal_contract_structural_rule_is_pinned_in_code() -> None:
    from core.services.brain.main import RouteRequest, assess_uncertainty_status

    partial = [{"capability_name": "docs_draft", "outcome": "partial"}]
    assert assess_uncertainty_status(RouteRequest(task="x", previous_attempts=partial)) == "needs_clarification"
    assert (
        assess_uncertainty_status(RouteRequest(task="x", clarification="  fix it  ", previous_attempts=partial))
        == "clarified"
    )
    assert assess_uncertainty_status(RouteRequest(task="x")) == "not_assessed"
    # Whitespace-only clarification does not count (strip rule).
    assert (
        assess_uncertainty_status(RouteRequest(task="x", clarification="   ", previous_attempts=partial))
        == "needs_clarification"
    )
    # Clarification alone is sufficient; non-partial outcomes never trigger it.
    assert assess_uncertainty_status(RouteRequest(task="x", clarification="done")) == "clarified"
    assert (
        assess_uncertainty_status(
            RouteRequest(task="x", previous_attempts=[{"capability_name": "a", "outcome": "failure"}])
        )
        == "not_assessed"
    )


def test_goal_contract_unknown_expect_key_is_rejected() -> None:
    cases = golden_eval.load_cases()
    tampered = dict(next(item for item in cases if item["kind"] == "goal_contract"))
    tampered["expect"] = {**tampered["expect"], "reads_task_text": True}
    with pytest.raises(ValueError, match="unknown goal-contract expectation keys"):
        golden_eval.validate_goal_contract_case(tampered)


def test_goal_contract_kind_floor_fails_closed() -> None:
    cases = golden_eval.load_cases()
    shrunken = [case for case in cases if case["kind"] != "goal_contract"]
    with pytest.raises(golden_eval.GoldenEvalError, match="goal_contract"):
        golden_eval.assert_suite_floors(shrunken)


def _alt_capability(name: str, terms: list[str], *, domain: str = "ops"):
    from core.services.brain.brain_dynamic_planner import DiscoveredCapability

    return DiscoveredCapability(
        name=name,
        domain=domain,
        risk="read",
        summary=" ".join(terms),
        description=" ".join(terms),
        parameters={},
        outputs={},
    )


def _alternatives(goal: str, capabilities, attempts=None) -> tuple[list[str], list[str]]:
    from core.services.brain.brain_dynamic_planner import (
        PreviousCapabilityAttempt,
        build_dynamic_plan,
    )

    plan = build_dynamic_plan(
        goal=goal,
        capabilities=capabilities,
        budget={"max_steps": 3, "max_tool_calls": 3, "deadline_ms": 15000},
        requires_confirmation=False,
        security_boundary="none",
        previous_attempts=[PreviousCapabilityAttempt(**item) for item in attempts or []],
    )
    return [step.capability_name for step in plan.steps], plan.alternatives


def test_alternatives_follow_relevance_rank_order() -> None:
    steps, alternatives = _alternatives(
        "quarterly report archive file the records",
        [
            _alt_capability("zulu_report", ["quarterly", "report", "archive", "file"]),
            _alt_capability("alpha_notes", ["quarterly", "report"]),
            _alt_capability("beta_digest", ["quarterly"]),
            _alt_capability("gamma_clip", ["quarterly"]),
        ],
    )
    assert steps == ["zulu_report"]
    assert alternatives == ["alpha_notes", "beta_digest", "gamma_clip"]


def test_alternatives_tiebreak_is_alphabetical() -> None:
    # Equal scores: seed and rank both resolve name ASC (mike before zara).
    steps, alternatives = _alternatives(
        "inventory scan",
        [
            _alt_capability("mike_probe", ["inventory", "scan"]),
            _alt_capability("zara_scan", ["inventory", "scan"]),
            _alt_capability("oscar_fill", ["inventory"]),
        ],
    )
    assert steps == ["mike_probe"]
    assert alternatives == ["zara_scan", "oscar_fill"]


def test_alternatives_exclude_attempted_and_zero_score_capabilities() -> None:
    # Top scorer in previous_attempts never enters ranking at all.
    steps, alternatives = _alternatives(
        "analyze crash log",
        [
            _alt_capability("crash_report", ["crash", "log", "analyze"]),
            _alt_capability("parse_crash", ["crash", "log"]),
            _alt_capability("summarize_crash", ["crash"]),
        ],
        attempts=[{"capability_name": "crash_report", "outcome": "failure"}],
    )
    assert steps == ["parse_crash"]
    assert alternatives == ["summarize_crash"]
    assert "crash_report" not in steps + alternatives
    # Zero goal-term overlap: never ranked, never offered.
    steps, alternatives = _alternatives(
        "invoice ledger audit balance",
        [
            _alt_capability("deep_scan", ["invoice", "ledger", "audit", "balance"]),
            _alt_capability("tally_one", ["invoice"]),
            _alt_capability("noise_unrelated", ["banana", "recipe"], domain="culinary"),
        ],
    )
    assert steps == ["deep_scan"]
    assert alternatives == ["tally_one"]
    assert "noise_unrelated" not in alternatives


def test_alternatives_exclude_selected_steps_and_cap_at_three() -> None:
    # Schema-bound pair becomes steps; the unbound remainder is the only alternative.
    from core.services.brain.brain_dynamic_planner import DiscoveredCapability

    steps, alternatives = _alternatives(
        "fetch customer feedback cluster topics archive mailbox",
        [
            DiscoveredCapability(
                name="collect_feed", domain="ops", risk="read",
                summary="fetch customer feedback", description="fetch customer feedback",
                parameters={}, outputs={"feedback": {"type": "string", "required": True}},
            ),
            DiscoveredCapability(
                name="cluster_topics", domain="ops", risk="read",
                summary="cluster feedback topics", description="cluster feedback topics",
                parameters={"feedback": {"type": "string", "required": True}},
                outputs={"topics": {"type": "string", "required": True}},
            ),
            _alt_capability("archive_mail", ["archive", "mailbox", "mail"]),
        ],
    )
    assert steps == ["collect_feed", "cluster_topics"]
    assert alternatives == ["archive_mail"]
    assert not set(steps) & set(alternatives)
    # Cap: five ranked matchers still yield at most three alternatives.
    steps, alternatives = _alternatives(
        "weather forecast storm rain",
        [
            _alt_capability("top_match", ["weather", "forecast", "storm", "rain"]),
            _alt_capability("second_alp", ["weather", "forecast", "storm"]),
            _alt_capability("third_bet", ["weather", "forecast"]),
            _alt_capability("fourth_gam", ["weather"]),
            _alt_capability("fifth_del", ["weather"]),
        ],
    )
    assert steps == ["top_match"]
    assert alternatives == ["second_alp", "third_bet", "fifth_del"]
    assert len(alternatives) <= 3
