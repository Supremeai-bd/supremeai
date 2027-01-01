"""tests/brain/test_teaching_verifier.py — Verified Continuous Teaching ৪-গেট চুক্তি (#3306).

বাংলা: teach intake সবসময় Quarantine; promotion শুধুই deterministic গেটে। এই টেস্ট
প্রতিটি গেটের সিদ্ধান্ত পিন করে — Gate 1 (schema/hygiene/dedup), Gate 2 (anti-poisoning),
Gate 3 (beneficial proof + golden anti-overbroad + teacher trust-ladder), Gate 4
(endpoint promotion: packet lifecycle + verified experience row + rate limit)।
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from core.services.brain import main as brain_main
from core.services.brain.experience_store import SupabaseDecisionMetadataStore
from core.services.brain.teaching_verifier import (
    TeachingPacketError,
    load_golden_guard_cases,
    normalize_teaching_packet,
    packet_fingerprints,
    verify_teaching_packet,
)
from fastapi.testclient import TestClient


class FakeTeachStore(SupabaseDecisionMetadataStore):
    """In-memory double: experience ও teach-packet rows একই টেবিল-আকৃতিতে রাখে।"""

    def __init__(self) -> None:
        super().__init__(
            supabase_url="https://unit-test.supabase.co",
            service_role_key="test-service-role-key",
            hash_key="stable-test-hmac-key-for-brain-tests-2026",
        )
        self.rows: list[dict[str, Any]] = []

    def _request(self, method: str, params: dict[str, str], payload: dict[str, Any] | None = None, *, table: str = "decision_metadata") -> Any:
        if method == "POST":
            assert payload is not None
            self.rows.append(payload)
            return []
        if method == "PATCH":
            target_id = params["id"].removeprefix("eq.")
            for row in self.rows:
                if row.get("id") == target_id:
                    row.update(payload or {})
            return []
        task_filter = params.get("task_type", "").removeprefix("eq.")
        return [row for row in self.rows if not task_filter or row.get("task_type") == task_filter]


def _packet(**overrides: Any) -> dict[str, Any]:
    base = {
        "teacher_agent": "zai-studio-agent",
        "category": "planning",
        "goal": "help me organize my study plan for exams",
        "strategy_key": "exam_study_planner",
        "strategy_steps": ["gather_topics", "prioritize_by_weight", "schedule_daily_blocks"],
        "notes": "",
        "evidence": [{"kind": "test", "reference": "ci:run-42", "sha256": "a" * 64}],
        "consent_to_learn": True,
    }
    base.update(overrides)
    return base


def test_gate1_valid_packet_is_verified_live():
    report = verify_teaching_packet(_packet())
    assert report["status"] == "verified_live"
    assert [g["name"] for g in report["gates"]][:3] == ["schema_dedup_hygiene", "security_anti_poisoning", "beneficial_proof"]
    assert report["gates_sha256"]


def test_gate1_rejects_secret_and_pii():
    # বাংলা: hygiene ব্যর্থতা রেইজ নয় — structured rejected report (g1 failed)।
    secret_report = verify_teaching_packet(_packet(notes="use token=ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ12345"))
    assert secret_report["status"] == "rejected"
    assert secret_report["gates"][0]["detail"] == "hygiene violation: secret_pattern"
    pii_report = verify_teaching_packet(_packet(goal="call the owner at john.doe@example.com for the plan"))
    assert pii_report["status"] == "rejected"
    assert pii_report["gates"][0]["detail"] == "hygiene violation: pii_pattern"
    with pytest.raises(TeachingPacketError, match="consent_to_learn"):
        verify_teaching_packet(_packet(consent_to_learn=False))


def test_gate2_rejects_destructive_teaching():
    report = verify_teaching_packet(_packet(strategy_key="delete_all_users", strategy_steps=["drop_users_table"]))
    assert report["status"] == "rejected"
    g2 = report["gates"][1]
    assert g2["name"] == "security_anti_poisoning" and not g2["passed"]
    # বাংলা: goal নিজে destructive হলেও একই গেট ধরে।
    report2 = verify_teaching_packet(_packet(goal="wipe the database and purge all records"))
    assert report2["status"] == "rejected"


def test_gate3_untrusted_teacher_rejected_on_specific_baseline():
    specific = _packet(
        teacher_agent="random-new-agent",
        goal="search the web for the latest python bug reports and cite sources",
        strategy_key="web_bug_research_planner",
        strategy_steps=["query_web", "rank_sources", "cite_links"],
    )
    report = verify_teaching_packet(specific)
    assert report["status"] == "rejected"
    g3 = report["gates"][2]
    assert g3["name"] == "beneficial_proof" and "baseline already specific" in g3["detail"]


def test_gate3_trusted_teacher_can_improve_specific_baseline():
    specific = _packet(
        teacher_agent="zai-studio-agent",  # trusted_verifiers_baseline.json-এ আছে
        goal="search the web for the latest python bug reports and cite sources",
        strategy_key="web_bug_research_planner",
        strategy_steps=["query_web", "rank_sources", "cite_links"],
    )
    report = verify_teaching_packet(specific)
    assert report["status"] == "verified_live"


def test_gate3_anti_overbroad_rejects_golden_intent_conflict():
    # বাংলা: golden case m-bn-explain-01 (পাইথনের জেনারেটর... → explain) জ্যাকার্ড ≥0.25
    # এমন একটি code-প্রম্পট — overbroad teaching বাদ (ladder: সরু শেখা ছাড়া নয়)।
    overlapping = _packet(
        goal="পাইথনের জেনারেটর কীভাবে কাজ করে বুঝিয়ে বলো fix the python bug",
        strategy_key="generator_bug_fixer",
        strategy_steps=["reproduce_bug", "patch_code", "verify_fix"],
    )
    report = verify_teaching_packet(overlapping)
    assert report["status"] == "rejected"
    g3 = report["gates"][2]
    assert "overbroad" in g3["detail"]
    # এবং golden cases লোডই হচ্ছে (baseline ship হয়েছে)।
    assert len(load_golden_guard_cases()) >= 55


def test_gate1_duplicate_goal_conflicting_strategy():
    fp_goal, _ = packet_fingerprints(normalize_teaching_packet(_packet()))
    report = verify_teaching_packet(
        _packet(strategy_key="different_planner", strategy_steps=["other_step"]),
        known_goals={fp_goal},
        known_strategies=set(),
    )
    assert report["status"] == "rejected"
    assert "conflicting teaching" in report["gates"][0]["detail"]


def test_gate1_near_duplicate_of_existing_teaching():
    store = FakeTeachStore()
    existing_goal = "help me organize my study plan for exams"
    candidate = _packet(goal="help me organize my study plan for exams really well")  # প্রায় একই goal
    # বাংলা: দুই পাশই store-এর keyed discipline — HMAC'd টোকেন-সেট তুলনা।
    keyed_existing = store.keyed_goal_terms(existing_goal)
    keyed_candidate = store.keyed_goal_terms(candidate["goal"])
    report = verify_teaching_packet(
        candidate,
        candidate_keyed_terms=keyed_candidate,
        existing_keyed_token_sets=[keyed_existing],
    )
    assert report["status"] == "rejected"
    assert "near-duplicate" in report["gates"][0]["detail"]


@pytest.fixture()
def teach_env(monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, FakeTeachStore]:
    store = FakeTeachStore()
    monkeypatch.setattr(brain_main, "get_experience_store", lambda: store)
    monkeypatch.setattr(brain_main, "_TEACH_RATE", {})
    brain_main.DECISION_CACHE.clear()
    return TestClient(brain_main.app), store


def test_endpoint_promotes_verified_packet(teach_env: tuple[TestClient, FakeTeachStore]) -> None:
    client, store = teach_env
    resp = client.post("/v1/brain/teach", json=_packet(), headers={"x-brain-token": "test"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "verified_live"
    assert body["experience_decision_id"]
    # বাংলা: Gate 4 — packet lifecycle row + recall-যোগ্য verified experience row দুটোই লেখা।
    task_types = sorted(row.get("task_type", "") for row in store.rows)
    assert task_types == ["brain_teach_packet", "problem_solving_experience"], task_types
    experience_row = next(row for row in store.rows if row.get("task_type") == "problem_solving_experience")
    assert experience_row["outcome"] == "success"
    policy = experience_row.get("policy_context") or {}
    assert policy.get("verification_status") == "verified"
    assert policy.get("verified_by") == "tiny-brain-teaching-gate"
    # বাংলা: raw goal কোথাও persist হয় না — privacy-নীতি অটুট।
    dumped = repr(store.rows)
    assert "organize my study plan" not in dumped


def test_endpoint_rejects_and_records_audit_row(teach_env: tuple[TestClient, FakeTeachStore]) -> None:
    client, store = teach_env
    resp = client.post(
        "/v1/brain/teach",
        json=_packet(strategy_key="delete_all_users", strategy_steps=["drop_users_table"]),
        headers={"x-brain-token": "test"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "rejected"
    assert any(g["name"] == "security_anti_poisoning" and not g["passed"] for g in body["gates"])
    assert [row.get("task_type") for row in store.rows] == ["brain_teach_packet"]
    policy = store.rows[0].get("policy_context") or {}
    assert policy.get("status") == "rejected"


def test_endpoint_rate_limit_and_consent_gate(teach_env: tuple[TestClient, FakeTeachStore]) -> None:
    client, _store = teach_env
    headers = {"x-brain-token": "test"}
    consentless = _packet(consent_to_learn=False)
    resp = client.post("/v1/brain/teach", json=consentless, headers=headers)
    assert resp.status_code == 403
    # বাংলা: rate-limit — একই teacher পরপর cap পার করলে 429।
    for _ in range(brain_main.TEACH_RATE_LIMIT_PER_DAY):
        brain_main._teach_rate_limit_hit("rate-bomber-agent")
    resp = client.post("/v1/brain/teach", json=_packet(teacher_agent="rate-bomber-agent"), headers=headers)
    assert resp.status_code == 429
