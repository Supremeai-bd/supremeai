#!/usr/bin/env python3
"""#2386 — probe_render(): ব্যর্থ deploy-এর শ্রেণিবিভাগ টেস্ট।

বাংলা: ব্যর্থ deploy মানেই আউটেজ নয় — Render আগের ভার্সনে রোলব্যাক রাখে।
চুক্তি (platform_agent_check.py → probe_render):
  ১. suspended সার্ভিস → ok=None + alert=True (WARN ব্যান্ড; owner-action নির্দেশ)
  ২. health 2xx → ok=None + alert=True ("re-deploy needed, no outage")
  ৩. /health অনুপস্থিত হলে রুট fallback — 2xx পেলে একই WARN ব্যান্ড
  ৪. health fail → ok=False FAIL (আসল আউটেজ)
  ৫. live / in-progress পথ অপরিবর্তিত
importlib-লোড + monkeypatch — কোনো নেটওয়ার্ক কল হয় না।
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / ".github" / "scripts" / "platform_agent_check.py"


def _load():
    if str(SCRIPT.parent) not in sys.path:
        sys.path.insert(0, str(SCRIPT.parent))
    spec = importlib.util.spec_from_file_location("platform_agent_check_render_deploy", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def pac(monkeypatch):
    mod = _load()
    mod.results.clear()
    monkeypatch.setenv("RENDER_PRIMARY_SVC_ID", "srv-primary")
    monkeypatch.setenv("RENDER_API_KEY_1", "k1")
    for other in ("RENDER_WORKER_SVC_ID", "RENDER_SCRAPER_SVC_ID", "RENDER_MCP_SERVICE_ID",
                  "RENDER_API_KEY_2", "RENDER_API_KEY_3", "RENDER_API_PAYKARI"):
        monkeypatch.delenv(other, raising=False)
    yield mod
    mod.results.clear()


def _fake_http_factory(responses: dict):
    """url → (status, body); অজানা url → (0, 'network', {})"""

    def fake(method, url, *, headers=None, body=None, timeout=12):
        return responses.get(url, (0, "network-unreachable", {}))

    return fake


def _responses(state: str, suspended: str | None, health: int, root: int = 0) -> dict:
    return {
        "https://api.render.com/v1/services?limit=1": (200, "[]", {}),
        "https://api.render.com/v1/services/srv-primary/deploys?limit=1": (
            200, json.dumps([{"deploy": {"status": state}}]), {}),
        "https://api.render.com/v1/services/srv-primary": (
            200, json.dumps({"service": {"serviceDetails": {
                "url": "https://primary.onrender.com",
                **({"suspended": suspended} if suspended else {}),
            }}}), {}),
        "https://primary.onrender.com/health": (health, "{}", {}),
        "https://primary.onrender.com/": (root, "{}", {}),
    }


def _deploy_records(pac) -> list[dict]:
    return [r for r in pac.results if r["check"] == "deploy[primary]"]


def test_failed_deploy_with_suspended_service_is_owner_action_warn(pac, monkeypatch):
    monkeypatch.setattr(pac, "http", _fake_http_factory(_responses("update_failed", "suspended", 0)))
    pac.probe_render()
    (rec,) = _deploy_records(pac)
    assert rec["ok"] is None and rec["alert"] is True
    assert "suspended" in rec["detail"] and "resume" in rec["detail"]


def test_failed_deploy_with_previous_version_serving_is_redeploy_warn(pac, monkeypatch):
    monkeypatch.setattr(pac, "http", _fake_http_factory(_responses("update_failed", None, 200)))
    pac.probe_render()
    (rec,) = _deploy_records(pac)
    assert rec["ok"] is None and rec["alert"] is True
    assert "re-deploy needed, no outage" in rec["detail"]
    assert "update_failed" in rec["detail"]


def test_health_endpoint_missing_root_2xx_still_warns(pac, monkeypatch):
    monkeypatch.setattr(pac, "http", _fake_http_factory(_responses("update_failed", None, 404, root=200)))
    pac.probe_render()
    (rec,) = _deploy_records(pac)
    assert rec["ok"] is None and rec["alert"] is True
    assert "re-deploy needed" in rec["detail"]


def test_failed_deploy_with_unreachable_service_is_real_outage_fail(pac, monkeypatch):
    monkeypatch.setattr(pac, "http", _fake_http_factory(_responses("build_failed", None, 0, root=503)))
    pac.probe_render()
    (rec,) = _deploy_records(pac)
    assert rec["ok"] is False and rec["alert"] is False
    assert "service health HTTP" in rec["detail"]


def test_service_api_failure_degrades_to_fail_without_crash(pac, monkeypatch):
    responses = _responses("update_failed", None, 200)
    responses["https://api.render.com/v1/services/srv-primary"] = (500, "boom", {})
    monkeypatch.setattr(pac, "http", _fake_http_factory(responses))
    pac.probe_render()
    (rec,) = _deploy_records(pac)
    assert rec["ok"] is False
    assert "update_failed" in rec["detail"]


def test_live_and_in_progress_paths_are_unchanged(pac, monkeypatch):
    monkeypatch.setattr(pac, "http", _fake_http_factory(_responses("live", None, 0)))
    pac.probe_render()
    (rec,) = _deploy_records(pac)
    assert rec["ok"] is True and rec["alert"] is False

    pac.results.clear()
    monkeypatch.setattr(
        pac, "http",
        _fake_http_factory(_responses("update_in_progress", None, 0)),
    )
    pac.probe_render()
    (rec,) = _deploy_records(pac)
    assert rec["ok"] is None and rec["alert"] is False
    assert "in progress" in rec["detail"]
