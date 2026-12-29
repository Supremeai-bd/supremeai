"""Gateway browser catalog/lifecycle routes must be owner-scoped and reach Browser, not Worker B."""
from __future__ import annotations

import hashlib
import hmac

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from gateway.service.compat import workspace


class FakeClient:
    def __init__(self, *, timeout, follow_redirects):
        assert timeout == 25.0
        assert follow_redirects is False
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def request(self, method, url, *, content, headers):
        self.calls.append((method, url, content, headers))
        return httpx.Response(200, json={"sessions": []})


@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    app.include_router(workspace.router)
    monkeypatch.setenv("STEALTH_WEBHOOK_SECRET", "gateway-browser-test-secret")
    monkeypatch.delenv("BROWSER_SERVICE_TOKEN", raising=False)
    # বাংলা (config/service_registry.yaml): browser origin-এর SSOT হলো
    # BROWSER_SERVICE_URL env — hardcoded .onrender.com ডিফল্ট আর নেই
    # (check_hardcoded_deployment_config guard এটি নিষেধ করে), unconfigured হলে
    # fail-closed 503। টেস্ট এখন স্পষ্টভাবে origin কনফিগার করে।
    monkeypatch.setenv("BROWSER_SERVICE_URL", "https://browser.example.test")
    monkeypatch.setattr(workspace, "resolve_user_id", lambda request, require_registered: "usr-owner")
    calls = []

    class RecordingClient(FakeClient):
        async def request(self, method, url, *, content, headers):
            calls.append((method, url, content, headers))
            return httpx.Response(200, json={"sessions": []})

    monkeypatch.setattr(workspace.httpx, "AsyncClient", RecordingClient)
    return TestClient(app), calls


def test_catalog_get_and_delete_are_registered_and_forwarded(client):
    http, calls = client
    assert http.get("/api/browser/automation/sessions").status_code == 200
    assert http.delete("/api/browser/automation/sessions/bs-1").status_code == 200
    assert [(method, url) for method, url, _, _ in calls] == [
        ("GET", "https://browser.example.test/api/browser/automation/sessions"),
        ("DELETE", "https://browser.example.test/api/browser/automation/sessions/bs-1"),
    ]
    headers = calls[0][3]
    assert headers[workspace._BROWSER_OWNER_HEADER] == "usr-owner"
    timestamp, signature = headers[workspace._BROWSER_PROOF_HEADER].split(".")
    expected = hmac.new(b"gateway-browser-test-secret", f"browser-owner-v1.usr-owner.{timestamp}".encode(), hashlib.sha256).hexdigest()
    assert signature == expected


def test_http_browser_origin_is_upgraded_before_forwarding(client, monkeypatch):
    http, calls = client
    monkeypatch.setenv("BROWSER_SERVICE_URL", "http://browser.example.test/")
    assert http.get("/api/browser/automation/sessions").status_code == 200
    assert calls[0][1] == "https://browser.example.test/api/browser/automation/sessions"


def test_unregistered_user_never_reaches_browser(client, monkeypatch):
    http, calls = client
    def reject(request, require_registered):
        assert require_registered is True
        raise HTTPException(status_code=401, detail="registered owner required")
    monkeypatch.setattr(workspace, "resolve_user_id", reject)
    assert http.get("/api/browser/automation/sessions").status_code == 401
    assert calls == []


def test_invalid_session_id_is_rejected(client):
    http, calls = client
    assert http.delete("/api/browser/automation/sessions/bad%20id").status_code == 400
    assert calls == []
