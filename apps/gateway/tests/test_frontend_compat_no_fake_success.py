"""Former fake-success stubs in frontend_compat now answer an honest 501.

বাংলা মন্তব্য: এই রুটগুলো আগে কোনো কাজ না করেই `{"status":"ok"}` / খালি ডেটা দিত।
edge-gateway-র generic proxy এগুলো সরাসরি এই সার্ভিসে পাঠায় (প্রোব করে যাচাই করা),
তাই ব্যবহারকারী "সফল" দেখত অথচ কিছুই হয়নি। এখন সব এক শেয়ার্ড
`_not_on_this_service()` দিয়ে 501 — ফ্রন্টএন্ড কলাররা আগে থেকেই ত্রুটি সামলায়।
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from gateway.service import frontend_compat as fc

FORMER_FAKES = [
    ("POST", "/api/chat"),
    ("POST", "/api/v1/knowledge/ask-scribe"),
    ("GET", "/api/v1/graph/skills"),
    ("GET", "/api/agent-swarm/stream"),
    ("POST", "/api/avatar/analyze-face"),
    # GET /api/admin/config + /overview: real read-only slice since plan
    # step 4 remainder (env-presence / pool aggregates) — covered by
    # test_admin_providers_pool_state.py.
    ("DELETE", "/api/admin/queue/completed"),
    ("POST", "/api/admin/queue/flush-dlq"),
    ("POST", "/api/admin/providers"),
    ("POST", "/api/admin/providers/priority"),
    # GET /api/admin/providers, POST .../probe, POST .../probe-all: real
    # pool-state read-only slice since plan step 4 (covered by
    # test_admin_providers_pool_state.py) — no longer fake-success stubs.
    ("POST", "/api/admin/infisical/sync"),
    ("GET", "/api/admin/infisical/vault-keys"),
    ("GET", "/api/llm-gateway/latency"),
    ("GET", "/api/admin/audit"),
    ("GET", "/api/admin/security"),
    ("POST", "/api/admin/security/block-ip"),
    ("GET", "/api/admin/swarm"),
    ("GET", "/api/admin/queue"),
]


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(fc.router)
    app.dependency_overrides[fc.require_github_admin] = lambda: {"login": "admin"}
    return TestClient(app)


@pytest.mark.parametrize(("method", "path"), FORMER_FAKES)
def test_former_fake_success_routes_are_honest_501(client, method, path):
    res = client.request(method, path, json={"question": "q", "model": "auto", "imageData": "x"})
    assert res.status_code == 501, res.text
    body = res.json()
    assert "not implemented on this service" in body["detail"]
    assert "status" not in body and "success" not in body


def test_admin_routes_still_require_admin_before_answering():
    app = FastAPI()
    app.include_router(fc.router)
    res = TestClient(app).post("/api/admin/queue/flush-dlq")
    assert res.status_code in (401, 403)


# বাংলা মন্তব্য: edge-shadowed জাল control-plane স্টাব (হার্ডকোড "healthy"/"GO"/"queued"/
# ভুয়া vector-count) gateway থেকে মুছে ফেলা হয়েছে — এগুলো আর কখনো জাল 2xx দিতে পারবে না।
REMOVED_CONTROL_PLANE_FAKES = [
    ("GET", "memory"),
    ("POST", "memory/promote"),
    ("POST", "memory/learn"),
    ("POST", "memory/wipe"),
    ("GET", "mcp-tools"),
    ("POST", "mcp-call"),
    ("GET", "release-gate"),
    ("POST", "release-execute"),
    ("POST", "remediation-plan"),
    ("POST", "deep-diagnose"),
    ("POST", "devtools-audit"),
    ("POST", "kaggle-dispatch"),
    ("POST", "telegram-dispatch"),
    ("GET", "finops-omnichannel"),
    ("GET", "compute-browser"),
    ("GET", "external-agents"),
    ("POST", "graph-query"),
    ("GET", "service-health"),
    ("POST", "service-health/probe"),
    ("POST", "service-health/thresholds"),
    ("GET", "service-health/stream"),
    ("POST", "policies/p1/toggle"),
    ("POST", "takeover/t1"),
    ("POST", "bridge/42/action"),
    ("POST", "cron/c1/trigger"),
]


@pytest.mark.parametrize(("method", "path"), REMOVED_CONTROL_PLANE_FAKES)
def test_removed_control_plane_fakes_never_answer_success(client, method, path):
    res = client.request(method, f"/api/admin/control-plane/{path}", json={})
    assert res.status_code in (404, 405), res.text


def test_control_plane_overview_has_no_fabricated_diagnose(client):
    res = client.get("/api/admin/control-plane/overview")
    assert res.status_code == 200, res.text
    assert res.json()["latestDiagnose"] is None


def test_control_plane_overview_counts_are_real_or_unknown(client, monkeypatch):
    # বাংলা: takeover/bridge-এর উৎস নেই → null (জাল 0 নয়); HITL সংখ্যা আসল কিউ থেকে।
    monkeypatch.setattr(fc, "_pending_hitl", {"a": {"status": "pending"}, "b": {"status": "approved"}})
    body = client.get("/api/admin/control-plane/overview").json()
    assert body["pendingHitlCount"] == 1
    assert body["activeTakeoversCount"] is None
    assert body["unclaimedBridgeCount"] is None


@pytest.mark.parametrize("guess", ["admin", "njel.com.bd", ""])
def test_admin_passkey_verify_has_no_hardcoded_backdoor(client, monkeypatch, guess):
    monkeypatch.setenv("ADMIN_PASSKEY", "configured-secret-passkey")
    for name in ("SUPREMEAI_ADMIN_LOGIN_PASSWORD", "MCP_ADMIN_KEY"):
        monkeypatch.delenv(name, raising=False)
    assert client.post("/api/admin/auth/verify", json={"passkey": guess}).json()["verified"] is False
    assert client.post("/api/admin/auth/verify", json={"passkey": "configured-secret-passkey"}).json()["verified"] is True


def test_admin_passkey_verify_fails_closed_when_unconfigured(client, monkeypatch):
    for name in ("ADMIN_PASSKEY", "SUPREMEAI_ADMIN_LOGIN_PASSWORD", "MCP_ADMIN_KEY"):
        monkeypatch.delenv(name, raising=False)
    res = client.post("/api/admin/auth/verify", json={"passkey": "admin"})
    assert res.status_code == 503
    assert "verified" not in res.json()
