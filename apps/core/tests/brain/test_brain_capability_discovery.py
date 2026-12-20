"""Phase 2 capability snapshots stay caller-scoped and advisory."""
from __future__ import annotations

from core.services.brain import main as brain_main
from fastapi.testclient import TestClient

CAPABILITY = {
    "name": "github_search_code",
    "domain": "github",
    "risk": "read",
    "summary": "Search repository code.",
    "description": "Search code using caller-authorized repository access.",
    "parameters": {
        "query": {"type": "string", "required": True, "description": "Search expression."}
    },
    "availability": "registered",
    "contract_version": "unversioned",
    "trust": "untrusted_metadata",
}


def _configure(monkeypatch) -> TestClient:
    monkeypatch.setenv("ENV", "test")
    monkeypatch.delenv("RENDER", raising=False)
    monkeypatch.setenv("BRAIN_AUTH_TOKEN", "")
    monkeypatch.setattr(brain_main, "BRAIN_AUTH_TOKEN", "")
    monkeypatch.setattr(brain_main, "get_experience_store", lambda: None)
    brain_main.DECISION_CACHE.clear()
    return TestClient(brain_main.app)


def test_tenant_bound_catalog_snapshot_is_returned_as_untrusted_metadata(monkeypatch) -> None:
    client = _configure(monkeypatch)
    response = client.post(
        "/v1/brain/route",
        json={
            "task": "Search repository code for the timeout handler",
            "tenant_id": "tenant-a",
            "capabilities": [CAPABILITY],
            "capability_catalog_revision": 7,
            "capability_snapshot_id": "a" * 64,
        },
    )

    assert response.status_code == 200
    result = response.json()["capability_discovery"]
    assert result["status"] == "matches_found"
    assert result["catalog_revision"] == 7
    assert result["snapshot_id"] == "a" * 64
    assert result["capabilities"][0]["name"] == "github_search_code"
    assert result["capabilities"][0]["trust"] == "untrusted_metadata"
    assert "does not grant execution permission" in result["note"]


def test_capability_snapshot_requires_tenant_and_consistent_revision(monkeypatch) -> None:
    client = _configure(monkeypatch)
    without_tenant = client.post(
        "/v1/brain/route",
        json={
            "task": "Search repository code",
            "capabilities": [CAPABILITY],
            "capability_catalog_revision": 7,
            "capability_snapshot_id": "a" * 64,
        },
    )
    without_snapshot = client.post(
        "/v1/brain/route",
        json={
            "task": "Search repository code",
            "tenant_id": "tenant-a",
            "capabilities": [CAPABILITY],
            "capability_catalog_revision": 7,
        },
    )

    assert without_tenant.status_code == 422
    assert without_snapshot.status_code == 422


def test_catalog_descriptions_and_schemas_are_bounded(monkeypatch) -> None:
    client = _configure(monkeypatch)
    oversized = {**CAPABILITY, "description": "x" * 2_001}
    response = client.post(
        "/v1/brain/route",
        json={
            "task": "Search repository code",
            "tenant_id": "tenant-a",
            "capabilities": [oversized],
            "capability_catalog_revision": 7,
            "capability_snapshot_id": "a" * 64,
        },
    )
    assert response.status_code == 422

    oversized_outputs = {
        **CAPABILITY,
        "outputs": {
            f"field_{index}": {"type": "string", "required": True}
            for index in range(33)
        },
    }
    output_response = client.post(
        "/v1/brain/route",
        json={
            "task": "Search repository code",
            "tenant_id": "tenant-a",
            "capabilities": [oversized_outputs],
            "capability_catalog_revision": 7,
            "capability_snapshot_id": "a" * 64,
        },
    )
    assert output_response.status_code == 422

    oversized_name = {
        **CAPABILITY,
        "outputs": {"x" * 97: {"type": "string", "required": True}},
    }
    name_response = client.post(
        "/v1/brain/route",
        json={
            "task": "Search repository code",
            "tenant_id": "tenant-a",
            "capabilities": [oversized_name],
            "capability_catalog_revision": 7,
            "capability_snapshot_id": "a" * 64,
        },
    )
    assert name_response.status_code == 422
