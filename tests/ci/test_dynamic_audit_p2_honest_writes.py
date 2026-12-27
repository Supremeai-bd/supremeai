"""Phase P2 (cracks 2+3): honest admin writes — commandcenter wired to
real writers (no fake success), raw-write bounds, atomic JSON saves."""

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



# ── crack 3: atomic save + raw-write bounds ─────────────────────────────────



def test_save_json_data_atomic_roundtrip(tmp_path):
    from api.routes.admin_dashboard.endpoints_crud import _save_json_data

    target = tmp_path / "settings.json"
    _save_json_data(str(target), {"theme": "dark"})
    assert json.loads(target.read_text(encoding="utf-8")) == {"theme": "dark"}
    assert [p for p in tmp_path.iterdir() if p.suffix == ".tmp"] == []


def test_raw_write_validator_bounds():
    from api.routes.admin_dashboard.endpoints_crud import _validate_raw_write_payload
    from fastapi import HTTPException as FE

    assert _validate_raw_write_payload({"theme": "dark"}) == {"theme": "dark"}
    with pytest.raises(FE) as bad_key:
        _validate_raw_write_payload({"bad key!": 1})
    assert bad_key.value.status_code == 422
    with pytest.raises(FE):
        _validate_raw_write_payload({f"k{i}": i for i in range(101)})
    with pytest.raises(FE):
        _validate_raw_write_payload({"blob": "x" * 70_000})
    with pytest.raises(FE):
        _validate_raw_write_payload(["not", "a", "dict"])


# ── crack 2: commandcenter honest wiring ────────────────────────────────────



def _commandcenter_client(monkeypatch):
    from api.dependencies import get_current_admin
    from api.routes.commandcenter.system import router

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_current_admin] = lambda: {"sub": "test-admin"}
    return TestClient(app, raise_server_exceptions=False)


def test_commandcenter_config_post_wires_real_writer(monkeypatch):
    from core.services import config_service as cs

    calls = {}

    async def fake_set(key, value, **kw):
        calls["key"], calls["value"], calls["kw"] = key, value, kw
        return {"key": key, "value": value, "version": 3}

    monkeypatch.setattr(cs.ConfigService, "validate_for_write", classmethod(lambda cls, k, v: v))
    monkeypatch.setattr(cs.ConfigService, "set_config", classmethod(lambda cls, *a, **kw: fake_set(*a, **kw)) if False else staticmethod(fake_set))
    client = _commandcenter_client(monkeypatch)
    resp = client.post("/system/config", json={"key": "system.name", "value": "SupremeAI"})
    assert resp.status_code == 200, resp.text
    assert calls["key"] == "system.name"
    assert resp.json()["status"] == "success"


def test_commandcenter_config_post_honest_errors(monkeypatch):
    from core.services import config_service as cs
    from core.services.config_errors import ConfigBackendUnavailable, UnknownConfigKey

    client = _commandcenter_client(monkeypatch)

    def raise_unknown(cls, k, v):
        raise UnknownConfigKey("nope")

    monkeypatch.setattr(cs.ConfigService, "validate_for_write", classmethod(raise_unknown))
    resp = client.post("/system/config", json={"key": "nope.key", "value": 1})
    assert resp.status_code == 422

    monkeypatch.setattr(cs.ConfigService, "validate_for_write", classmethod(lambda cls, k, v: v))

    async def raise_unavailable(*a, **kw):
        raise ConfigBackendUnavailable("down")

    monkeypatch.setattr(cs.ConfigService, "set_config", staticmethod(raise_unavailable))
    resp = client.post("/system/config", json={"key": "system.name", "value": "x"})
    assert resp.status_code == 503  # honest failure, never fake "updated"


def test_commandcenter_flags_post_wires_upsert(monkeypatch):
    from api.routes.admin_dashboard import endpoints_flags

    seen = {}

    def fake_upsert(payload, *, actor):
        seen["payload"], seen["actor"] = payload, actor
        return {"status": "success", "flag": {"name": payload["name"], "enabled": payload["enabled"]}}

    monkeypatch.setattr(endpoints_flags, "upsert_feature_flag", fake_upsert)
    client = _commandcenter_client(monkeypatch)
    resp = client.post("/system/flags", json={"flag": "new_ui", "enabled": True})
    assert resp.status_code == 200, resp.text
    assert seen["payload"] == {"name": "new_ui", "enabled": True}
    assert seen["actor"] == "commandcenter"


