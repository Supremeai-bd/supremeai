"""Phase P1 (cracks 1a/1b/1c): admin config writes survive restart —
policy store, gateway L3, operational configs persistence. Offline."""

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



# ── crack 1c: ConfigurablePolicyStore persistence ───────────────────────────



def test_policy_store_persists_and_reloads(tmp_path, monkeypatch):
    from core.policy.effective_policy import ConfigurablePolicyStore

    target = tmp_path / "effective_policy.json"
    monkeypatch.setenv("POLICY_STORE_PATH", str(target))
    store = ConfigurablePolicyStore()
    store.update_admin(
        rules={"task_mode": "manual_only"},
        features={"browser_tasks": False},
        limits={"max_sessions": 5},
    )
    assert target.is_file()

    reloaded = ConfigurablePolicyStore()
    snap = reloaded.snapshot()
    assert snap.rules["task_mode"] == "manual_only"
    assert snap.features["browser_tasks"] is False
    assert snap.limits["max_sessions"] == 5


def test_policy_store_corrupt_file_falls_back_to_defaults(tmp_path, monkeypatch):
    from core.policy.effective_policy import ConfigurablePolicyStore

    target = tmp_path / "effective_policy.json"
    target.write_text("{not json", encoding="utf-8")
    monkeypatch.setenv("POLICY_STORE_PATH", str(target))
    snap = ConfigurablePolicyStore().snapshot()
    assert snap.rules["task_mode"] == "approval_first"  # safe default, no crash


# ── crack 1b: operational-config override persistence ───────────────────────



def test_operational_override_persists_to_json(tmp_path, monkeypatch):
    from core.configuration import operational_configs as ops

    target = tmp_path / "operational_configs.json"
    target.write_text(json.dumps({"timeouts": {"http_request_s": 30}}), encoding="utf-8")
    monkeypatch.setattr(ops, "_JSON_PATH", target)
    monkeypatch.delenv("OPS_HTTP_REQUEST_S", raising=False)
    ops.invalidate_cache()

    value = ops.set_config_override("timeouts", "http_request_s", 45)
    assert value == 45
    on_disk = json.loads(target.read_text(encoding="utf-8"))
    assert on_disk["timeouts"]["http_request_s"] == 45
    assert ops.get_config("timeouts", "http_request_s") == 45

    with pytest.raises(ValueError):
        ops.set_config_override("timeouts", "no_such_key", 1)


# ── crack 1a: gateway L3 overrides persistence ──────────────────────────────



def test_gateway_l3_overrides_persist_and_load(tmp_path, monkeypatch):
    target = tmp_path / "l3.json"
    target.write_text(json.dumps({"default_model": "persisted-model", "evil_key": "x"}), encoding="utf-8")
    monkeypatch.setenv("GATEWAY_L3_OVERRIDES_PATH", str(target))
    if "service.config_layer_routes" in sys.modules:
        del sys.modules["service.config_layer_routes"]
    mod = importlib.import_module("service.config_layer_routes")
    # allowlist enforced on load; unknown key dropped
    assert mod._L3_DYNAMIC_OVERRIDES == {"default_model": "persisted-model"}

    mod._L3_DYNAMIC_OVERRIDES["rate_limit_per_minute"] = 99
    mod._persist_l3_overrides()
    on_disk = json.loads(target.read_text(encoding="utf-8"))
    assert on_disk["rate_limit_per_minute"] == 99
    assert [p for p in tmp_path.iterdir() if p.suffix == ".tmp"] == []


