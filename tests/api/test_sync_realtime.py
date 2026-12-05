"""tests/api/test_sync_realtime.py — issue #1194 sync hub contract tests (offline).

বাংলা মন্তব্য:
3-স্তর ভেরিফিকেশনের T3 স্তর — sync hub-এর আচরণ নিশ্চিত করে:
  ১. POST /api/v1/sync/state → এনভেলপ accepted + response এজ-প্রক্সি স্কিমা মিরর
  ২. per-(user, domain) LWW — পুরোনো updatedAt সহ stale এনভেলপ রিজেক্ট (accepted=false)
  ৩. GET /api/v1/sync/state → জমা হওয়া envelope ফেরত (সৎ)
  ৪. GET /api/v1/sync/stream → SSE ফ্রেম `retry:` + `event: connected` সহ শুরু হয়
  ৫. user-isolation — এক ইউজারের envelope অন্য ইউজার দেখে না
  ৬. oversize payload → 413 (নীরব ট্রাংকেশন নয়)

সব টেস্ট অফলাইন: auth dependency override করা হয় (কোনো নেটওয়ার্ক/DB নেই)।
"""
from __future__ import annotations

import asyncio  # বাংলা মন্তব্য: F821 — string annotation "asyncio.Queue" যাচাইয়ের জন্য; __import__ hack আর দরকার নেই

import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.api.routes import sync_realtime
from core.api.routes.sync_realtime import verify_token_dependency


def _make_app(user: dict) -> FastAPI:
    app = FastAPI()
    app.include_router(sync_realtime.router, prefix="/api/v1")
    app.dependency_overrides[verify_token_dependency] = lambda: user
    return app


@pytest.fixture()
def client():
    sync_realtime._envelopes.clear()
    sync_realtime._subscribers.clear()
    return TestClient(_make_app({"sub": "user-a"}))


def _envelope(domain="preferences", updated_at=None, payload=None, device_id="dev-1"):
    return {
        "protocolVersion": "1.0.0",
        "domain": domain,
        "deviceId": device_id,
        "platform": "web",
        "updatedAt": updated_at if updated_at is not None else int(time.time() * 1000),
        "revision": 1,
        "payload": payload if payload is not None else {"theme": "dark"},
    }


def test_post_state_accepts_and_mirrors_edge_schema(client):
    res = client.post("/api/v1/sync/state", json=_envelope())
    assert res.status_code == 200
    body = res.json()
    # বাংলা: response স্কিমা এজ-প্রক্সির সাথে হুবহু মিলবে।
    assert body["status"] == "ok"
    assert body["synced"] is True
    assert body["accepted"] is True
    assert body["envelope"]["domain"] == "preferences"
    assert body["envelope"]["protocolVersion"] == "1.0.0"
    assert "serverTimestamp" in body


def test_stale_envelope_rejected_by_lww(client):
    now = int(time.time() * 1000)
    newer = client.post("/api/v1/sync/state", json=_envelope(updated_at=now + 1000, payload={"v": 2}))
    assert newer.json()["accepted"] is True
    older = client.post("/api/v1/sync/state", json=_envelope(updated_at=now, payload={"v": 1}))
    assert older.json()["accepted"] is False
    # বাংলা: stale হলে আগের envelope-ই থাকে — নীরব overwrite নয়।
    assert older.json()["envelope"]["payload"] == {"v": 2}


def test_get_state_returns_envelopes(client):
    client.post("/api/v1/sync/state", json=_envelope(domain="notes", payload={"x": 1}))
    res = client.get("/api/v1/sync/state")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert any(env["domain"] == "notes" for env in body["envelopes"])
    assert body["source"] == "python-sync-hub"


def test_user_isolation(client):
    other = TestClient(_make_app({"sub": "user-b"}))
    client.post("/api/v1/sync/state", json=_envelope(domain="secret-domain"))
    res = other.get("/api/v1/sync/state")
    # বাংলা: user-b-র তালিকায় user-a-র ডোমেইন আসবে না (টোকেন-স্কোপড হাব)।
    assert all(env["domain"] != "secret-domain" for env in res.json()["envelopes"])


def test_oversize_payload_rejected_413(client):
    big = _envelope(payload={"blob": "x" * (65_536 + 1024)})
    res = client.post("/api/v1/sync/state", json=big)
    assert res.status_code == 413


def test_stream_emits_retry_and_connected():
    sync_realtime._envelopes.clear()
    sync_realtime._subscribers.clear()
    with TestClient(_make_app({"sub": "user-a"})) as client:
        # বাংলা: বাউন্ডেড lifespan (ন্যূনতম ১০ সেকেন্ড) — টেস্ট জমা আটকায় না।
        with client.stream("GET", "/api/v1/sync/stream?lifespan_s=10") as response:
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            first_chunk = next(response.iter_text())
            assert "retry: 15000" in first_chunk
            assert "event: connected" in first_chunk
            assert '"status": "hub"' in first_chunk
    # বাংলা: স্ট্রিম শেষে সাবস্ক্রাইবার পরিষ্কার — জম্বি অবশিষ্ট থাকবে না।
    assert sync_realtime._subscribers.get("user-a", []) == []


def test_post_broadcasts_to_active_subscriber():
    sync_realtime._envelopes.clear()
    sync_realtime._subscribers.clear()
    queue: "asyncio.Queue" = asyncio.Queue(maxsize=32)  # বাংলা মন্তব্য: __import__ hack বাদ — সরাসরি asyncio.Queue (Rule 12 Hard Cut)
    sync_realtime._subscribers["user-a"] = [queue]
    res = TestClient(_make_app({"sub": "user-a"})).post(
        "/api/v1/sync/state", json=_envelope(domain="tabs")
    )
    assert res.json()["accepted"] is True
    delivered = queue.get_nowait()
    assert delivered["domain"] == "tabs"
    # বাংলা: কল-সাইট সাফ — পরের টেস্টে লিক নয়।
    sync_realtime._subscribers.clear()
