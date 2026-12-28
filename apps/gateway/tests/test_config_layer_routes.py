"""Unit tests for gateway.service.config_layer_routes (L1-L4 dynamic config control plane)."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from gateway.service import config_layer_routes as clr


def _make_client() -> TestClient:
    app = FastAPI()
    app.include_router(clr.router)
    return TestClient(app)


def _mock_seam(mapping: dict):
    return lambda name: mapping[name]


def _operator_seam(token: str = "op-secret", superadmin: str = "super-secret"):
    return _mock_seam(
        {
            "_extract_token": lambda req, hdr: hdr or "",
            "SUPERADMIN_KEY": superadmin,
            "OPERATOR_KEYS": (token,),
            "_require_operator_key": lambda req, hdr: False,
            "_is_admin_principal": lambda req, hdr: False,
        }
    )


def test_load_l3_overrides_filters_invalid_and_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    missing = tmp_path / "missing.json"
    monkeypatch.setattr(clr, "_L3_PATH", missing)
    assert clr._load_l3_overrides() == {}

    valid_file = tmp_path / "overrides.json"
    valid_file.write_text(
        json.dumps(
            {
                "max_context_tokens": 32768,
                "default_model": "gemini-2.5-flash",
                "disallowed_key": "nope",
                "rate_limit_per_minute": ["not", "scalar"],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(clr, "_L3_PATH", valid_file)
    loaded = clr._load_l3_overrides()
    assert loaded == {"max_context_tokens": 32768, "default_model": "gemini-2.5-flash"}

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not-json", encoding="utf-8")
    monkeypatch.setattr(clr, "_L3_PATH", bad_json)
    assert clr._load_l3_overrides() == {}


def test_get_post_delete_config_layers_operator_flow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    l3_file = tmp_path / "l3.json"
    monkeypatch.setattr(clr, "_L3_PATH", l3_file)
    monkeypatch.setattr(clr, "_L3_DYNAMIC_OVERRIDES", {})

    client = _make_client()
    with patch.object(clr, "_seam", side_effect=_operator_seam()):
        # Unauthorized request -> 403
        res_unauth = client.get("/api/v1/config/layers")
        assert res_unauth.status_code == 403

        # Operator GET -> 200 with 4 layers
        headers = {"X-Admin-Key": "op-secret"}
        res_get = client.get("/api/v1/config/layers", headers=headers)
        assert res_get.status_code == 200
        body = res_get.json()
        assert body["status"] == "ok"
        assert "L1_defaults" in body["layers"]
        assert body["layers"]["L4_effective"]["max_context_tokens"] == 16384

        # POST valid override -> persists to disk and updates L4
        res_post = client.post(
            "/api/v1/config/layers",
            headers=headers,
            json={"key": "max_context_tokens", "value": 65536},
        )
        assert res_post.status_code == 200
        assert res_post.json() == {"status": "ok", "key": "max_context_tokens", "value": 65536}
        assert json.loads(l3_file.read_text(encoding="utf-8")) == {"max_context_tokens": 65536}

        res_get2 = client.get("/api/v1/config/layers", headers=headers)
        assert res_get2.json()["layers"]["L4_effective"]["max_context_tokens"] == 65536

        # DELETE rollback -> removes override
        res_del = client.delete("/api/v1/config/layers/max_context_tokens", headers=headers)
        assert res_del.status_code == 200
        assert res_del.json() == {"status": "ok", "key": "max_context_tokens", "rolled_back": True}
        assert json.loads(l3_file.read_text(encoding="utf-8")) == {}


def test_update_config_layer_validation_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clr, "_L3_PATH", tmp_path / "l3.json")
    monkeypatch.setattr(clr, "_L3_DYNAMIC_OVERRIDES", {})

    client = _make_client()
    headers = {"X-Admin-Key": "super-secret"}
    with patch.object(clr, "_seam", side_effect=_operator_seam()):
        # Empty key -> 400
        r_empty = client.post("/api/v1/config/layers", headers=headers, json={"key": "   ", "value": 1})
        assert r_empty.status_code == 400

        # Disallowed key -> 400 without echoing key
        r_bad_key = client.post("/api/v1/config/layers", headers=headers, json={"key": "SECRET_KEY", "value": "x"})
        assert r_bad_key.status_code == 400
        assert "SECRET_KEY" not in r_bad_key.text

        # Non-scalar value -> 400
        r_bad_val = client.post(
            "/api/v1/config/layers",
            headers=headers,
            json={"key": "default_model", "value": {"nested": True}},
        )
        assert r_bad_val.status_code == 400
