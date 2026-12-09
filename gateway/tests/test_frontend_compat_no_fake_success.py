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
    ("GET", "/api/admin/config"),
    ("GET", "/api/admin/overview"),
    ("DELETE", "/api/admin/queue/completed"),
    ("POST", "/api/admin/queue/flush-dlq"),
    ("POST", "/api/admin/providers"),
    ("POST", "/api/admin/providers/priority"),
    ("POST", "/api/admin/providers/probe"),
    ("POST", "/api/admin/infisical/sync"),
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
