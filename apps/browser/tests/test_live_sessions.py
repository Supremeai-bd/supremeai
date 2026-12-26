"""Owner isolation and real page registration for the live browser REST surface."""
from __future__ import annotations

import hashlib
import hmac
import time

import pytest
from fastapi.testclient import TestClient

import live_cast
import live_sessions
import main

SECRET = "browser-test-service-secret"


def proof(owner: str, *, now: int | None = None, secret: str = SECRET) -> dict[str, str]:
    timestamp = str(int(time.time()) if now is None else now)
    signature = hmac.new(secret.encode(), f"browser-owner-v1.{owner}.{timestamp}".encode(), hashlib.sha256).hexdigest()
    return {live_sessions.OWNER_HEADER: owner, live_sessions.PROOF_HEADER: f"{timestamp}.{signature}"}


class FakePage:
    def __init__(self):
        self.url = "about:blank"
        self.navigations = []

    async def goto(self, url, **kwargs):
        self.url = url
        self.navigations.append((url, kwargs))


class FakeContext:
    def __init__(self):
        self.page = FakePage()
        self.closed = False
        self.routes = []

    async def route(self, pattern, handler):
        self.routes.append((pattern, handler))

    async def new_page(self):
        return self.page

    async def close(self):
        self.closed = True


class FakeBrowser:
    def __init__(self):
        self.contexts = []
        self.closed = False

    def is_connected(self):
        return not self.closed

    async def new_context(self, **kwargs):
        context = FakeContext()
        self.contexts.append(context)
        return context

    async def close(self):
        self.closed = True


class FakeDriver:
    def __init__(self):
        self.stopped = False

    async def stop(self):
        self.stopped = True


@pytest.fixture
def store(monkeypatch):
    browser = FakeBrowser()
    driver = FakeDriver()

    async def launch():
        return driver, browser

    monkeypatch.setenv("STEALTH_WEBHOOK_SECRET", SECRET)
    monkeypatch.delenv("BROWSER_SERVICE_TOKEN", raising=False)
    monkeypatch.setattr(live_sessions, "_safe_url", lambda url: _safe(url))
    live_cast._live_sessions.clear()
    instance = live_sessions.LiveSessionStore(launch=launch)
    yield instance, browser, driver
    live_cast._live_sessions.clear()


async def _safe(url):
    if not url.startswith("https://example.test"):
        raise ValueError("unsafe")
    return url


def test_owner_proof_fails_closed_and_is_bound_to_owner(monkeypatch):
    monkeypatch.setenv("STEALTH_WEBHOOK_SECRET", SECRET)
    monkeypatch.delenv("BROWSER_SERVICE_TOKEN", raising=False)
    now = int(time.time())
    assert live_sessions.owner_from_headers(proof("usr-owner", now=now), now=now) == "usr-owner"
    assert live_sessions.owner_from_headers(proof("usr-owner", now=now - 61), now=now) is None
    assert live_sessions.owner_from_headers(proof("usr-owner", now=now, secret="wrong"), now=now) is None
    forged = proof("usr-owner", now=now)
    forged[live_sessions.OWNER_HEADER] = "usr-other"
    assert live_sessions.owner_from_headers(forged, now=now) is None
    assert live_sessions.owner_from_headers({}, now=now) is None


async def test_session_is_owner_scoped_and_registers_a_real_page(store):
    instance, browser, driver = store
    created = await instance.create("usr-owner", "Work", "https://example.test/docs")
    sid = created["session_id"]
    assert created["url"] == "https://example.test/docs"
    assert browser.contexts[0].page.navigations[0][0] == "https://example.test/docs"
    assert live_cast._live_sessions[sid] is browser.contexts[0].page
    assert await instance.list("usr-other") == []
    assert (await instance.list("usr-owner"))[0]["session_id"] == sid
    assert await instance.close("usr-other", sid) is False
    assert await instance.close("usr-owner", sid) is True
    assert sid not in live_cast._live_sessions
    assert browser.contexts[0].closed and browser.closed and driver.stopped


async def test_pause_is_owner_wide_and_blocks_ai_actions(store):
    instance, _, _ = store
    created = await instance.create("usr-owner", "Work")
    sid = created["session_id"]
    assert (await instance.control("usr-owner", True))["status"] == "paused"
    assert (await instance.list("usr-owner"))[0]["paused"] is True
    with pytest.raises(PermissionError):
        await instance.action("usr-owner", sid, "navigate", {"url": "https://example.test"})
    assert (await instance.control("usr-owner", False))["status"] == "active"
    assert (await instance.action("usr-owner", sid, "navigate", {"url": "https://example.test"}))["success"] is True


def test_rest_rejects_missing_or_forged_owner_and_exposes_only_owned_sessions(store, monkeypatch):
    instance, _, _ = store
    monkeypatch.setattr(main, "live_sessions", instance)
    client = TestClient(main.app)
    assert client.get("/api/browser/automation/sessions").status_code == 401
    assert client.get("/api/browser/automation/sessions", headers={live_sessions.OWNER_HEADER: "usr-owner"}).status_code == 401
    created = client.post("/api/browser/automation/sessions", json={"label": "Work", "saved_url": "https://example.test"}, headers=proof("usr-owner"))
    assert created.status_code == 201
    sid = created.json()["session_id"]
    assert client.get("/api/browser/automation/sessions", headers=proof("usr-other")).json() == {"sessions": []}
    assert client.delete(f"/api/browser/automation/sessions/{sid}", headers=proof("usr-other")).status_code == 404
    assert client.delete(f"/api/browser/automation/sessions/{sid}", headers=proof("usr-owner")).status_code == 200
