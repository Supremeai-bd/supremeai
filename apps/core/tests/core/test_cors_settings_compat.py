"""বাংলা মন্তব্য (#1656): legacy CORS getter + বাস্তব middleware wiring, no live I/O।"""
from __future__ import annotations

import json

import pytest

from core.config import Settings


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    # বাংলা: শুধু getter-এর চুক্তি; production secret boot-validation bypass দাবি নয়।
    instance = Settings.model_construct(env="local")
    instance._cached_secrets.clear()
    return instance


@pytest.mark.parametrize("raw", ["", " ", "[]", ", ,"])
def test_missing_or_empty_legacy_config_invents_no_origin(configured, monkeypatch, raw):
    monkeypatch.setenv("CORS_ORIGINS", raw)
    assert configured.cors_origins == []
    assert "cors_origins" not in Settings.model_fields


@pytest.mark.parametrize(
    "raw",
    [
        ' [" https://a.example ", "https://b.example", "https://a.example", ""] ',
        " https://a.example,https://b.example, https://a.example, ",
    ],
)
def test_canonical_parser_order_and_dedupe(configured, monkeypatch, raw):
    monkeypatch.setenv("CORS_ORIGINS", raw)
    assert configured.cors_origins == ["https://a.example", "https://b.example"]


def test_env_overrides_cache_and_remains_dynamic(configured, monkeypatch):
    configured._cached_secrets["CORS_ORIGINS"] = "https://cache.example"
    assert configured.cors_origins == ["https://cache.example"]
    monkeypatch.setenv("CORS_ORIGINS", "https://first.example")
    assert configured.cors_origins == ["https://first.example"]
    monkeypatch.setenv("CORS_ORIGINS", "https://second.example")
    assert configured.cors_origins == ["https://second.example"]
    monkeypatch.delenv("CORS_ORIGINS")
    assert configured.cors_origins == ["https://cache.example"]


@pytest.mark.parametrize("env", ["production", "prod", "staging", "PRODUCTION"])
def test_strict_environments_reject_external_http_even_under_ci(configured, monkeypatch, env):
    configured.env = env
    monkeypatch.delenv("STRICT_CORS_TEST", raising=False)
    monkeypatch.setenv("CI", "true")
    monkeypatch.setenv("CORS_ORIGINS", "http://insecure.example")
    with pytest.raises(RuntimeError, match="CORS_ORIGINS"):
        _ = configured.cors_origins


@pytest.mark.parametrize("origin", ["http://localhost:3000", "http://127.0.0.1:5173", "http://[::1]:3000"])
def test_only_explicit_loopback_is_kept_by_legacy_contract(configured, monkeypatch, origin):
    configured.env = "production"
    monkeypatch.setenv("CORS_ORIGINS", origin)
    assert configured.cors_origins == [origin]
    monkeypatch.setenv("CORS_ORIGINS", "https://portal.example")
    assert configured.cors_origins == ["https://portal.example"]


@pytest.mark.parametrize(
    "origin",
    [
        "*", "null", "https://*.example", "http://localhost.evil.example",
        "http://127.0.0.1.evil.example", "http://contains-local.example",
        "https://user:credential@portal.example", "https://portal.example/path",
        "https://portal.example?query=credential", "https://portal.example#fragment",
        "https://portal.example:99999", "https://portal.example:invalid",
        "https://[broken", "//portal.example", "ftp://portal.example",
        "https://portal.\nexample", "https://portal.example/anything/..",
    ],
)
def test_invalid_origins_never_become_trusted_or_echoed(configured, monkeypatch, origin):
    configured.env = "production"
    monkeypatch.setenv("CORS_ORIGINS", origin)
    with pytest.raises(RuntimeError) as error:
        _ = configured.cors_origins
    assert str(error.value) == "CORS_ORIGINS contains no valid origins"


def test_mixed_production_config_filters_invalid_entries(configured, monkeypatch):
    configured.env = "production"
    monkeypatch.setenv("CORS_ORIGINS", json.dumps([
        "https://portal.example", "http://insecure.example", "*", "https://user:credential@portal.example",
    ]))
    assert configured.cors_origins == ["https://portal.example"]


def test_development_explicit_http_is_preserved(configured, monkeypatch):
    monkeypatch.setenv("CORS_ORIGINS", "http://dev.example:8080")
    assert configured.cors_origins == ["http://dev.example:8080"]


def test_app_builder_and_trusted_origin_use_cached_legacy_origin(configured, monkeypatch):
    from fastapi.middleware.cors import CORSMiddleware
    from starlette.testclient import TestClient

    from core import app_builder
    from core.security import origin_validator

    # বাংলা: import-time policy snapshots ইচ্ছাকৃতভাবে cache-origin জানে না।
    configured._cached_secrets["CORS_ORIGINS"] = "https://instance-cache.example"
    monkeypatch.setattr(app_builder, "settings", configured)
    monkeypatch.setattr(origin_validator, "settings", configured)
    app = app_builder.create_app()
    assert "https://instance-cache.example" in origin_validator.TrustedOriginMiddleware(app).allowed_origins
    cors = next(m for m in app.user_middleware if m.cls is CORSMiddleware)
    assert "https://instance-cache.example" in cors.kwargs["allow_origins"]
    assert cors.kwargs["allow_credentials"] is True
    # বাংলা: TestClient context নয়—lifespan/DB/provider/background tasks শুরু হবে না।
    client = TestClient(app)
    try:
        allowed = client.options("/fixture", headers={
            "Origin": "https://instance-cache.example", "Access-Control-Request-Method": "GET",
        })
        assert allowed.status_code == 200
        assert allowed.headers["access-control-allow-origin"] == "https://instance-cache.example"
        assert allowed.headers["access-control-allow-credentials"] == "true"
        denied = client.options("/fixture", headers={
            "Origin": "https://unknown.invalid", "Access-Control-Request-Method": "GET",
        })
        assert denied.status_code == 400
        assert "access-control-allow-origin" not in denied.headers
    finally:
        client.close()


def test_cached_legacy_origin_passes_real_production_origin_guard(configured, monkeypatch):
    from fastapi import FastAPI
    from starlette.testclient import TestClient

    from core.security import origin_validator

    configured.env = "production"
    configured._cached_secrets["CORS_ORIGINS"] = "https://instance-cache.example"
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setattr(origin_validator, "settings", configured)
    app = FastAPI()
    app.add_middleware(origin_validator.TrustedOriginMiddleware)

    @app.get("/private-cors-fixture")
    def private_fixture():
        return {"ok": True}

    client = TestClient(app)
    try:
        accepted = client.get("/private-cors-fixture", headers={"Origin": "https://instance-cache.example"})
        assert accepted.status_code == 200
        assert accepted.json() == {"ok": True}
        rejected = client.get("/private-cors-fixture", headers={"Origin": "https://unknown.invalid"})
        assert rejected.status_code == 403
    finally:
        client.close()
