"""Phase 3 advisory planning stays bounded and never executes capabilities."""
from __future__ import annotations

from core.services.brain import main as brain_main
from fastapi.testclient import TestClient

CAPABILITIES = [
    {
        "name": "github_search_code",
        "domain": "github",
        "risk": "read",
        "summary": "Search repository code",
        "description": "Search code in caller-authorized repositories",
        "parameters": {
            "query": {"type": "string", "required": True, "description": "Search expression"}
        },
        "availability": "registered",
        "contract_version": "unversioned",
        "trust": "untrusted_metadata",
    },
    {
        "name": "docs_search",
        "domain": "docs",
        "risk": "read",
        "summary": "Search product docs",
        "description": "Search documentation pages using a query",
        "parameters": {
            "query": {"type": "string", "required": True, "description": "Search expression"}
        },
        "availability": "registered",
        "contract_version": "unversioned",
        "trust": "untrusted_metadata",
    },
]


def _client(monkeypatch) -> TestClient:
    monkeypatch.setenv("ENV", "test")
    monkeypatch.delenv("RENDER", raising=False)
    monkeypatch.setenv("BRAIN_AUTH_TOKEN", "")
    monkeypatch.setattr(brain_main, "BRAIN_AUTH_TOKEN", "")
    monkeypatch.setattr(brain_main, "get_experience_store", lambda: None)
    brain_main.DECISION_CACHE.clear()
    return TestClient(brain_main.app)


def _request(client: TestClient, **extra):
    return client.post(
        "/v1/brain/route",
        json={
            "task": "Search GitHub repository code for timeout handling",
            "tenant_id": "tenant-a",
            "capabilities": CAPABILITIES,
            "capability_catalog_revision": 4,
            "capability_snapshot_id": "b" * 64,
            **extra,
        },
    )


def test_planner_selects_from_live_metadata_without_granting_execution(monkeypatch) -> None:
    response = _request(_client(monkeypatch))

    assert response.status_code == 200
    plan = response.json()["plan"]["dynamic_plan"]
    assert plan["status"] == "proposed"
    assert plan["steps"][0]["capability_name"] == "github_search_code"
    assert plan["execution_authorized"] is False
    assert plan["execution_boundary"] == "gateway_mcp_only"
    assert plan["steps"][0]["depends_on"] == []
    assert "input schemas only" in plan["dependency_note"]


def test_failed_step_adapts_to_alternative_and_caps_replans(monkeypatch) -> None:
    client = _client(monkeypatch)
    failed = _request(
        client,
        previous_attempts=[{"capability_name": "github_search_code", "outcome": "failure"}],
    )
    assert failed.status_code == 200
    plan = failed.json()["plan"]["dynamic_plan"]
    assert plan["status"] == "proposed"
    assert plan["steps"][0]["capability_name"] == "docs_search"
    assert plan["adaptation_count"] == 1

    exhausted = _request(
        client,
        previous_attempts=[
            {"capability_name": "github_search_code", "outcome": "failure"},
            {"capability_name": "docs_search", "outcome": "failure"},
        ],
    )
    assert exhausted.status_code == 200
    assert exhausted.json()["plan"]["dynamic_plan"]["status"] == "blocked"
    assert exhausted.json()["plan"]["dynamic_plan"]["steps"] == []


def test_success_never_claims_fulfillment_and_partial_stops_for_clarification(monkeypatch) -> None:
    client = _client(monkeypatch)
    success = _request(
        client,
        previous_attempts=[{"capability_name": "github_search_code", "outcome": "success"}],
    ).json()["plan"]["dynamic_plan"]
    partial = _request(
        client,
        previous_attempts=[{"capability_name": "github_search_code", "outcome": "partial"}],
    ).json()["plan"]["dynamic_plan"]

    assert success["status"] == "awaiting_verification"
    assert success["steps"] == []
    assert success["execution_authorized"] is False
    assert partial["status"] == "clarification_required"
    assert partial["steps"] == []


def test_risk_and_destructive_boundaries_are_fail_closed(monkeypatch) -> None:
    client = _client(monkeypatch)
    write_capabilities = [{**CAPABILITIES[0], "risk": "write"}]
    response = client.post(
        "/v1/brain/route",
        json={
            "task": "Search GitHub repository code",
            "tenant_id": "tenant-a",
            "capabilities": write_capabilities,
            "capability_catalog_revision": 4,
            "capability_snapshot_id": "c" * 64,
        },
    )
    destructive = client.post(
        "/v1/brain/route",
        json={
            "task": "delete production repository data",
            "tenant_id": "tenant-a",
            "capabilities": CAPABILITIES,
            "capability_catalog_revision": 4,
            "capability_snapshot_id": "d" * 64,
        },
    )

    write_plan = response.json()["plan"]["dynamic_plan"]
    destructive_plan = destructive.json()["plan"]["dynamic_plan"]
    assert write_plan["status"] == "approval_required"
    assert write_plan["steps"][0]["approval_required"] is True
    assert destructive_plan["status"] == "approval_required"
    assert destructive_plan["steps"] == []
    assert destructive_plan["budget"]["max_tool_calls"] == 0


def test_attempt_contract_is_bounded_and_untrusted(monkeypatch) -> None:
    client = _client(monkeypatch)
    too_many = _request(
        client,
        previous_attempts=[
            {"capability_name": f"tool_{i}", "outcome": "failure"} for i in range(4)
        ],
    )
    invalid_evidence = _request(
        client,
        previous_attempts=[
            {"capability_name": "github_search_code", "outcome": "failure", "evidence_ref": "raw data"}
        ],
    )

    assert too_many.status_code == 422
    assert invalid_evidence.status_code == 422

    stale_observation = _request(
        client,
        previous_attempts=[{"capability_name": "revoked_tool", "outcome": "success"}],
    ).json()["plan"]["dynamic_plan"]
    assert stale_observation["status"] == "proposed"
    assert stale_observation["steps"][0]["capability_name"] == "github_search_code"
