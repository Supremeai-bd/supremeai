"""Phase 1 goal contracts and Phase 4 evidence aggregation fail closed."""
from __future__ import annotations

from uuid import uuid4

from core.services.brain import main as brain_main
from fastapi.testclient import TestClient


def _client(monkeypatch, trusted_verifiers: str = "") -> TestClient:
    monkeypatch.setenv("ENV", "test")
    monkeypatch.delenv("RENDER", raising=False)
    monkeypatch.setenv("BRAIN_AUTH_TOKEN", "")
    monkeypatch.setenv("BRAIN_TRUSTED_VERIFIERS", trusted_verifiers)
    monkeypatch.setattr(brain_main, "BRAIN_AUTH_TOKEN", "")
    monkeypatch.setattr(brain_main, "get_experience_store", lambda: None)
    brain_main.DECISION_CACHE.clear()
    return TestClient(brain_main.app)


def _evaluation_payload(**overrides):
    return {
        "decision_id": str(uuid4()),
        "tenant_id": "tenant-a",
        "acceptance_criteria": [
            {"criterion_id": "result_present", "statement": "A result is returned"},
            {"criterion_id": "source_cited", "statement": "The result has a source"},
        ],
        "results": [
            {
                "criterion_id": "result_present",
                "status": "satisfied",
                "evidence": [{"kind": "external_observation", "reference": "private-output-ref", "sha256": "a" * 64}],
            },
            {
                "criterion_id": "source_cited",
                "status": "satisfied",
                "evidence": [{"kind": "test", "reference": "private-test-ref", "sha256": "b" * 64}],
            },
        ],
        "verified_by": "goal-evaluator",
        **overrides,
    }


def test_route_emits_explicit_goal_contract_without_inventing_criteria(monkeypatch) -> None:
    client = _client(monkeypatch)
    response = client.post(
        "/v1/brain/route",
        json={
            "task": "Find the current service health",
            "acceptance_criteria": [
                {"criterion_id": "health_status", "statement": "Return the live health status"}
            ],
            "goal_context": [{"kind": "unknown", "text": "Which environment is intended?"}],
        },
    )

    assert response.status_code == 200
    contract = response.json()["plan"]["goal_contract"]
    assert contract["schema_version"] == 1
    assert contract["goal_ref"] == response.json()["decision_id"]
    assert contract["criteria_source"] == "caller_supplied"
    assert contract["acceptance_criteria"][0]["criterion_id"] == "health_status"
    assert contract["context_items"][0]["kind"] == "unknown"
    assert contract["context_trust"] == "untrusted_caller_input"
    assert contract["uncertainty_status"] == "not_assessed"

    no_criteria = client.post("/v1/brain/route", json={"task": "Explain service health"})
    assert no_criteria.status_code == 200
    empty_contract = no_criteria.json()["plan"]["goal_contract"]
    assert empty_contract["acceptance_criteria"] == []
    assert empty_contract["criteria_source"] == "not_supplied"


def test_only_allowlisted_evidence_complete_verifier_can_report_fulfilled(monkeypatch) -> None:
    client = _client(monkeypatch, trusted_verifiers="goal-evaluator")
    response = client.post("/v1/brain/outcome/evaluate", json=_evaluation_payload())

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "fulfilled"
    assert body["verifier_trusted"] is True
    assert [item["evidence_digests"] for item in body["criteria"]] == [["a" * 64], ["b" * 64]]
    assert "private-output-ref" not in response.text
    assert "independent inspection" in body["note"]


def test_outcome_statuses_degrade_without_evidence_or_trusted_verifier(monkeypatch) -> None:
    client = _client(monkeypatch, trusted_verifiers="goal-evaluator")
    partial_payload = _evaluation_payload(
        results=[
            {"criterion_id": "result_present", "status": "satisfied", "evidence": [{"kind": "metric", "reference": "r1", "sha256": "c" * 64}]},
            {"criterion_id": "source_cited", "status": "not_satisfied", "evidence": [{"kind": "test", "reference": "r2", "sha256": "d" * 64}]},
        ]
    )
    partial = client.post("/v1/brain/outcome/evaluate", json=partial_payload)
    assert partial.status_code == 200
    assert partial.json()["status"] == "partially_fulfilled"

    blocked_payload = _evaluation_payload(
        results=[
            {"criterion_id": "result_present", "status": "not_satisfied", "evidence": [{"kind": "test", "reference": "r1", "sha256": "e" * 64}]},
            {"criterion_id": "source_cited", "status": "not_satisfied", "evidence": [{"kind": "test", "reference": "r2", "sha256": "f" * 64}]},
        ],
        blocker_code="capability_unavailable",
    )
    assert client.post("/v1/brain/outcome/evaluate", json=blocked_payload).json()["status"] == "blocked"

    untrusted = client.post(
        "/v1/brain/outcome/evaluate",
        json=_evaluation_payload(verified_by="unlisted-checker"),
    )
    assert untrusted.status_code == 200
    assert untrusted.json()["status"] == "unverified"
    assert untrusted.json()["verifier_trusted"] is False

    missing_evidence = client.post(
        "/v1/brain/outcome/evaluate",
        json=_evaluation_payload(results=[
            {"criterion_id": "result_present", "status": "satisfied", "evidence": []},
            {"criterion_id": "source_cited", "status": "satisfied", "evidence": [{"kind": "test", "reference": "r2", "sha256": "b" * 64}]},
        ]),
    )
    assert missing_evidence.status_code == 200
    assert missing_evidence.json()["status"] == "unverified"


def test_outcome_evaluation_requires_exact_criterion_coverage(monkeypatch) -> None:
    client = _client(monkeypatch, trusted_verifiers="goal-evaluator")
    response = client.post(
        "/v1/brain/outcome/evaluate",
        json=_evaluation_payload(results=[{
            "criterion_id": "result_present",
            "status": "satisfied",
            "evidence": [{"kind": "test", "reference": "r1", "sha256": "a" * 64}],
        }]),
    )
    assert response.status_code == 422


def test_route_contract_emits_structural_needs_clarification(monkeypatch) -> None:
    """F3 (Refs #2534): partial attempt + no clarification → contract state."""
    client = _client(monkeypatch)
    response = client.post(
        "/v1/brain/route",
        json={
            "task": "Continue the deployment",
            "previous_attempts": [
                {"capability_name": "deploy_app", "outcome": "partial"}
            ],
        },
    )

    assert response.status_code == 200
    contract = response.json()["plan"]["goal_contract"]
    assert contract["uncertainty_status"] == "needs_clarification"


def test_route_contract_marks_explicit_clarification_as_clarified(monkeypatch) -> None:
    """F3 (Refs #2534): explicit clarification field wins over partial history."""
    client = _client(monkeypatch)
    response = client.post(
        "/v1/brain/route",
        json={
            "task": "Continue the deployment",
            "previous_attempts": [
                {"capability_name": "deploy_app", "outcome": "partial"}
            ],
            "clarification": "Target the staging environment only.",
        },
    )

    assert response.status_code == 200
    contract = response.json()["plan"]["goal_contract"]
    assert contract["uncertainty_status"] == "clarified"


def test_route_contract_blank_clarification_stays_needs_clarification(
    monkeypatch,
) -> None:
    """F3 (Refs #2534): whitespace-only clarification is not a clarification."""
    client = _client(monkeypatch)
    response = client.post(
        "/v1/brain/route",
        json={
            "task": "Continue the deployment",
            "previous_attempts": [
                {"capability_name": "deploy_app", "outcome": "partial"}
            ],
            "clarification": "   ",
        },
    )

    assert response.status_code == 200
    contract = response.json()["plan"]["goal_contract"]
    assert contract["uncertainty_status"] == "needs_clarification"
