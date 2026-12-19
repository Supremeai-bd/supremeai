"""Phase 1b — #1741-এর SSOT module-গুলো এখন সত্যিকারের (Refs #1742).

বাংলা: regression pin —
  1. ``get_control_plane_config`` আছে: TTL snapshot, registry validation, unknown key
     বা ভুল মান → fallback, DB down → code default (কখনো raise নয়)।
  2. ``ConfigService.invalidate`` → config_cache_subscriber → snapshot সাথে সাথে বাদ।
  3. ``system_modes``: env kill-switch → ``system_modes.active`` → legacy
     ``system.maintenance_mode`` → preset।
  4. ``plans_ssot``: pricing JSON-এর ``tiers.*`` পড়ে (top-level key নয়), tenant_admin-এর
     limit হুবহু, DB override validated।
  5. ``ai_models_catalog`` default = registry ``provider.default_model_chat``।
  6. public_config / capabilities এখন DB মান দেখায়।
"""

from __future__ import annotations

import asyncio
import os
from unittest import mock
from unittest.mock import MagicMock

import core.database.control_plane_client as cp
import pytest
from core.services import ai_models_catalog, plans_ssot, system_modes
from core.services.config_registry import REGISTRY


def _client_with_rows(rows):
    client = MagicMock()
    chain = client.table.return_value.select.return_value.eq.return_value
    chain.execute.return_value = MagicMock(data=rows)
    return client


@pytest.fixture()
def db_rows():
    """Patch the control-plane handle with an in-memory ``system_config``."""
    rows: list[dict] = []
    client = _client_with_rows(rows)
    cp.invalidate_control_plane_config()
    with mock.patch.object(cp, "control_plane_handle", return_value=client):
        yield rows, client
    cp.invalidate_control_plane_config()


def _env_without(*names):
    env = {k: v for k, v in os.environ.items() if k not in names}
    return mock.patch.dict(os.environ, env, clear=True)


# ─────────────────────────────────────────────────────── get_control_plane_config
def test_reader_returns_validated_db_value(db_rows):
    rows, _ = db_rows
    rows.append({"key": "runtime.max_concurrency", "value": 9})
    assert cp.get_control_plane_config("runtime.max_concurrency") == 9


def test_reader_falls_back_to_registry_default_when_key_absent(db_rows):
    assert (
        cp.get_control_plane_config("runtime.max_concurrency")
        == REGISTRY["runtime.max_concurrency"].default
    )
    assert cp.get_control_plane_config("runtime.max_concurrency", 77) == 77


def test_reader_rejects_invalid_value(db_rows):
    rows, _ = db_rows
    rows.append({"key": "system_modes.active", "value": "party"})
    assert cp.get_control_plane_config("system_modes.active") == "normal"


def test_reader_rejects_unregistered_key(db_rows):
    rows, _ = db_rows
    rows.append({"key": "totally.unknown", "value": 1})
    assert cp.get_control_plane_config("totally.unknown", "fb") == "fb"


def test_reader_never_raises_when_backend_down():
    cp.invalidate_control_plane_config()
    with mock.patch.object(cp, "control_plane_handle", side_effect=RuntimeError("down")):
        assert cp.get_control_plane_config("system_modes.active") == "normal"
    cp.invalidate_control_plane_config()


def test_snapshot_is_cached_one_query_per_ttl(db_rows):
    _, client = db_rows
    for _ in range(5):
        cp.get_control_plane_config("runtime.max_concurrency")
    assert client.table.call_count == 1


def test_config_service_invalidate_drops_snapshot(db_rows):
    from core.services.config_service import ConfigService

    rows, client = db_rows
    assert cp.get_control_plane_config("system_modes.active") == "normal"
    rows.append({"key": "system_modes.active", "value": "degraded"})
    with mock.patch("core.optimization.optimized_redis_client.get_redis_client", return_value=None):
        asyncio.run(ConfigService.invalidate("system_modes.active", "degraded"))
    assert cp.get_control_plane_config("system_modes.active") == "degraded"
    assert client.table.call_count == 2


def test_new_keys_registered_and_validated():
    assert REGISTRY["system_modes.active"].allowed_values == (
        "normal",
        "degraded",
        "maintenance",
        "lockdown",
    )
    assert REGISTRY["plans.catalog"].value_type is dict
    assert REGISTRY["ai_models.catalog"].value_type is dict
    with pytest.raises(ValueError):
        REGISTRY["system_modes.active"].validate("chaos")


# ─────────────────────────────────────────────────────────────── system_modes
def test_system_mode_precedence(db_rows):
    rows, _ = db_rows
    with _env_without("SYSTEM_MODE", "ENVIRONMENT", "APP_ENV"):
        assert system_modes.get_active_system_mode() == "normal"
        rows.append({"key": "system.maintenance_mode", "value": True})
        cp.invalidate_control_plane_config()
        assert system_modes.get_active_system_mode() == "maintenance"
        rows.append({"key": "system_modes.active", "value": "lockdown"})
        cp.invalidate_control_plane_config()
        assert system_modes.get_active_system_mode() == "lockdown"
        assert system_modes.is_lockdown() and not system_modes.is_write_allowed()
    with mock.patch.dict(os.environ, {"SYSTEM_MODE": "degraded"}):
        assert system_modes.get_active_system_mode() == "degraded"


# ──────────────────────────────────────────────────────────────── plans_ssot
def test_plans_read_tiers_not_top_level_json_keys(db_rows):
    plans = plans_ssot.all_plans()
    assert set(plans) == {"free", "starter", "pro", "enterprise"}
    assert "signup_bonus_usd" not in plans and "tiers" not in plans
    # price comes from pricing_tiers.json (same source billing_plans uses)
    assert float(plans["pro"]["price_usd"]) == 10.0
    assert plans["starter"]["price_usd"] is None


def test_tier_limits_match_legacy_tenant_admin_values(db_rows):
    from core.api.routes import tenant_admin

    assert plans_ssot.tier_limits() == plans_ssot.CODE_TIER_LIMITS
    assert tenant_admin.TIER_DEFAULTS is plans_ssot.CODE_TIER_LIMITS
    assert plans_ssot.get_plan_rpm("pro") == 200
    assert plans_ssot.get_plan_rpm("nonexistent") == 20


def test_plans_catalog_override_validated(db_rows):
    rows, _ = db_rows
    rows.append(
        {
            "key": "plans.catalog",
            "value": {
                "pro": {"requests_per_minute": 300, "max_tokens_per_day": -5},
                "team": {"price_usd": 49},
            },
        }
    )
    limits = plans_ssot.tier_limits()
    assert limits["pro"]["requests_per_minute"] == 300
    assert limits["pro"]["max_tokens_per_day"] == 1_000_000  # negative rejected
    assert limits["team"] == plans_ssot.CODE_TIER_LIMITS["free"]
    assert plans_ssot.get_plan("team")["price_usd"] == 49


def test_tenant_admin_tier_defaults_endpoint_uses_ssot(db_rows):
    from core.api.routes import tenant_admin

    rows, _ = db_rows
    rows.append({"key": "plans.catalog", "value": {"starter": {"requests_per_minute": 75}}})
    body = asyncio.run(tenant_admin.get_tier_defaults())
    assert body["tiers"]["starter"]["requests_per_minute"] == 75


# ───────────────────────────────────────────────────────── ai_models_catalog
def test_model_defaults_follow_registry(db_rows):
    assert (
        ai_models_catalog.get_model_id("default_chat")
        == REGISTRY["provider.default_model_chat"].default
    )
    assert (
        ai_models_catalog.get_model_id("unknown-alias")
        == REGISTRY["provider.default_model_chat"].default
    )
    assert (
        ai_models_catalog.get_model_id("default_fast")
        == REGISTRY["provider.fallback_order"].default[-1]
    )


def test_model_catalog_override_and_rejection(db_rows):
    rows, _ = db_rows
    rows.append({"key": "provider.default_model_chat", "value": "deepseek/deepseek-v3"})
    rows.append(
        {
            "key": "ai_models.catalog",
            "value": {"vision": {"id": "openai/gpt-4o"}, "bad": {"id": ""}},
        }
    )
    assert ai_models_catalog.get_model_id("vision") == "openai/gpt-4o"
    assert ai_models_catalog.get_model_id("bad") == "deepseek/deepseek-v3"
    assert ai_models_catalog.get_model_spec("default_chat")["provider"] == "deepseek"


# ───────────────────────────────────────────────────────────── public surfaces
def test_public_config_reflects_control_plane(db_rows):
    from core.api.routes.public_config import get_public_config

    rows, _ = db_rows
    rows.append({"key": "feature.browser", "value": True})
    rows.append({"key": "system_modes.active", "value": "maintenance"})
    with _env_without("SYSTEM_MODE"):
        body = asyncio.run(get_public_config())
    assert body.features["browser"] is True
    assert body.maintenanceMode is True


def test_api_key_vault_has_no_phantom_secure_store_call():
    from core.security import api_key_vault

    assert not hasattr(api_key_vault.ApiKeyVault, "resolve_from_secure_store")
