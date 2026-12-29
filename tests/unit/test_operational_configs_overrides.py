"""বাংলা মন্তব্য: Ops Config override — অ্যাডমিন সেভের পর তালিকায় নতুন মান দেখা যায় ও ভুল টাইপ ধরা পড়ে।"""
from __future__ import annotations

import os

import pytest

from core.configuration import operational_configs as oc  # #2199: moved


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    monkeypatch.delenv("OPS_HTTP_REQUEST_S", raising=False)
    # বাংলা: set-endpoint টেস্ট সরাসরি set_config_override() ডাকে — যেটা
    # tracked SSOT (apps/core/configuration/operational_configs.json)-এ লেখে।
    # প্যাচ না করলে প্রতি টেস্ট-রানে রিপোর কনফিগ ফাইল নীরবে দূষিত হত
    # (http_request_s 30 → 41 লিক হয়েছিল)। এখন সব লেখা tmp_path-এ যায়।
    monkeypatch.setattr(oc, "_JSON_PATH", tmp_path / "operational_configs.json")
    oc.invalidate_cache()
    yield
    os.environ.pop("OPS_HTTP_REQUEST_S", None)  # set endpoint লেখে সরাসরি os.environ-এ
    oc.invalidate_cache()


def test_all_configs_reflects_env_override(monkeypatch):
    base = oc.all_configs()["timeouts"]["http_request_s"]
    monkeypatch.setenv("OPS_HTTP_REQUEST_S", str(base + 7))
    assert oc.all_configs()["timeouts"]["http_request_s"] == base + 7
    assert oc.get_config("timeouts", "http_request_s") == base + 7


def test_all_configs_without_override_matches_registry():
    assert oc.all_configs()["retry"] == oc.get_config("retry")


def test_coerce_override_keeps_key_type():
    assert oc.coerce_override("timeouts", "http_request_s", 45.0) == 45
    assert isinstance(oc.coerce_override("timeouts", "http_request_s", 45.0), int)


@pytest.mark.parametrize("bad", [2.5, -1, True, "30", None])
def test_coerce_override_rejects_invalid_values(bad):
    with pytest.raises(ValueError):
        oc.coerce_override("timeouts", "http_request_s", bad)


@pytest.mark.parametrize("category,key", [("nope", "http_request_s"), ("timeouts", "nope")])
def test_coerce_override_rejects_unknown_keys(category, key):
    with pytest.raises(ValueError):
        oc.coerce_override(category, key, 5)


def _client():
    fastapi = pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from gateway.service import frontend_compat as fc
    app = fastapi.FastAPI()
    app.include_router(fc.router)
    app.dependency_overrides[fc.require_github_admin] = lambda: None
    return TestClient(app)


def test_set_endpoint_then_list_shows_new_value():
    client = _client()
    res = client.post("/api/admin/operational-configs/set", json={"category": "timeouts", "key": "http_request_s", "value": 41})
    assert res.status_code == 200 and res.json()["value"] == 41
    listed = client.get("/api/admin/operational-configs").json()["configs"]
    assert listed["timeouts"]["http_request_s"] == 41


@pytest.mark.parametrize("value", [2.5, True, -3])
def test_set_endpoint_rejects_invalid_values(value):
    res = _client().post("/api/admin/operational-configs/set", json={"category": "timeouts", "key": "http_request_s", "value": value})
    assert res.status_code == 422
