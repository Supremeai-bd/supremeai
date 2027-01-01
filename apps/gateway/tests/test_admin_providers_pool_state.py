"""Plan step 4 (read-only slice): admin provider list/probe serve REAL pool
state from the gateway squad pools — no fabricated latency/health, and no
key material ever leaves in the response.

বাংলা: GET /api/admin/providers, POST .../probe, .../probe-all আগে honest-501
ছিল; এখন pool-এর বাস্তব slot অবস্থা (healthy/recovering/cooling/quota + শেষ
ইনজুরি) পড়ে দেয়। create/priority write ops এখনো 501 (test_frontend_compat_
no_fake_success.py পিন করে)।
"""

from __future__ import annotations

import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from gateway.service import frontend_compat as fc
from gateway.service import pool as pool_module


class _FakeSlot:
    def __init__(self, name, provider, *, key="sk-secret-DO-NOT-LEAK", healthy=True,
                 recovering=False, cooldown_s=0.0, calls=3, errors=1, injury=None):
        self.name = name
        self.provider = provider
        self.key = key
        self.cooldown_until = time.time() + cooldown_s
        self.remaining_free = None
        self.total_calls = calls
        self.total_errors = errors
        self.consecutive_failures = 0
        self.ewma_latency_ms = 12.5
        self.ewma_first_token_ms = 0.0
        self.injury_level = 1 if recovering else 0
        self.last_injury_reason = injury
        self.last_injury_status = 429 if injury else None
        self.preferred_model = "fixture-model"
        self.discovered_models = ["fixture-model", "fixture-alt"]
        self._healthy = healthy

    @property
    def is_healthy(self):
        return self._healthy and time.time() >= self.cooldown_until

    @property
    def recovering(self):
        return self.injury_level > 0


class _FakePool:
    def __init__(self, provider, slots):
        self.provider = provider
        self.slots = slots


class _FakeSquad:
    def __init__(self, pools):
        self.pools = pools

    def stats(self):  # pragma: no cover — snapshot reads pools directly
        return {"providers": {}, "total_providers": 0, "total_keys": 0, "total_healthy_keys": 0}


@pytest.fixture
def client(monkeypatch):
    groq_slots = [
        _FakeSlot("groq-ok", "groq"),
        _FakeSlot("groq-benched", "groq", healthy=False, cooldown_s=600, injury="rate_limit"),
        _FakeSlot("groq-recovering", "groq", recovering=True),
    ]
    gemini_slots = [_FakeSlot("gemini-ok", "gemini", calls=9, errors=0)]
    fake = _FakeSquad({
        "groq": _FakePool("groq", groq_slots),
        "gemini": _FakePool("gemini", gemini_slots),
    })
    monkeypatch.setattr(pool_module, "squad", fake)

    app = FastAPI()
    app.include_router(fc.router)
    app.dependency_overrides[fc.require_github_admin] = lambda: {"login": "admin"}
    return TestClient(app)


def test_provider_list_serves_real_pool_state_without_secrets(client):
    res = client.get("/api/admin/providers")
    assert res.status_code == 200, res.text
    assert "sk-secret-DO-NOT-LEAK" not in res.text

    body = res.json()
    assert body["source"] == "pool-state"
    assert body["total_keys"] == 4
    assert body["total_healthy_keys"] == 3
    assert body["chat_ready"] is True

    groq = body["providers"]["groq"]
    assert groq["total"] == 3
    assert groq["healthy"] == 2
    assert groq["cooling_down"] == 1
    assert groq["recovering"] == 1

    by_name = {s["name"]: s for s in groq["slots"]}
    assert by_name["groq-ok"]["state"] == "healthy"
    assert by_name["groq-benched"]["state"] == "cooling_down"
    assert by_name["groq-benched"]["last_injury_reason"] == "rate_limit"
    assert by_name["groq-benched"]["cooldown_remaining_s"] > 0
    assert by_name["groq-recovering"]["state"] == "recovering"
    assert by_name["groq-ok"]["models"] == ["fixture-model", "fixture-alt"]


def test_probe_single_provider_and_slot(client):
    res = client.post("/api/admin/providers/probe", json={"provider": "groq", "slot": "groq-benched"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["mode"] == "pool-state"
    assert isinstance(body["probed_at"], int)
    assert list(body["providers"]) == ["groq"]
    slots = body["providers"]["groq"]["slots"]
    assert [s["name"] for s in slots] == ["groq-benched"]
    assert slots[0]["last_injury_status"] == 429


def test_probe_unknown_provider_or_slot_is_honest_404(client):
    res = client.post("/api/admin/providers/probe", json={"provider": "nope"})
    assert res.status_code == 404
    res = client.post("/api/admin/providers/probe", json={"provider": "groq", "slot": "nope"})
    assert res.status_code == 404


def test_probe_all_covers_every_pool(client):
    res = client.post("/api/admin/providers/probe-all")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["mode"] == "pool-state"
    assert set(body["providers"]) == {"groq", "gemini"}
    assert "sk-secret-DO-NOT-LEAK" not in res.text


def test_overview_serves_pool_aggregates(client):
    res = client.get("/api/admin/overview")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["source"] == "pool-state"
    assert body["total_keys"] == 4
    assert body["total_healthy_keys"] == 3
    assert body["chat_ready"] is True
    assert body["providers"]["groq"]["cooling_down"] == 1
    assert "slots" not in body["providers"]["groq"]  # overview = aggregates only
    assert "sk-secret-DO-NOT-LEAK" not in res.text


def test_config_shows_presence_never_secret_values(client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "sk-gemini-SHOULD-NOT-LEAK")
    monkeypatch.setenv("SUPREMEAI_EMBEDDINGS_PROVIDER", "brain")
    res = client.get("/api/admin/config")
    assert res.status_code == 200, res.text
    assert "sk-gemini-SHOULD-NOT-LEAK" not in res.text
    body = res.json()
    assert body["configured"]["gemini_api_key"] is True
    assert body["embeddings_provider"] == "brain"
    assert body["router_mode"] in ("soft", "hard")


def test_create_and_priority_stay_honest_501(client):
    # Write ops are out of the read-only slice — pinned by the no-fake-success
    # suite too; asserted here so the boundary is explicit in one place.
    assert client.post("/api/admin/providers", json={}).status_code == 501
    assert client.post("/api/admin/providers/priority", json={}).status_code == 501
