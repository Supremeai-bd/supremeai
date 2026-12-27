"""Phase P4 (A1 + Phase-2 WARM knobs): AgentSupervisor HTTP control,
tier-quota env overrides, pricing thresholds, embedding limits."""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request

ROOT = Path(__file__).resolve().parents[2]
GATEWAY_DIR = ROOT / "apps" / "gateway"
if str(GATEWAY_DIR) not in sys.path:
    sys.path.insert(0, str(GATEWAY_DIR))


def _fake_request(headers: dict[str, str] | None = None) -> Request:
    raw = [[k.lower().encode(), v.encode()] for k, v in (headers or {}).items()]
    return Request({"type": "http", "headers": raw})



# ── A1: supervisor control API ──────────────────────────────────────────────



def test_supervisor_control_routes(monkeypatch):
    from core.api.dependencies import get_current_admin
    from core.api.routes.admin_routes import router
    from core.agents.runtime import agent_supervisor as sup_mod

    stopped = {}

    async def fake_stop(name, timeout=10.0):
        stopped["name"] = name

    monkeypatch.setattr(sup_mod.agent_supervisor, "is_agent_running", lambda name: name == "sentinel")
    monkeypatch.setattr(sup_mod.agent_supervisor, "stop_agent", fake_stop)
    monkeypatch.setattr(sup_mod.agent_supervisor, "get_health", lambda name=None: {"sentinel": {"status": "running"}})

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_current_admin] = lambda: {"sub": "test-admin"}
    client = TestClient(app, raise_server_exceptions=False)

    health = client.get("/admin/agents/supervisor/health")
    assert health.status_code == 200, health.text
    assert health.json()["agents"]["sentinel"]["status"] == "running"

    resp = client.post("/admin/agents/supervisor/stop", json={"name": "sentinel"})
    assert resp.status_code == 200, resp.text
    assert stopped["name"] == "sentinel"
    assert resp.json()["was_running"] is True

    resp = client.post("/admin/agents/supervisor/stop", json={"name": "ghost"})
    assert resp.status_code == 200
    assert resp.json()["was_running"] is False  # idempotent, honest


# ── Phase-2 WARM steps: #8 tier quotas, #11 thresholds, #15 embedding limits ──



def test_tier_daily_limits_env_override_bounded(monkeypatch):
    from core.limits.rate_limit_quota import _daily_limits_from_env

    for tier in ("ANONYMOUS", "AUTHENTICATED", "PREMIUM", "ADMIN"):
        monkeypatch.delenv(f"SUPREMEAI_TIER_DAILY_LIMIT_{tier}", raising=False)
    assert _daily_limits_from_env() == {
        "anonymous": 50, "authenticated": 500, "premium": 5000, "admin": 999999
    }
    monkeypatch.setenv("SUPREMEAI_TIER_DAILY_LIMIT_PREMIUM", "9000")
    monkeypatch.setenv("SUPREMEAI_TIER_DAILY_LIMIT_ANONYMOUS", "-5")  # out of bounds → default
    monkeypatch.setenv("SUPREMEAI_TIER_DAILY_LIMIT_AUTHENTICATED", "junk")  # invalid → default
    limits = _daily_limits_from_env()
    assert limits["premium"] == 9000
    assert limits["anonymous"] == 50
    assert limits["authenticated"] == 500


def test_quota_thresholds_from_pricing_tiers():
    sys.path.insert(0, str(ROOT / "ops" / "billing"))
    from quota_enforcer import quota_thresholds

    assert quota_thresholds({}) == (80.0, 100.0)
    assert quota_thresholds({"thresholds": {"warn_pct": 70, "suspend_pct": 95}}) == (70.0, 95.0)
    # inverted / out-of-range / junk → safe defaults (never bulk-suspend on typo)
    assert quota_thresholds({"thresholds": {"warn_pct": 100, "suspend_pct": 80}}) == (80.0, 100.0)
    assert quota_thresholds({"thresholds": {"warn_pct": "x"}}) == (80.0, 100.0)
    assert quota_thresholds({"thresholds": {"warn_pct": 0, "suspend_pct": 50}}) == (80.0, 100.0)


def test_embedding_limits_env_override(monkeypatch):
    import subprocess

    code = (
        "import os, sys; sys.path.insert(0, 'apps'); sys.path.insert(0, 'apps/gateway');"
        "os.environ['EMBED_MAX_INPUTS_PER_REQUEST']='123';"
        "os.environ['EMBED_MAX_CHARS_PER_INPUT']='junk';"
        "from gateway.service.embeddings import MAX_INPUTS_PER_REQUEST, MAX_CHARS_PER_INPUT;"
        "assert MAX_INPUTS_PER_REQUEST == 123, MAX_INPUTS_PER_REQUEST;"
        "assert MAX_CHARS_PER_INPUT == 8192, MAX_CHARS_PER_INPUT;"
        "print('ok')"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=str(ROOT), capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr[-1500:]
