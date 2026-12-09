from fastapi.testclient import TestClient

from core.services.brain.main import DECISION_CACHE, app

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
    assert "google/gemma" in data1["recommended_model"]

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
        assert small.json()["tier"] == "zero-cost-micro"
        assert large.json()["tier"] == "flagship"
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
    assert res.json()["tier"] == "zero-cost-micro"
    # কিন্তু জটিলতা high হলে capability আগে — পছন্দ সত্ত্বেও flagship।
    DECISION_CACHE.clear()
    payload.update(task="architect the whole migration", complexity="high")
    res = client.post("/v1/brain/route", json=payload)
    assert res.status_code == 200
    assert res.json()["tier"] == "flagship"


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

