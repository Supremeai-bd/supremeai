"""Unit tests for Tiny Brain MiniLM semantic encoder & hybrid experience recall."""
from __future__ import annotations

import os
from unittest import mock

from apps.core.services.brain import semantic_encoder
from apps.core.services.brain.experience_store import SupabaseDecisionMetadataStore


def test_minilm_disabled_by_default():
    semantic_encoder.reset_backend_for_tests()
    with mock.patch.dict(os.environ, {}, clear=True):
        assert semantic_encoder.is_enabled() is False
        assert semantic_encoder.encode("fix flaky ci test") is None


def test_cosine_and_hybrid_similarity():
    v1 = [1.0, 0.0, 0.0]
    v2 = [1.0, 0.0, 0.0]
    v3 = [0.0, 1.0, 0.0]
    assert semantic_encoder.cosine_similarity(v1, v2) == 1.0
    assert semantic_encoder.cosine_similarity(v1, v3) == 0.0
    # Fallback to lexical when vectors absent
    assert semantic_encoder.hybrid_similarity(0.4, None, v2) == 0.4
    # Blends 40% lexical + 60% semantic
    assert semantic_encoder.hybrid_similarity(0.0, v1, v2, semantic_weight=0.6) == 0.6


def test_experience_store_hybrid_recall_matches_semantic_paraphrase():
    store = SupabaseDecisionMetadataStore(
        supabase_url="https://example.supabase.co",
        service_role_key="s" * 32,
        hash_key="k" * 32,
    )
    stored_rows: list[dict] = []

    def fake_request(method, params, payload=None, table="decision_records"):
        if method == "POST":
            stored_rows.append(payload)
            return [payload]
        return stored_rows

    store._request = fake_request  # type: ignore[method-assign]

    # Two semantically identical goals with zero overlapping tokens
    fake_vec = [0.6, 0.8, 0.0]
    with mock.patch.object(semantic_encoder, "encode", return_value=fake_vec):
        store.record(
            {
                "decision_id": "11111111-1111-1111-1111-111111111111",
                "tenant_id": "tenant-1",
                "goal": "repair broken pipeline",
                "consent_to_learn": True,
                "verified": True,
                "verified_by": "ci-guard",
                "outcome": "success",
                "strategy": {"key": "fix-ci", "steps": ["inspect_logs", "patch"]},
                "verification_evidence": [{"kind": "test", "reference": "pytest", "sha256": "a" * 64}],
            }
        )
        assert stored_rows[0]["policy_context"]["goal_embedding"] == fake_vec

        recalled = store.recall(tenant_id="tenant-1", goal="mend failing workflow")
        assert recalled["status"] == "matched"
        assert recalled["recommended_strategy"]["strategy"]["key"] == "fix-ci"
        assert recalled["recommended_strategy"]["similarity"] >= 0.6
