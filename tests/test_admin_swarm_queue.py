"""Tests for Admin Swarm Workers and Task Queue endpoints.

২০২৬-১২-২৯ audit P0 ফিক্সের পর থেকে এই router admin-gated
(``Depends(get_current_admin)``) এবং সব response-এ ``simulated: true``
সৎ লেবেল থাকে — hardcoded demo ডেটা আসল worker/queue state নয়।
"""

import pytest
from core.api.dependencies import get_current_admin
from core.api.routes.admin_swarm_queue import router as admin_swarm_queue_router
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.fixture
def client():
    """Admin-authenticated client (dependency override দিয়ে)।"""
    app = FastAPI()
    app.include_router(admin_swarm_queue_router)
    app.dependency_overrides[get_current_admin] = lambda: {
        "role": "admin",
        "sub": "test-admin",
        "tenant_id": "test-tenant",
    }
    return TestClient(app)


@pytest.fixture
def anon_client():
    """Auth ছাড়া client — admin gate যাচাইয়ের জন্য।"""
    app = FastAPI()
    app.include_router(admin_swarm_queue_router)
    return TestClient(app)


def test_swarm_endpoints_require_admin(anon_client, monkeypatch):
    """২০২৬-১২-২৯ audit P0: আগে কোনো auth ছাড়াই সব endpoint খোলা ছিল।

    apps/core/conftest import-time-এ ALLOW_TEST_AUTH_BYPASS=true বসায় —
    combined run-এ সেটা এখানে লিক হয়ে anon-কেও admin বানিয়ে দিত; তাই
    এই টেস্টে bypass স্পষ্টভাবে বন্ধ করা হয়। (delenv যথেষ্ট নয় —
    settings field import-time-এ capture হয়, তাই settings-ও patch করা।)
    """
    from core.config import settings

    monkeypatch.delenv("ALLOW_TEST_AUTH_BYPASS", raising=False)
    monkeypatch.setattr(settings, "allow_test_auth_bypass", False)
    assert anon_client.get("/api/admin/swarm").status_code in (401, 403)
    assert anon_client.get("/api/admin/queue").status_code in (401, 403)
    assert anon_client.get("/api/swarm/workers").status_code in (401, 403)
    assert anon_client.post("/api/admin/queue/flush-dlq").status_code in (401, 403)
    assert anon_client.post("/api/admin/swarm/worker-solver-01/toggle").status_code in (401, 403)
    assert anon_client.delete("/api/admin/queue/completed").status_code in (401, 403)


def test_get_swarm_workers(client):
    """Test retrieving swarm workers list."""
    res = client.get("/api/admin/swarm")
    assert res.status_code == 200
    data = res.json()
    assert "workers" in data
    assert len(data["workers"]) >= 4
    # সৎ লেবেল: ডেটা hardcoded simulated demo
    assert data["simulated"] is True
    assert data["data_source"] == "hardcoded_demo"

    worker = data["workers"][0]
    assert "id" in worker
    assert "name" in worker
    assert "type" in worker
    assert "status" in worker


def test_toggle_and_scale_swarm_worker(client):
    """Test toggling worker status and scaling compute."""
    # Toggle worker
    toggle_res = client.post("/api/admin/swarm/worker-solver-01/toggle")
    assert toggle_res.status_code == 200
    worker = toggle_res.json()["worker"]
    assert worker["status"] in ("active", "paused")
    assert toggle_res.json()["simulated"] is True

    # Scale worker
    scale_res = client.post("/api/admin/swarm/worker-solver-01/scale", json={"delta": 1})
    assert scale_res.status_code == 200
    scaled = scale_res.json()["worker"]
    assert "cpuPercent" in scaled


def test_get_and_manage_queue_jobs(client):
    """Test retrieving, retrying, and clearing queue jobs."""
    # Get jobs
    get_res = client.get("/api/admin/queue")
    assert get_res.status_code == 200
    data = get_res.json()
    assert "jobs" in data
    assert len(data["jobs"]) >= 6
    assert data["simulated"] is True

    # Retry job
    retry_res = client.post("/api/admin/queue/retry/job_q_105")
    assert retry_res.status_code == 200
    assert retry_res.json()["job"]["status"] == "active"

    # Flush DLQ
    flush_res = client.post("/api/admin/queue/flush-dlq")
    assert flush_res.status_code == 200
    assert flush_res.json()["success"] is True

    # Clear completed
    clear_res = client.delete("/api/admin/queue/completed")
    assert clear_res.status_code == 200
    assert clear_res.json()["success"] is True
