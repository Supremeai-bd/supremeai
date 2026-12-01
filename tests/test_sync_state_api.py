"""Gateway sync-hub parity tests (`/api/v1/sync/state`, `/api/v1/sync/stream`).

বাংলা মন্তব্য: root-fix যাচাই — gateway-তে রিয়েল-টাইম সিঙ্ক হাব এখন Express
সার্ভারের (supremeai-public src/server/routes/sync.ts) চুক্তি হুবহু মানে।
গেস্ট = লোকাল-অনলি, রেজিস্টার্ড = LWW আপসার্ট + SSE ফ্যানআউট + platform_settings স্থায়িত্ব।
"""

import asyncio
import json
from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from gateway.service import sync_hub
from gateway.service.sync_hub import router

USER = "usr-usr-0123456789ab"


@pytest.fixture
def app():
    api = FastAPI()
    api.include_router(router)
    return api


@pytest.fixture
def client(app):
    return TestClient(app)


@pytest.fixture(autouse=True)
def clean_state():
    sync_hub._state_lock = asyncio.Lock()
    sync_hub._state_by_user.clear()
    sync_hub._subscribers_by_user.clear()
    yield
    sync_hub._state_by_user.clear()
    sync_hub._subscribers_by_user.clear()


@pytest.fixture
def registered_user(monkeypatch):
    async def fake_identity(request: Request):
        return USER

    monkeypatch.setattr(sync_hub, "_identity_or_none", fake_identity)
    return USER


def test_guest_get_is_local_only_contract(client):
    res = client.get("/api/v1/sync/state")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "guest"
    assert body["envelopes"] == []
    assert "serverTimestamp" in body


def test_guest_post_never_persists(client):
    res = client.post("/api/v1/sync/state", json={"domain": "theme", "payload": {"a": 1}})
    assert res.status_code == 200
    assert res.json() == {"status": "guest-local-only", "synced": False}
    assert sync_hub._state_by_user == {}


def test_registered_get_snapshot_shape(registered_user, client):
    res = client.get("/api/v1/sync/state")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["userId"] == USER
    assert body["envelopes"] == []
    assert "serverTimestamp" in body


def test_upsert_accepts_newest_envelope(registered_user, client):
    res = client.post(
        "/api/v1/sync/state",
        json={"domain": "chats", "deviceId": "dev-web-1", "platform": "web", "updatedAt": 1000, "payload": [1, 2]},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok" and body["synced"] is True and body["accepted"] is True
    assert body["envelope"]["updatedAt"] == 1000

    stale = client.post(
        "/api/v1/sync/state",
        json={"domain": "chats", "deviceId": "dev-web-2", "updatedAt": 500, "payload": ["old"]},
    )
    assert stale.json()["accepted"] is False
    assert stale.json()["envelope"]["payload"] == [1, 2]

    equal = client.post(
        "/api/v1/sync/state",
        json={"domain": "chats", "deviceId": "dev-web-2", "updatedAt": 1000, "payload": ["tie-wins"]},
    )
    assert equal.json()["accepted"] is True


def test_preferences_domain_merges_into_record(registered_user, client):
    client.post("/api/v1/sync/state", json={"domain": "preferences", "updatedAt": 10, "payload": {"themeMode": "dark"}})
    client.post("/api/v1/sync/state", json={"domain": "preferences", "updatedAt": 20, "payload": {"language": "bn"}})
    snap = client.get("/api/v1/sync/state").json()
    assert snap["preferences"]["themeMode"] == "dark"
    assert snap["preferences"]["language"] == "bn"
    theme_field = snap["preferences"]
    assert snap["envelopes"][0]["domain"] == "preferences"


def test_legacy_workspace_domain_still_accepted(registered_user, client):
    res = client.post("/api/v1/sync/state", json={"domain": "workspace", "payload": {"id": "w1"}})
    assert res.json()["accepted"] is True


def test_unknown_domain_rejected(registered_user, client):
    res = client.post("/api/v1/sync/state", json={"domain": "not-a-domain", "payload": {}})
    assert res.status_code == 400
    assert "Unsupported sync domain" in res.json()["detail"]


def test_put_alias_works(registered_user, client):
    res = client.put("/api/sync/state", json={"domain": "models", "payload": {"id": "supreme-core"}})
    assert res.json()["accepted"] is True


def test_supabase_persistence_upsert_called(registered_user, monkeypatch):
    sent: list[tuple[str, str, Any]] = []

    def fake_sb(path_and_query, method, body=None, prefer=None):
        sent.append((path_and_query, method, prefer))
        return None

    monkeypatch.setattr(sync_hub, "_supabase_env", lambda: ("https://example.supabase.co", "service-key"))
    monkeypatch.setattr(sync_hub, "_sb_request", fake_sb)

    client = TestClient(FastAPI())
    client.app.include_router(router)
    res = client.post("/api/v1/sync/state", json={"domain": "theme", "updatedAt": 5, "payload": {"m": "alpine"}})
    assert res.json()["synced"] is True
    assert len(sent) == 2  # GET(load) → POST(save) — Express হাবের মতোই ক্রম
    path, method, prefer = sent[1]
    assert path == "platform_settings" and method == "POST"
    assert prefer == "resolution=merge-duplicates,return=minimal"


def test_remote_newer_record_wins_over_memory(registered_user, monkeypatch):
    remote_record = {
        "userId": USER,
        "domains": {"theme": {"v": 1, "protocolVersion": "1.0.0", "domain": "theme", "deviceId": "d", "platform": "web", "updatedAt": 9000, "revision": 1, "payload": {"live": "remote"}}},
        "preferences": {},
        "updatedAt": 9000,
    }

    def fake_sb(path_and_query, method, body=None, prefer=None):
        assert path_and_query.startswith("platform_settings?id=eq.") and method == "GET"
        return [{"value": remote_record}]

    monkeypatch.setattr(sync_hub, "_supabase_env", lambda: ("https://example.supabase.co", "service-key"))
    monkeypatch.setattr(sync_hub, "_sb_request", fake_sb)

    sync_hub._state_by_user[USER] = {"userId": USER, "domains": {}, "preferences": {}, "updatedAt": 1.0}
    api = FastAPI()
    api.include_router(router)
    body = TestClient(api).get("/api/v1/sync/state").json()
    assert body["theme"]["data"] == {"live": "remote"}


def test_sse_guest_stream_terminates_with_connected_event(client):
    with client.stream("GET", "/api/v1/sync/stream") as res:
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("text/event-stream")
        body = b"".join(res.iter_bytes()).decode()
    assert "event: connected" in body
    assert '"status": "guest"' in body or '"status":"guest"' in body


def test_sse_registered_stream_connected_then_snapshot(registered_user, monkeypatch):
    sync_hub._state_by_user[USER] = {
        "userId": USER,
        "domains": {
            "models": {
                "v": 1,
                "protocolVersion": "1.0.0",
                "domain": "models",
                "deviceId": "dev-x",
                "platform": "desktop",
                "updatedAt": 42,
                "revision": 1,
                "payload": {"id": "supreme-core"},
            }
        },
        "preferences": {},
        "updatedAt": 42.0,
    }
    monkeypatch.setattr(sync_hub, "HEARTBEAT_SECONDS", 0.05)
    sub = sync_hub._Subscriber("dev-test", "web")
    record = sync_hub._state_by_user[USER]
    gen = sync_hub._stream_events(USER, sub, record, max_idle_cycles=1)
    chunks = asyncio.run(_collect(gen))
    joined = "".join(chunks)
    assert "event: connected" in joined
    assert '"activeDevices":1' in joined or '"activeDevices": 1' in joined
    assert "event: sync" in joined
    assert '"domain":"models"' in joined or '"domain": "models"' in joined
    assert any(c.startswith(": heartbeat") for c in chunks)


async def _collect(gen, limit=64):
    out = []
    async for chunk in gen:
        out.append(chunk)
        if len(out) >= limit:
            break
    return out


def test_broadcast_fans_out_to_other_devices_only(registered_user):
    sub_a = sync_hub._Subscriber("dev-a", "web")
    sub_b = sync_hub._Subscriber("dev-b", "android")
    sync_hub._subscribers_by_user[USER] = {sub_a, sub_b}
    envelope = {"v": 1, "domain": "chats", "updatedAt": 7}
    asyncio.run(sync_hub._broadcast(USER, envelope, exclude_device_id="dev-a"))
    assert sub_a.queue.empty()
    assert not sub_b.queue.empty()
    assert json.loads(sub_b.queue.get_nowait().split("data: ", 1)[1].strip())["domain"] == "chats"


def test_identity_helper_ignores_guest_and_bad_tokens():
    from gateway.service.auth_identity import resolve_user_id_from_token
    from fastapi import HTTPException

    with pytest.raises(HTTPException):
        resolve_user_id_from_token("garbage-token", require_registered=True)
