"""#1086 CONFIG MERGE contract tests — one engine, one verdict.

core/configuration/config_validation.py এখন re-export shim; প্রতিটি legacy নাম
core/configuration/config_validator.py-র সাথে object-identical, এবং Pydantic রিপোর্ট
schema-driven ইঞ্জিনের রায়ও বহন করে (negative-env parity প্রমাণ)।
"""
from __future__ import annotations

import core.configuration.config_validation as shim
import core.configuration.config_validator as engine
from core.configuration.config_validator import validate_config

from core.secret_policy import JWT_SECRET_ENV

_LEGACY_NAMES = (
    "PLATFORM_APEX_HOSTS",
    "SettingsValidationMixin",
    "ConfigCheck",
    "ConfigValidationReport",
    "build_config_validation_report",
    "_REQUIRED_VARS",
    "_FORMAT_CHECKS",
)


def test_shim_reexports_full_legacy_surface_object_identical():
    for name in _LEGACY_NAMES:
        assert hasattr(shim, name), f"shim lost legacy name: {name}"
        assert getattr(shim, name) is getattr(engine, name), f"shim {name} is not the engine object"


def _clean_schema_env(monkeypatch):
    """বাংলা: schema-ভার নির্ধারণযোগ্য করতে পরিচিত বিভ্রান্তিকর env সরান।"""
    for var in (
        "ENV", "PORT", "HOST", "BACKEND_URL", "USER_CORS_ORIGINS",
        "ADMIN_CORS_ORIGINS", JWT_SECRET_ENV, "JWT_SECRET",
        "DATABASE_URL", "GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY",
        "GEMINI_RPM_LIMIT", "GROQ_RPM_LIMIT", "OPENROUTER_RPM_LIMIT",
        "SCRAPER_MAX_CONCURRENCY", "SCRAPER_TIMEOUT_SECONDS",
        "SELF_HEALING_ENABLED", "COST_GUARD_ENABLED", "ENFORCE_ANTI_HACKING",
    ):
        monkeypatch.delenv(var, raising=False)


def test_negative_env_parity_both_paths_reject(monkeypatch):
    _clean_schema_env(monkeypatch)
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("BACKEND_URL", "https://api.example.com")
    # বাংলা: অবৈধ env ইনজেকশন — JWT সিক্রেট মিনিমাম-লেন্থের নিচে; দুই পাথের রায় এক হতে হবে
    monkeypatch.setenv(JWT_SECRET_ENV, "too-short")

    result = validate_config()
    report = shim.build_config_validation_report(env="test")

    assert result.is_valid is False, "schema engine must reject short JWT secret"
    assert report.ok is False, "Pydantic report must reject the same env"
    jwt_rows = [c for c in report.checks if c.name == JWT_SECRET_ENV]
    assert jwt_rows, "report must carry a JWT check row"
    assert any(c.status == "error" for c in jwt_rows)


def test_valid_env_parity_both_paths_accept(monkeypatch):
    _clean_schema_env(monkeypatch)
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("BACKEND_URL", "https://api.example.com")
    monkeypatch.setenv(JWT_SECRET_ENV, "a" * 64)

    result = validate_config()
    assert result.is_valid is True, f"unexpected schema errors: {result.format_errors()}"
    report = shim.build_config_validation_report(env="test")
    schema_errors = [c for c in report.errors if c.name in {"ENV", "PORT", JWT_SECRET_ENV, "BACKEND_URL"}]
    assert schema_errors == [], f"schema rows must be clean: {schema_errors}"
