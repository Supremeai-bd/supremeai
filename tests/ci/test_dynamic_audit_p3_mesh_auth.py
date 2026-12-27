"""Phase P3 (crack 5/A4/E27): mesh-plane auth — token-gated auto-dispatch,
mailbox gate, auto-dispatch toggle. Offline."""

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



# ── crack 5/A4/E27: mesh auth + toggle + mailbox gate ───────────────────────



def test_mesh_token_helpers(monkeypatch):
    from core.api.routes.mesh_tasks import mesh_auth_configured, valid_mesh_token

    monkeypatch.delenv("WORKER_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("INTERNAL_API_KEY", raising=False)
    monkeypatch.delenv("SUPREMEAI_API_KEY", raising=False)
    monkeypatch.delenv("ALLOW_TEST_AUTH_BYPASS", raising=False)
    assert mesh_auth_configured() is False
    assert valid_mesh_token(_fake_request({"Authorization": "Bearer x"})) is False

    monkeypatch.setenv("WORKER_AUTH_TOKEN", "s3cret-token")
    assert mesh_auth_configured() is True
    assert valid_mesh_token(_fake_request({"Authorization": "Bearer s3cret-token"})) is True
    assert valid_mesh_token(_fake_request({"X-Worker-Token": "s3cret-token"})) is True
    assert valid_mesh_token(_fake_request({"Authorization": "Bearer wrong"})) is False
    assert valid_mesh_token(_fake_request()) is False


def test_mesh_auto_dispatch_toggle(monkeypatch):
    from core.api.routes.mesh import _mesh_auto_dispatch_enabled

    monkeypatch.delenv("MESH_AUTO_DISPATCH", raising=False)
    assert _mesh_auto_dispatch_enabled() is True
    for off in ("false", "0", "no", "off", "FALSE"):
        monkeypatch.setenv("MESH_AUTO_DISPATCH", off)
        assert _mesh_auto_dispatch_enabled() is False
    monkeypatch.setenv("MESH_AUTO_DISPATCH", "true")
    assert _mesh_auto_dispatch_enabled() is True


def test_mailbox_gate_enforces_when_configured(monkeypatch):
    from core.api.routes.mesh_mailbox import _verify_mesh_mailbox_auth

    for var in ("WORKER_AUTH_TOKEN", "INTERNAL_API_KEY", "SUPREMEAI_API_KEY", "ALLOW_TEST_AUTH_BYPASS"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.delenv("MESH_SHARED_SECRET", raising=False)
    _verify_mesh_mailbox_auth(_fake_request())  # unconfigured compat: passes

    monkeypatch.setenv("MESH_SHARED_SECRET", "mesh-secret")
    with pytest.raises(HTTPException) as denied:
        _verify_mesh_mailbox_auth(_fake_request())
    assert denied.value.status_code == 401
    _verify_mesh_mailbox_auth(_fake_request({"X-Mesh-Secret": "mesh-secret"}))


