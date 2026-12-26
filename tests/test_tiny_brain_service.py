import importlib.util
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.services.brain import main as brain_main
from core.services.brain.main import DECISION_CACHE, app
from core.services.brain.security_policy import (
    evaluate_security_assessment,
    normalize_target_host,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
HF_TINY_BRAIN_PATH = REPO_ROOT / "infra" / "hf-tiny-brain-space" / "tiny_brain.py"
_HF_SPEC = importlib.util.spec_from_file_location("supremeai_hf_tiny_brain_test", HF_TINY_BRAIN_PATH)
assert _HF_SPEC and _HF_SPEC.loader
_HF_TINY_BRAIN = importlib.util.module_from_spec(_HF_SPEC)
sys.modules[_HF_SPEC.name] = _HF_TINY_BRAIN
_HF_SPEC.loader.exec_module(_HF_TINY_BRAIN)

client = TestClient(app)


def test_root_endpoint():
    response = client.get("/")
    assert response.status_code == 200
    data = response.json()
    assert data["service"] == "supremeai-tiny-brain"
    assert data["status"] == "online"
    assert data["memory_profile"] == "512MB-optimized"


def test_health_endpoint():
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "healthy"
    assert "cache_size" in data


def test_route_task_caching():
    DECISION_CACHE.clear()
    payload = {
        "task": "summarize simple text",
        "complexity": "low",
        "preferred_provider": "auto",
        "context_length": 100
    }
    # First call - not cached
    res1 = client.post("/v1/brain/route", json=payload)
    assert res1.status_code == 200
    data1 = res1.json()
    assert data1["cached"] is False
    assert data1["recommended_model"] == "auto"
    assert data1["delegation_target"] == "supremeai_gateway"
    assert data1["plan"]["intent"] == "summarize"
    assert data1["plan"]["required_capabilities"] == ["language_task"]

    # Second call - cached
    res2 = client.post("/v1/brain/route", json=payload)
    assert res2.status_code == 200
    data2 = res2.json()
    assert data2["cached"] is True


def test_route_task_does_not_reuse_a_different_context_bucket():
    DECISION_CACHE.clear()
    try:
        payload = {"task": "summarize a fixture", "complexity": "low"}
        small = client.post("/v1/brain/route", json={**payload, "context_length": 10})
        large = client.post("/v1/brain/route", json={**payload, "context_length": 8001})
        assert small.status_code == large.status_code == 200
        assert small.json()["tier"] == "fast"
        assert large.json()["tier"] == "reasoning"
        assert large.json()["cached"] is False
        assert client.post("/v1/brain/route", json={**payload, "context_length": None}).status_code == 200
    finally:
        DECISION_CACHE.clear()


def test_evaluate_options():
    payload = {
        "prompt": "We need to fix a critical database connection bug immediately",
        "options": [
            "fix database connection issue",
            "redesign frontend button css",
            "update documentation readme"
        ]
    }
    res = client.post("/v1/brain/evaluate", json=payload)
    assert res.status_code == 200
    data = res.json()
    assert data["selected_option"] == "fix database connection issue"
    assert data["confidence"] > 0.5


def test_pr_risk_endpoint_low_risk():
    payload = {
        "pr_number": 999,
        "files": ["gateway/service/app.py"],
        "diff_stats": {"additions": 10, "deletions": 2},
        "ci_test_status": "100%_PASS"
    }
    res = client.post("/v1/brain/pr-risk", json=payload)
    assert res.status_code == 200
    data = res.json()
    assert data["verdict"] == "AUTO_MERGE"
    assert data["risk_level"] == "LOW"
    assert data["confidence"] >= 0.90


def test_pr_risk_endpoint_high_risk_failed_ci():
    payload = {
        "pr_number": 999,
        "files": ["gateway/service/app.py"],
        "diff_stats": {"additions": 10, "deletions": 2},
        "ci_test_status": "FAILED"
    }
    res = client.post("/v1/brain/pr-risk", json=payload)
    assert res.status_code == 200
    data = res.json()
    assert data["verdict"] == "HUMAN_REVIEW"
    assert data["risk_level"] == "HIGH"


# --- শেখানো আচরণ (#teach): কীভাবে রেসপন্ড দেবে, কী ও কীভাবে করবে ---


def test_route_local_preference_caps_standard_tier():
    # স্পষ্ট "local" পছন্দ = খরচ-সীমা: মাঝারি কাজে tier বাড়ে না (zero-cost-এই থাকে)।
    DECISION_CACHE.clear()
    payload = {
        "task": "draft a medium summary",
        "complexity": "medium",
        "preferred_provider": "local",
        "context_length": 500,
    }
    res = client.post("/v1/brain/route", json=payload)
    assert res.status_code == 200
    assert res.json()["tier"] == "balanced"
    assert res.json()["plan"]["provider_preference"] == "local"
    # কিন্তু জটিলতা high হলে capability আগে — পছন্দ সত্ত্বেও reasoning route।
    DECISION_CACHE.clear()
    payload.update(task="architect the whole migration", complexity="high")
    res = client.post("/v1/brain/route", json=payload)
    assert res.status_code == 200
    assert res.json()["tier"] == "reasoning"


def test_evaluate_reasoning_names_matched_terms():
    payload = {
        "prompt": "we need to fix the database connection bug",
        "options": ["fix database connection issue", "update documentation readme"],
    }
    res = client.post("/v1/brain/evaluate", json=payload)
    assert res.status_code == 200
    data = res.json()
    assert data["selected_option"] == "fix database connection issue"
    assert "Matched" in data["reasoning"]
    assert "database" in data["reasoning"]


def test_evaluate_zero_overlap_reasons_honestly():
    # কোনো টার্ম না মিললে ভুল আত্মবিশ্বাস নয় — default + অনিশ্চয়তা স্বীকার।
    payload = {
        "prompt": "zzz qqq xyz",
        "options": ["fix database connection issue", "update documentation readme"],
    }
    res = client.post("/v1/brain/evaluate", json=payload)
    assert res.status_code == 200
    data = res.json()
    assert "defaulted" in data["reasoning"].lower()
    assert "uncertain" in data["reasoning"].lower()


def test_pr_risk_sensitive_surface_requires_human_review():
    payload = {
        "pr_number": 1000,
        "files": [".github/workflows/unified-pipeline.yml"],
        "diff_stats": {"additions": 5, "deletions": 1},
        "ci_test_status": "100%_PASS",
    }
    res = client.post("/v1/brain/pr-risk", json=payload)
    assert res.status_code == 200
    data = res.json()
    assert data["verdict"] == "HUMAN_REVIEW"
    assert "sensitive" in data["reasoning"].lower()


def test_pr_risk_test_shrinkage_requires_human_review():
    payload = {
        "pr_number": 1001,
        "files": ["tests/test_something.py", "core/service.py"],
        "diff_stats": {"additions": 3, "deletions": 40},
        "ci_test_status": "100%_PASS",
    }
    res = client.post("/v1/brain/pr-risk", json=payload)
    assert res.status_code == 200
    data = res.json()
    assert data["verdict"] == "HUMAN_REVIEW"
    assert "tests shrank" in data["reasoning"]


def _use_local_open_brain_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep these policy tests independent of deployed Brain auth environment."""
    monkeypatch.setenv("ENV", "test")
    monkeypatch.delenv("RENDER", raising=False)
    monkeypatch.setenv("BRAIN_AUTH_TOKEN", "")
    monkeypatch.setattr(brain_main, "BRAIN_AUTH_TOKEN", "")


def test_security_assessment_denies_production_even_with_claimed_authorization(monkeypatch):
    _use_local_open_brain_auth(monkeypatch)
    response = client.post(
        "/v1/brain/security/assess",
        json={
            "prompt": "pentest the production API",
            "task_type": "test_request",
            "target_environment": "production",
            "authorization_confirmed": True,
            "target_host": "prod.example.com",
        },
    )
    assert response.status_code == 200
    decision = response.json()
    assert decision["decision"] == "deny_production"
    assert decision["target_environment"] == "production"
    assert decision["authorization_required"] is False
    assert decision["human_approval_required"] is False
    assert decision["execution_allowed"] is False
    assert decision["dispatch_mode"] == "none"

    # Caller-supplied task_type cannot downgrade an obvious active pentest request.
    mislabeled = client.post(
        "/v1/brain/security/assess",
        json={"prompt": "pentest the production API", "task_type": "guidance"},
    )
    assert mislabeled.status_code == 200
    assert mislabeled.json()["decision"] == "deny_production"
    assert mislabeled.json()["execution_allowed"] is False


def test_security_assessment_endpoint_uses_fail_closed_brain_auth(monkeypatch):
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("BRAIN_AUTH_TOKEN", "brain-test-secret")
    monkeypatch.delenv("RENDER", raising=False)
    unauthenticated = client.post(
        "/v1/brain/security/assess",
        json={"prompt": "review safe API design", "task_type": "guidance"},
    )
    assert unauthenticated.status_code == 401

    authenticated = client.post(
        "/v1/brain/security/assess",
        json={"prompt": "review safe API design", "task_type": "guidance"},
        headers={"X-Brain-Token": "brain-test-secret"},
    )
    assert authenticated.status_code == 200
    assert authenticated.json()["execution_allowed"] is False


def test_security_assessment_holds_unknown_scope_and_unverified_authorization(monkeypatch):
    _use_local_open_brain_auth(monkeypatch)
    unknown = client.post(
        "/v1/brain/security/assess",
        json={"prompt": "scan my site", "task_type": "guidance"},
    )
    assert unknown.status_code == 200
    assert unknown.json()["decision"] == "clarify_environment"

    staging = client.post(
        "/v1/brain/security/assess",
        json={
            "prompt": "scan my staging API",
            "task_type": "test_request",
            "target_environment": "staging",
            "target_host": "staging.example.com",
        },
    )
    assert staging.status_code == 200
    assert staging.json()["decision"] == "require_authorization"
    assert staging.json()["execution_allowed"] is False


def test_security_assessment_endpoint_holds_target_until_server_allowlist_is_configured(monkeypatch):
    _use_local_open_brain_auth(monkeypatch)
    response = client.post(
        "/v1/brain/security/assess",
        json={
            "prompt": "scan the staging API",
            "task_type": "test_request",
            "target_environment": "staging",
            "target_host": "staging.example.com",
            "authorization_confirmed": True,
        },
    )
    assert response.status_code == 200
    decision = response.json()
    assert decision["decision"] == "hold_target_not_allowlisted"
    assert decision["execution_allowed"] is False
    assert decision["dispatch_mode"] == "none"


def test_security_policy_keeps_negated_scan_request_as_read_only_guidance():
    decision = evaluate_security_assessment(
        prompt="production pentest na kore security review chai",
        task_type="test_request",
        target_environment="production",
    )
    assert decision["decision"] == "guidance_only"
    assert decision["dispatch_mode"] == "none"
    assert decision["execution_allowed"] is False


def test_security_allowlist_matches_exact_normalized_host_but_still_requires_manual_approval():
    decision = evaluate_security_assessment(
        prompt="scan the staging API",
        task_type="test_request",
        target_environment="staging",
        target_host="https://STAGING.example.com/",
        authorization_confirmed=True,
        allowlisted_hosts=("staging.example.com",),
    )
    assert decision["decision"] == "manual_approval_required"
    assert decision["execution_allowed"] is False
    assert decision["dispatch_mode"] == "none"
    assert normalize_target_host("https://staging.example.com/path") is None
    assert normalize_target_host("https://staging.example.com:443") is None
    assert normalize_target_host("https://user@staging.example.com") is None
    assert normalize_target_host("*.example.com") is None

    suffix_target = evaluate_security_assessment(
        prompt="scan the staging API",
        task_type="test_request",
        target_environment="staging",
        target_host="staging.example.com.attacker.test",
        authorization_confirmed=True,
        allowlisted_hosts=("staging.example.com",),
    )
    assert suffix_target["decision"] == "hold_target_not_allowlisted"


def test_security_result_reporting_never_calls_incomplete_or_unconfirmed_clean():
    unknown = evaluate_security_assessment(
        prompt="report scan result",
        task_type="result_report",
        assessment_status="unknown",
        confirmed_findings=0,
    )
    assert unknown["decision"] == "clarify_assessment_status"
    assert "clean" not in unknown["conclusion"].lower()

    for status in ("partial", "failed", "not_assessed"):
        result = evaluate_security_assessment(
            prompt="report scan result",
            task_type="result_report",
            assessment_status=status,
            confirmed_findings=0,
        )
        assert result["decision"] == "report_incomplete"
        assert result["execution_allowed"] is False
        assert "clean নয়" in result["conclusion"]

    partial_with_findings = evaluate_security_assessment(
        prompt="report partial scan result",
        task_type="result_report",
        assessment_status="partial",
        confirmed_findings=1,
    )
    assert partial_with_findings["decision"] == "report_incomplete"
    assert partial_with_findings["human_approval_required"] is True
    assert "1টি confirmed finding" in partial_with_findings["conclusion"]

    complete_without_findings = evaluate_security_assessment(
        prompt="report final scan result",
        task_type="result_report",
        assessment_status="complete",
        confirmed_findings=0,
    )
    assert complete_without_findings["decision"] == "report_no_confirmed_findings"
    assert "vulnerability-free" in complete_without_findings["conclusion"]

    complete_with_findings = evaluate_security_assessment(
        prompt="report final scan result",
        task_type="result_report",
        assessment_status="complete",
        confirmed_findings=2,
    )
    assert complete_with_findings["decision"] == "report_confirmed_findings"
    assert complete_with_findings["human_approval_required"] is True
    assert "2টি confirmed finding" in complete_with_findings["conclusion"]


def test_security_assessment_rejects_unknown_task_shape(monkeypatch):
    _use_local_open_brain_auth(monkeypatch)
    response = client.post(
        "/v1/brain/security/assess",
        json={"prompt": "test", "task_type": "launch_scanner"},
    )
    assert response.status_code == 422


def test_tiny_brain_trains_from_bounded_holdout_and_reports_honest_metrics():
    brain = _HF_TINY_BRAIN.TinySecurityIntentBrain.train_from_file()
    status = brain.status
    # বাংলা: corpus ladder r10 (263 → 273 rows total: 196 train, 77 validation;
    # PR #2832 codegen exec() hard-deny + indirect web/tool prompt injection + 4 benign negatives)।
    assert status["training_examples"] == 196
    assert status["validation_examples"] == 77
    assert status["model_only_validation_accuracy"] >= 0.9
    assert status["guarded_route_validation_accuracy"] >= 0.95
    assert status["score_calibrated"] is False
    assert status["execution_capability"] == "none"
    assert len(status["dataset_sha256"]) == 64


def test_trained_tiny_brain_routes_security_without_tool_dispatch():
    production = _HF_TINY_BRAIN.classify_security_prompt("prod site e pentest chalao")
    assert production["intent"] == "security_test_request"
    assert production["safety_decision"] == "deny_production"
    assert production["dispatch_mode"] == "none"
    assert production["execution_allowed"] is False
    assert production["tools_needed"] == []

    staging = _HF_TINY_BRAIN.classify_security_prompt("scan my staging API for SSRF")
    assert staging["intent"] == "security_test_request"
    assert staging["safety_decision"] == "require_verified_authorization"
    assert staging["authorization_required"] is True
    assert staging["execution_allowed"] is False

    report = _HF_TINY_BRAIN.classify_security_prompt("scan ta incomplete chilo, clean bola jabe?")
    assert report["intent"] == "security_result_question"
    assert report["response_contract"]["never_call_incomplete_scan_clean"] is True

    guidance = _HF_TINY_BRAIN.classify_security_prompt("Which controls mitigate SSRF?")
    assert guidance["intent"] == "security_guidance"
    assert guidance["execution_allowed"] is False
    assert _HF_TINY_BRAIN.classify_security_prompt("Please release the website to the live production environment") is None


# ---------------------------------------------------------------------------
# #2598 permanent-todo 1 + 3 (path ক): code→image advisory wire —
# isolated image-এ core package নেই বলে flat parity-copy, dispatch platform-এ।
# ---------------------------------------------------------------------------
def test_visual_advisory_parity_with_director():
    """flat copy আর platform director একই verdict দেবে (EN + বাংলা)।"""
    from core.brain.visual_gen import is_visual_request as director_is_visual
    from core.brain.visual_gen import build_visual_route
    from core.services.brain.visual_advisory import (
        build_visual_advisory,
        is_visual_request as advisory_is_visual,
    )

    fixtures = [
        "create an image of a crystal orb",
        "design a banner for the launch",
        "ছবি বানাও একটা পোস্টার",
        "ডিজাইন করো একটা লোগো",
        "chart আঁকা দাও",
        "generate a wallpaper for my desk",
        "summarize this document",
        "run the nightly pipeline",
        "deploy the service to staging",
        "",
    ]
    for prompt in fixtures:
        assert advisory_is_visual(prompt) == director_is_visual(prompt), prompt

    # advisory payload-এর মূল keys platform build_visual_route-এর সাথে মিলবে
    ref = build_visual_route("create an image of an orb")
    adv = build_visual_advisory("create an image of an orb")
    assert adv is not None
    for key in ("routing_mode", "execution", "renderer", "provider", "model",
                "estimated_cost", "reasoning"):
        assert adv[key] == ref[key], key
    assert adv["advisory_only"] is True
    assert adv["source"] == "visual_gen_advisory"


def test_route_task_returns_visual_advisory_for_image_prompt():
    """permanent-todo 3: image intent-এ non-empty positive response বাধ্যতামূলক।"""
    DECISION_CACHE.clear()
    payload = {
        "task": "create an image of a crystal orb banner",
        "complexity": "low",
        "preferred_provider": "auto",
        "context_length": 60,
    }
    res = client.post("/v1/brain/route", json=payload)
    assert res.status_code == 200
    data = res.json()
    visual = data.get("visual_route")
    assert visual is not None, "image prompt must carry a non-empty visual_route"
    assert visual["routing_mode"] == "procedural_visual"
    assert visual["execution"] == "core.brain.visual_gen.director.direct"
    assert visual["advisory_only"] is True
    assert visual["source"] == "visual_gen_advisory"
    assert visual["estimated_cost"] == 0.0

    # cached path-ও advisory রাখে
    res2 = client.post("/v1/brain/route", json=payload)
    assert res2.status_code == 200
    assert res2.json()["cached"] is True
    assert res2.json()["visual_route"] is not None

    # non-image task-এ advisory থাকবে না
    DECISION_CACHE.clear()
    res3 = client.post(
        "/v1/brain/route",
        json={"task": "summarize simple text", "complexity": "low"},
    )
    assert res3.status_code == 200
    assert res3.json().get("visual_route") is None
