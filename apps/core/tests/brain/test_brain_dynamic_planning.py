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
    assert "field-name and type matches" in plan["dependency_note"]


def test_plan_links_only_exact_compatible_input_output_fields(monkeypatch) -> None:
    client = _client(monkeypatch)
    producer = {
        **CAPABILITIES[0],
        "description": "Search GitHub repository code and return matching files",
        "outputs": {
            "repository": {"type": "string", "required": True},
            "file_path": {"type": "string", "required": True},
            "untyped_id": {"type": "unknown", "required": True},
            "optional_ref": {"type": "string", "required": False},
        },
    }
    consumer = {
        **CAPABILITIES[1],
        "name": "github_open_file",
        "summary": "Open matching repository file",
        "description": "Read a selected file from a GitHub repository",
        "parameters": {
            "repository": {"type": "string", "required": True},
            "file_path": {"type": "string", "required": True},
            "untyped_id": {"type": "number", "required": True},
            "optional_ref": {"type": "string", "required": True},
        },
        "outputs": {"contents": {"type": "string", "required": True}},
    }
    response = _request(
        client,
        task="Search GitHub repository code, then open the matching file",
        capabilities=[producer, consumer],
    )

    assert response.status_code == 200
    plan = response.json()["plan"]["dynamic_plan"]
    assert [step["capability_name"] for step in plan["steps"]] == [
        "github_search_code",
        "github_open_file",
    ]
    assert plan["steps"][0]["depends_on"] == []
    assert plan["steps"][0]["expected_outputs"] == [
        "repository", "file_path", "untyped_id", "optional_ref"
    ]
    assert plan["steps"][1]["depends_on"] == ["step-1"]
    assert plan["steps"][1]["input_bindings"] == [
        {"input_name": "repository", "from_step": "step-1", "output_name": "repository"},
        {"input_name": "file_path", "from_step": "step-1", "output_name": "file_path"},
    ]
    assert "untyped_id" in plan["steps"][1]["required_inputs"]
    assert plan["execution_authorized"] is False


def test_no_authorized_snapshot_produces_no_action(monkeypatch) -> None:
    client = _client(monkeypatch)
    response = client.post(
        "/v1/brain/route",
        json={"task": "Search GitHub repository code for timeout handling"},
    )

    assert response.status_code == 200
    plan = response.json()["plan"]["dynamic_plan"]
    assert plan["status"] == "no_match"
    assert plan["steps"] == []
    assert plan["execution_authorized"] is False


def test_failed_step_adapts_to_alternative_and_caps_replans(monkeypatch) -> None:
    client = _client(monkeypatch)
    adaptive_goal = (
        "Search GitHub repository code for timeout handling, then compare it with docs"
    )
    failed = _request(
        client,
        task=adaptive_goal,
        previous_attempts=[{"capability_name": "github_search_code", "outcome": "failure"}],
    )
    assert failed.status_code == 200
    plan = failed.json()["plan"]["dynamic_plan"]
    assert plan["status"] == "proposed"
    assert plan["steps"][0]["capability_name"] == "docs_search"
    assert plan["adaptation_count"] == 1
    assert plan["budget"]["max_tool_calls"] == max(
        0, failed.json()["plan"]["budget"]["max_tool_calls"] - 1
    )

    exhausted = _request(
        client,
        task=adaptive_goal,
        previous_attempts=[
            {"capability_name": "github_search_code", "outcome": "failure"},
            {"capability_name": "docs_search", "outcome": "failure"},
        ],
        prior_adaptation_count=2,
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


def test_clarification_can_resume_a_partial_run_without_repeating_attempted_capability(monkeypatch) -> None:
    client = _client(monkeypatch)
    stopped = _request(
        client,
        previous_attempts=[{"capability_name": "github_search_code", "outcome": "partial"}],
    ).json()["plan"]["dynamic_plan"]
    assert stopped["status"] == "clarification_required"

    clarified = _request(
        client,
        clarification="I meant the product documentation, not repository code",
        previous_attempts=[{"capability_name": "github_search_code", "outcome": "partial"}],
    ).json()["plan"]["dynamic_plan"]
    assert clarified["status"] == "proposed"
    assert clarified["steps"][0]["capability_name"] == "docs_search"
    assert all(step["capability_name"] != "github_search_code" for step in clarified["steps"])


def test_failure_after_a_successful_dependency_can_replan_with_remaining_budget(monkeypatch) -> None:
    client = _client(monkeypatch)
    alternate = {
        **CAPABILITIES[1],
        "name": "docs_lookup",
        "summary": "Lookup documentation content",
        "description": "Search documentation pages for timeout information",
    }
    response = _request(
        client,
        task="Search GitHub repository code for timeout handling, then compare docs",
        capabilities=[*CAPABILITIES, alternate],
        previous_attempts=[
            {"capability_name": "github_search_code", "outcome": "success"},
            {"capability_name": "docs_search", "outcome": "failure"},
        ],
        prior_adaptation_count=1,
        remaining_budget={"max_steps": 1, "max_tool_calls": 1},
    )

    assert response.status_code == 200
    plan = response.json()["plan"]["dynamic_plan"]
    assert plan["status"] == "proposed"
    assert plan["steps"][0]["capability_name"] == "docs_lookup"
    assert plan["adaptation_count"] == 1
    assert plan["budget"]["max_steps"] == 1
    assert plan["budget"]["max_tool_calls"] == 1


def test_exhausted_deadline_blocks_further_steps(monkeypatch) -> None:
    response = _request(
        _client(monkeypatch),
        remaining_budget={"max_steps": 2, "max_tool_calls": 2, "deadline_ms": 0},
    )

    assert response.status_code == 200
    plan = response.json()["plan"]["dynamic_plan"]
    assert plan["status"] == "blocked"
    assert plan["steps"] == []
    assert plan["budget"]["deadline_ms"] == 0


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
