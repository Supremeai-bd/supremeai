"""Tests for verified, privacy-minimized Brain strategy experience reuse."""
from __future__ import annotations

from typing import Any
from uuid import NAMESPACE_URL, uuid5

import pytest
from core.services.brain import main as brain_main
from core.services.brain.experience_store import SupabaseDecisionMetadataStore
from fastapi.testclient import TestClient


class FakeDecisionStore(SupabaseDecisionMetadataStore):
    def __init__(self) -> None:
        super().__init__(
            supabase_url="https://unit-test.supabase.co",
            service_role_key="test-service-role-key",
            hash_key="stable-test-hmac-key-for-brain-tests-2026",
        )
        self.rows: list[dict[str, Any]] = []
        self.shadow_rows: list[dict[str, Any]] = []

    def _request(
        self,
        method: str,
        params: dict[str, str],
        payload: dict[str, Any] | None = None,
        *,
        table: str = "decision_metadata",
    ) -> Any:
        if method == "POST":
            assert payload is not None
            if table == "brain_shadow_comparisons":
                self.shadow_rows.append(payload)
            else:
                self.rows.append(payload)
            return []
        tenant_filter = params["tenant_id"].removeprefix("eq.")
        return [row for row in self.rows if row["tenant_id"] == tenant_filter]


def _evidence(ref: str = "ci:run-17") -> list[dict[str, str]]:
    return [{"kind": "test", "reference": ref, "sha256": "a" * 64}]


def _record(
    store: FakeDecisionStore,
    *,
    decision_id: str,
    tenant_id: str = "tenant-a",
    outcome: str = "success",
    verified: bool = True,
    strategy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return store.record(
        {
            "decision_id": str(uuid5(NAMESPACE_URL, decision_id)),
            "tenant_id": tenant_id,
            "goal": "Improve website loading performance using images and caching",
            "strategy": strategy or {"key": "measure_then_cache", "steps": ["measure", "cache"]},
            "outcome": outcome,
            "consent_to_learn": True,
            "verified": verified,
            "verified_by": "gateway_verifier",
            "verification_evidence": _evidence(),
        }
    )


def test_verified_success_is_recalled_and_unverified_records_are_not_reused() -> None:
    store = FakeDecisionStore()
    _record(store, decision_id="decision-verified")
    _record(store, decision_id="decision-unverified", verified=False, outcome="failure")

    recalled = store.recall(
        tenant_id="tenant-a",
        goal="Improve website loading performance with caching",
    )

    assert recalled["status"] == "matched"
    assert recalled["recommended_strategy"]["strategy"]["key"] == "measure_then_cache"
    assert recalled["recommended_strategy"]["advisory_only"] is True
    assert recalled["avoid_strategies"] == []
    assert store.rows[0]["outcome"] == "success"
    assert store.rows[1]["outcome"] == "pending"


def test_verified_failure_is_returned_as_avoid_guidance_and_tenant_scoped() -> None:
    store = FakeDecisionStore()
    _record(store, decision_id="decision-failed", outcome="failure")
    _record(store, decision_id="other-tenant", tenant_id="tenant-b", outcome="success")

    recalled = store.recall(
        tenant_id="tenant-a",
        goal="Improve website loading performance with caching",
    )

    assert recalled["status"] == "matched"
    assert recalled["recommended_strategy"] is None
    assert recalled["avoid_strategies"][0]["strategy"]["key"] == "measure_then_cache"
    assert recalled["avoid_strategies"][0]["verified_failures"] == 1


def test_persisted_contract_does_not_store_raw_goal_or_raw_evidence() -> None:
    store = FakeDecisionStore()
    goal = "Improve website loading performance using images and caching"
    store.record(
        {
            "decision_id": str(uuid5(NAMESPACE_URL, "decision-privacy")),
            "tenant_id": "tenant-a",
            "goal": goal,
            "strategy": {"key": "measure_then_cache", "steps": ["measure", "cache"]},
            "outcome": "success",
            "consent_to_learn": True,
            "verified": True,
            "verified_by": "ci_verifier",
            "verification_evidence": _evidence("ci:run-17"),
        }
    )
    serialized = str(store.rows[0])
    assert goal not in serialized
    assert "ci:run-17" in serialized
    assert store.rows[0]["policy_context"]["goal_fingerprint"]
    assert store.rows[0]["policy_context"]["goal_term_hmacs"]


def test_verified_outcome_requires_evidence_and_consent() -> None:
    store = FakeDecisionStore()
    base = {
        "decision_id": str(uuid5(NAMESPACE_URL, "no-evidence")),
        "tenant_id": "tenant-a",
        "goal": "Improve website loading performance with caching",
        "strategy": {"key": "measure_then_cache", "steps": ["measure"]},
        "outcome": "success",
        "consent_to_learn": True,
        "verified": True,
        "verified_by": "gateway_verifier",
        "verification_evidence": [],
    }
    with pytest.raises(ValueError, match="requires at least one evidence"):
        store.record(base)
    base["consent_to_learn"] = False
    with pytest.raises(ValueError, match="consent is required"):
        store.record(base)


def test_brain_route_surfaces_tenant_scoped_guidance_without_caching(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV", "test")
    monkeypatch.delenv("RENDER", raising=False)
    monkeypatch.setenv("BRAIN_AUTH_TOKEN", "")
    monkeypatch.setattr(brain_main, "BRAIN_AUTH_TOKEN", "")
    store = FakeDecisionStore()
    _record(store, decision_id="verified-plan")
    monkeypatch.setattr(brain_main, "get_experience_store", lambda: store)
    brain_main.DECISION_CACHE.clear()
    client = TestClient(brain_main.app)
    payload = {"task": "Improve website loading performance with caching", "tenant_id": "tenant-a"}

    first = client.post("/v1/brain/route", json=payload)
    second = client.post("/v1/brain/route", json=payload)

    assert first.status_code == second.status_code == 200
    first_json, second_json = first.json(), second.json()
    assert first_json["plan"]["learning_guidance"]["recommended_strategy"]["strategy"]["key"] == "measure_then_cache"
    assert first_json["plan"]["learning_guidance"]["recommended_strategy"]["advisory_only"] is True
    assert first_json["plan"]["strategy_selection"]["source"] == "verified_experience"
    assert first_json["plan"]["strategy_selection"]["strategy"]["key"] == "measure_then_cache"
    assert first_json["cached"] is False and second_json["cached"] is False
    assert first_json["decision_id"] != second_json["decision_id"]


def _writer_headers() -> dict[str, str]:
    return {
        "X-Brain-Token": "route-secret",
        "X-Brain-Experience-Write-Token": "learning-writer-secret",
    }


def _experience_payload() -> dict[str, Any]:
    return {
        "decision_id": str(uuid5(NAMESPACE_URL, "decision-api")),
        "tenant_id": "tenant-a",
        "goal": "Improve website loading performance with caching",
        "strategy": {"key": "measure_then_cache", "steps": ["measure", "cache"]},
        "outcome": "success",
        "consent_to_learn": True,
        "verified": True,
        "verified_by": "gateway_verifier",
        "verification_evidence": _evidence(),
    }


def test_record_experience_endpoint_requires_both_writer_auth_and_consent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("BRAIN_AUTH_TOKEN", "route-secret")
    monkeypatch.setenv("BRAIN_EXPERIENCE_WRITE_TOKEN", "learning-writer-secret")
    monkeypatch.setenv("BRAIN_TRUSTED_VERIFIERS", "gateway_verifier")
    monkeypatch.setattr(brain_main, "BRAIN_AUTH_TOKEN", "route-secret")
    store = FakeDecisionStore()
    monkeypatch.setattr(brain_main, "get_experience_store", lambda: store)
    client = TestClient(brain_main.app)

    unauthorized = client.post("/v1/brain/experience", json=_experience_payload())
    saved = client.post("/v1/brain/experience", json=_experience_payload(), headers=_writer_headers())
    no_consent_payload = {
        **_experience_payload(),
        "decision_id": str(uuid5(NAMESPACE_URL, "decision-no-consent")),
        "consent_to_learn": False,
    }
    no_consent = client.post("/v1/brain/experience", json=no_consent_payload, headers=_writer_headers())

    assert unauthorized.status_code == 401
    assert saved.status_code == 200
    assert saved.json()["reusable"] is True
    assert no_consent.status_code == 403
    assert len(store.rows) == 1


def test_verified_experience_requires_allowlisted_verifier(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("BRAIN_AUTH_TOKEN", "route-secret")
    monkeypatch.setenv("BRAIN_EXPERIENCE_WRITE_TOKEN", "learning-writer-secret")
    monkeypatch.setenv("BRAIN_TRUSTED_VERIFIERS", "another_verifier")
    monkeypatch.setattr(brain_main, "BRAIN_AUTH_TOKEN", "route-secret")
    monkeypatch.setattr(brain_main, "get_experience_store", lambda: FakeDecisionStore())
    response = TestClient(brain_main.app).post(
        "/v1/brain/experience", json=_experience_payload(), headers=_writer_headers()
    )
    assert response.status_code == 403


def test_baseline_verifier_accepted_without_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Checked-in baseline trust works even when BRAIN_TRUSTED_VERIFIERS is unset (Refs #3134)."""
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("BRAIN_AUTH_TOKEN", "route-secret")
    monkeypatch.setenv("BRAIN_EXPERIENCE_WRITE_TOKEN", "learning-writer-secret")
    monkeypatch.delenv("BRAIN_TRUSTED_VERIFIERS", raising=False)
    monkeypatch.setattr(brain_main, "BRAIN_AUTH_TOKEN", "route-secret")
    store = FakeDecisionStore()
    monkeypatch.setattr(brain_main, "get_experience_store", lambda: store)
    payload = _experience_payload()
    payload["verified_by"] = "zai-studio-agent"
    response = TestClient(brain_main.app).post(
        "/v1/brain/experience", json=payload, headers=_writer_headers()
    )
    assert response.status_code == 200
    assert response.json()["reusable"] is True
    assert len(store.rows) == 1


def test_unknown_verifier_still_rejected_with_baseline(monkeypatch: pytest.MonkeyPatch) -> None:
    """Baseline merge must not widen trust to unknown verifiers (fail-closed, Refs #3134)."""
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("BRAIN_AUTH_TOKEN", "route-secret")
    monkeypatch.setenv("BRAIN_EXPERIENCE_WRITE_TOKEN", "learning-writer-secret")
    monkeypatch.setenv("BRAIN_TRUSTED_VERIFIERS", "another_verifier")
    monkeypatch.setattr(brain_main, "BRAIN_AUTH_TOKEN", "route-secret")
    monkeypatch.setattr(brain_main, "get_experience_store", lambda: FakeDecisionStore())
    payload = _experience_payload()
    payload["verified_by"] = "rogue-verifier"
    response = TestClient(brain_main.app).post(
        "/v1/brain/experience", json=payload, headers=_writer_headers()
    )
    assert response.status_code == 403


def test_record_experience_fails_closed_when_durable_store_is_unconfigured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("BRAIN_AUTH_TOKEN", "route-secret")
    monkeypatch.setenv("BRAIN_EXPERIENCE_WRITE_TOKEN", "learning-writer-secret")
    monkeypatch.setenv("BRAIN_TRUSTED_VERIFIERS", "gateway_verifier")
    monkeypatch.setattr(brain_main, "BRAIN_AUTH_TOKEN", "route-secret")
    monkeypatch.setattr(brain_main, "get_experience_store", lambda: None)
    response = TestClient(brain_main.app).post(
        "/v1/brain/experience", json=_experience_payload(), headers=_writer_headers()
    )
    assert response.status_code == 503


def test_storage_configuration_requires_dedicated_service_role_and_hash_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_KEY", "not-a-service-role-key")
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    monkeypatch.setenv("BRAIN_EXPERIENCE_HASH_KEY", "stable-key")
    assert SupabaseDecisionMetadataStore.from_env() is None
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "service-role")
    monkeypatch.setenv("BRAIN_EXPERIENCE_HASH_KEY", "short")
    assert SupabaseDecisionMetadataStore.from_env() is None


def test_record_shadow_comparison_stores_only_bounded_telemetry() -> None:
    store = FakeDecisionStore()
    store.record_shadow_comparison(
        decision_id="decision-42",
        tenant_id="tenant-a",
        comparison={
            "agree": False,
            "differences": ["intent", "required_capabilities"],
            "legacy": {"intent": "generate_image"},
            "semantic": {
                "intent": "general",
                "classifier": "semantic-experience-v1",
                "classification_score": 0.0517,
                "abstain": True,
            },
        },
    )
    assert len(store.shadow_rows) == 1
    row = store.shadow_rows[0]
    assert row["decision_id"] == "decision-42"
    assert row["agree"] is False
    assert row["differences"] == ["intent", "required_capabilities"]
    assert row["legacy_intent"] == "generate_image"
    assert row["semantic_classifier"] == "semantic-experience-v1"
    assert row["semantic_confidence"] == 0.0517
    assert row["semantic_abstain"] is True
    # Telemetry must never carry raw task text or free-form payloads.
    assert set(row) == {
        "decision_id",
        "tenant_id",
        "agree",
        "differences",
        "legacy_intent",
        "semantic_intent",
        "semantic_classifier",
        "semantic_confidence",
        "semantic_abstain",
    }
    assert store.rows == []


def test_shadow_route_persists_comparison_telemetry_best_effort(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV", "test")
    monkeypatch.delenv("RENDER", raising=False)
    monkeypatch.setenv("BRAIN_AUTH_TOKEN", "")
    monkeypatch.setattr(brain_main, "BRAIN_AUTH_TOKEN", "")
    store = FakeDecisionStore()
    monkeypatch.setattr(brain_main, "get_experience_store", lambda: store)
    brain_main.DECISION_CACHE.clear()
    client = TestClient(brain_main.app)

    response = client.post(
        "/v1/brain/route",
        json={
            "task": "create a picture of a boat on a lake at sunset",
            "tenant_id": "tenant-a",
            "planner_mode": "shadow",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["planner_comparison"]["agree"] in {True, False}
    assert len(store.shadow_rows) == 1
    assert store.shadow_rows[0]["decision_id"] == body["decision_id"]
    assert "boat" not in str(store.shadow_rows[0])
