"""Readiness truthfulness contract for the deployed gateway (audit 2026-11-19 #2).

/healthz stays a process-liveness probe, but /readyz must not report "ready"
while a configured L2 cache dependency (Upstash REST) is unreachable or out of
quota. The probe result is TTL-cached and never exposes dependency addresses.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from gateway.service import app as edge

_REDIS_URL = "https://example-redis.upstash.io"
_REDIS_TOKEN = "fixture-redis-token"


@pytest.fixture(autouse=True)
def _reset_readiness_state(monkeypatch):
    for prefix in ("", "SECONDARY_", "TERTIARY_", "QUATERNARY_", "QUINARY_"):
        monkeypatch.delenv(f"UPSTASH_REDIS_{prefix}REST_URL", raising=False)
        monkeypatch.delenv(f"UPSTASH_REDIS_{prefix}REST_TOKEN", raising=False)
    edge._upstash_readiness_state.update(ok=None, checked_at=0.0)
    yield
    edge._upstash_readiness_state.update(ok=None, checked_at=0.0)


def _configure_upstash(monkeypatch) -> None:
    monkeypatch.setenv("UPSTASH_REDIS_REST_URL", _REDIS_URL)
    monkeypatch.setenv("UPSTASH_REDIS_REST_TOKEN", _REDIS_TOKEN)


def _make_chat_capable(monkeypatch) -> None:
    monkeypatch.setattr(edge, "squad", None)
    monkeypatch.setattr(edge, "STEALTH_WEBHOOK_URL", "https://stealth.internal/v1/generate")
    monkeypatch.setattr(
        edge,
        "_stealth_dns_snapshot",
        AsyncMock(return_value={"ok": True, "checked_at": 1.0, "detail": "resolved"}),
    )


def _get_readyz() -> tuple[int, dict]:
    with TestClient(edge.app) as client:
        resp = client.get("/readyz")
    return resp.status_code, resp.json()


def test_readyz_ignores_unconfigured_cache(monkeypatch):
    _make_chat_capable(monkeypatch)
    probe = AsyncMock(return_value=False)
    monkeypatch.setattr(edge, "_probe_upstash_redis", probe)

    status, body = _get_readyz()

    assert status == 200
    assert body["status"] == "ready"
    probe.assert_not_awaited()


def test_readyz_degrades_when_configured_cache_is_unreachable(monkeypatch):
    _configure_upstash(monkeypatch)
    _make_chat_capable(monkeypatch)
    probe = AsyncMock(return_value=False)
    monkeypatch.setattr(edge, "_probe_upstash_redis", probe)

    status, body = _get_readyz()

    assert status == 503
    assert body["status"] == "degraded"
    assert body["chat_ready"] is False
    assert body["reason"] == "configured cache dependency unavailable"
    assert "upstash" not in body["reason"].lower()
    assert "http" not in body["reason"].lower()
    probe.assert_awaited_once()


def test_readyz_stays_ready_when_configured_cache_answers(monkeypatch):
    _configure_upstash(monkeypatch)
    _make_chat_capable(monkeypatch)
    probe = AsyncMock(return_value=True)
    monkeypatch.setattr(edge, "_probe_upstash_redis", probe)

    status, body = _get_readyz()

    assert status == 200
    assert body["status"] == "ready"
    assert body["chat_ready"] is True
    probe.assert_awaited_once()


def test_readyz_caches_the_dependency_verdict(monkeypatch):
    _configure_upstash(monkeypatch)
    _make_chat_capable(monkeypatch)
    probe = AsyncMock(return_value=True)
    monkeypatch.setattr(edge, "_probe_upstash_redis", probe)

    assert _get_readyz()[0] == 200
    assert _get_readyz()[0] == 200

    probe.assert_awaited_once()


def test_readyz_succeeds_when_primary_exhausted_but_secondary_answers(monkeypatch):
    # বাংলা মন্তব্য: প্রাইমারি Redis ক্লাস্টারের কোটা শেষ হলেও সেকেন্ডারি ক্লাস্টার সচল থাকলে /readyz 200 দেবে
    _configure_upstash(monkeypatch)
    monkeypatch.setenv("UPSTASH_REDIS_SECONDARY_REST_URL", "https://secondary-redis.upstash.io")
    monkeypatch.setenv("UPSTASH_REDIS_SECONDARY_REST_TOKEN", "secondary-redis-token")
    _make_chat_capable(monkeypatch)
    probe = AsyncMock(side_effect=[False, True])
    monkeypatch.setattr(edge, "_probe_upstash_redis", probe)

    status, body = _get_readyz()

    assert status == 200
    assert body["status"] == "ready"
    assert body["chat_ready"] is True
    assert probe.await_count == 2


class _FakeSquad:
    """#3246 fixture: squad stats/candidates-এর ন্যূনতম twin।"""

    def __init__(self, *, total_keys: int, total_healthy_keys: int, candidates: list) -> None:
        self._stats = {
            "total_keys": total_keys,
            "total_healthy_keys": total_healthy_keys,
            "providers": {},
        }
        self._candidates = candidates
        # Lifespan-এর discovery loop squad.pools পড়ে (None squad-এর বিকল্প)।
        self.pools: dict = {}

    def stats(self) -> dict:
        return dict(self._stats)

    def get_candidate_slots(self, *args, **kwargs) -> list:
        return list(self._candidates)


def _make_squad(monkeypatch, *, total_keys: int, total_healthy_keys: int, candidates: list) -> None:
    # Stealth DNS ভালো থাকলেও configured-provider পথের সত্যিই প্রাধান্য পেতে হবে।
    _make_chat_capable(monkeypatch)
    monkeypatch.setattr(
        edge,
        "squad",
        _FakeSquad(
            total_keys=total_keys,
            total_healthy_keys=total_healthy_keys,
            candidates=candidates,
        ),
    )


def test_readyz_degrades_when_all_configured_keys_benched(monkeypatch):
    # বাংলা (#3246): key configure আছে, সব benched → stealth DNS ok হলেও 503।
    # আগের আচরণে এখানে ready পাওয়া যেত (লাইভ chat 502 + সবুজ readyz = false-healthy)।
    _make_squad(monkeypatch, total_keys=4, total_healthy_keys=0, candidates=[])

    status, body = _get_readyz()

    assert status == 503
    assert body["status"] == "degraded"
    assert body["chat_ready"] is False
    assert body["reason"] == "no eligible healthy provider key available"


def test_readyz_ready_when_configured_squad_has_candidate(monkeypatch):
    _make_squad(
        monkeypatch,
        total_keys=4,
        total_healthy_keys=2,
        candidates=[("groq", object())],
    )

    status, body = _get_readyz()

    assert status == 200
    assert body["status"] == "ready"
    assert body["chat_ready"] is True


def test_health_chat_ready_reflects_squad_health(monkeypatch):
    # বাংলা (#3246): /health HTTP 200 (liveness contract অক্ষত) কিন্তু chat_ready
    # env-উপস্থিতি নয় — প্রকৃত provider ক্ষমতা দেখায়।
    _make_squad(monkeypatch, total_keys=3, total_healthy_keys=0, candidates=[])

    with TestClient(edge.app) as client:
        resp = client.get("/health")

    assert resp.status_code == 200
    assert resp.json()["chat_ready"] is False


def test_health_chat_ready_true_when_healthy_key_exists(monkeypatch):
    _make_squad(
        monkeypatch,
        total_keys=3,
        total_healthy_keys=1,
        candidates=[("groq", object())],
    )

    with TestClient(edge.app) as client:
        resp = client.get("/health")

    assert resp.status_code == 200
    assert resp.json()["chat_ready"] is True

