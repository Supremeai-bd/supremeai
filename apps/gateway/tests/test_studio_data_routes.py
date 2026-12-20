"""Contract tests for studio_data-backed routes in gateway.service.frontend_compat."""
from __future__ import annotations

import asyncio
import os
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from fastapi.testclient import TestClient

from gateway.service.app import app
from gateway.service.keygen import generate_key

client = TestClient(app)


def _admin_headers() -> dict[str, str]:
    with patch.dict(os.environ, {"SUPREMEAI_MASTER_KEY": "test-master-key-32-bytes-supersecret-token"}):
        token = generate_key(client_name="studio-admin", quota="unlimited")
    return {"Authorization": f"Bearer {token}"}


def _user_headers(user_id: str = "usr-abcdef123456") -> dict[str, str]:
    with patch.dict(os.environ, {"SUPREMEAI_MASTER_KEY": "test-master-key-32-bytes-supersecret-token"}):
        token = generate_key(client_name=f"usr-{user_id}", quota="standard")
    return {"Authorization": f"Bearer {token}"}


def test_platform_config_503_when_unconfigured():
    with patch.dict(os.environ, {"SUPABASE_URL": "", "SUPABASE_SERVICE_ROLE_KEY": ""}):
        res = client.get("/api/platform/config")
    assert res.status_code == 503


def test_platform_config_returns_public_projection():
    sample_config = {
        "maintenanceMode": False,
        "maintenanceMessage": "",
        "announcementBanner": {"active": False, "message": "", "level": "info"},
        "allowNewSignups": True,
        "defaultModelId": "supreme-spark",
        "featureFlags": {"maintenance_mode": False},
        "modelPolicies": {"supreme-spark": {"enabled": True, "minTier": "Free"}},
    }
    with patch("service.studio_data.platform_state", new=AsyncMock(return_value=(sample_config, {}, "2026-11-18T00:00:00Z"))):
        res = client.get("/api/platform/config")
    assert res.status_code == 200
    assert res.json()["defaultModelId"] == "supreme-spark"


def test_customers_requires_admin_auth():
    res = client.get("/api/customers")
    assert res.status_code == 403


def test_customers_list_with_admin_auth():
    with patch.dict(os.environ, {"SUPREMEAI_MASTER_KEY": "test-master-key-32-bytes-supersecret-token"}):
        headers = _admin_headers()
        with patch("service.studio_data.customers", new=AsyncMock(return_value=[{"id": "c1", "name": "Acme"}])):
            res = client.get("/api/customers", headers=headers)
    assert res.status_code == 200
    assert res.json() == {"customers": [{"id": "c1", "name": "Acme"}]}


def test_billing_wallet_requires_registered_account():
    res = client.get("/api/billing/wallet")
    assert res.status_code == 401


def test_billing_add_funds_never_fakes_paid_invoice():
    with patch.dict(os.environ, {"SUPREMEAI_MASTER_KEY": "test-master-key-32-bytes-supersecret-token"}):
        headers = _user_headers()
        res = client.post("/api/billing/add-funds", json={"amount": 25}, headers=headers)
    assert res.status_code == 503
    assert "not configured" in res.json()["detail"].lower()


def test_admin_feature_flags_requires_admin_and_reads_state():
    assert client.get("/api/admin/feature-flags").status_code == 403
    sample_config = {"featureFlags": {"maintenance_mode": False}, "modelPolicies": {}}
    with patch.dict(os.environ, {"SUPREMEAI_MASTER_KEY": "test-master-key-32-bytes-supersecret-token"}):
        headers = _admin_headers()
        with patch("service.studio_data.platform_state", new=AsyncMock(return_value=(sample_config, {}, "2026-11-18T00:00:00Z"))):
            res = client.get("/api/admin/feature-flags", headers=headers)
    assert res.status_code == 200
    assert res.json() == {"flags": {"maintenance_mode": False}}


def _platform_value() -> dict:
    return {
        "runtimeFeatureFlags": {
            "maintenance_mode": False,
            "mem0_enabled": True,
            "graphiti_enabled": False,
            "e2b_enabled": False,
        },
        "platformConfig": {
            "maintenanceMode": False,
            "maintenanceMessage": "",
            "announcementBanner": {"active": False, "message": "", "level": "info"},
            "allowNewSignups": True,
            "defaultModelId": "supreme-spark",
            "modelPolicies": {"supreme-spark": {"enabled": True, "minTier": "Free"}},
        },
    }


def test_platform_state_reads_canonical_flags_from_the_ssot():
    from core import feature_flag_service
    from gateway.service import studio_data

    record = {"value": _platform_value(), "updated_at": "revision-1"}
    with (
        patch.object(studio_data, "_rows", new=AsyncMock(return_value=[record])),
        patch.object(
            feature_flag_service,
            "get_all_flags",
            return_value={"mem0_enabled": False, "graphiti_enabled": True, "e2b_enabled": False},
        ),
    ):
        config, _, _ = asyncio.run(studio_data.platform_state())

    assert config["featureFlags"]["mem0_enabled"] is False
    assert config["featureFlags"]["graphiti_enabled"] is True


def test_canonical_flag_update_uses_only_the_audited_ssot():
    from core import feature_flag_service
    from gateway.service import studio_data

    record = {"value": _platform_value(), "updated_at": "revision-1"}
    flags = {"mem0_enabled": True, "graphiti_enabled": False, "e2b_enabled": False}
    rows = AsyncMock(return_value=[record])
    with (
        patch.object(studio_data, "_rows", new=rows),
        patch.object(feature_flag_service, "get_all_flags", side_effect=lambda: dict(flags)),
        patch.object(
            feature_flag_service,
            "set_flag",
            side_effect=lambda name, enabled: flags.__setitem__(name, enabled),
        ) as set_flag,
    ):
        config = asyncio.run(
            studio_data.change_platform(flag={"name": "mem0_enabled", "enabled": False})
        )

    set_flag.assert_called_once_with("mem0_enabled", False)
    assert config["featureFlags"]["mem0_enabled"] is False
    assert [call.args[0] for call in rows.await_args_list] == ["GET"]


def test_canonical_flag_write_failure_is_503_without_local_fallback():
    from core import feature_flag_service
    from gateway.service import studio_data

    record = {"value": _platform_value(), "updated_at": "revision-1"}
    rows = AsyncMock(return_value=[record])
    with (
        patch.object(studio_data, "_rows", new=rows),
        patch.object(
            feature_flag_service,
            "get_all_flags",
            return_value={"mem0_enabled": True, "graphiti_enabled": False, "e2b_enabled": False},
        ),
        patch.object(feature_flag_service, "set_flag", side_effect=RuntimeError("db unavailable")),
        pytest.raises(HTTPException) as raised,
    ):
        asyncio.run(studio_data.change_platform(flag={"name": "mem0_enabled", "enabled": False}))

    assert raised.value.status_code == 503
    assert [call.args[0] for call in rows.await_args_list] == ["GET"]


def test_noncanonical_maintenance_flag_remains_in_platform_settings():
    from gateway.service import studio_data

    config = {
        "maintenanceMode": False,
        "maintenanceMessage": "",
        "announcementBanner": {"active": False, "message": "", "level": "info"},
        "allowNewSignups": True,
        "defaultModelId": "supreme-spark",
        "featureFlags": {
            "maintenance_mode": False,
            "mem0_enabled": False,
            "graphiti_enabled": False,
            "e2b_enabled": False,
        },
        "modelPolicies": {"supreme-spark": {"enabled": True, "minTier": "Free"}},
    }
    raw = _platform_value()
    rows = AsyncMock(return_value=[{"id": "global"}])
    with (
        patch.object(studio_data, "platform_state", new=AsyncMock(return_value=(config, raw, "revision-1"))),
        patch.object(studio_data, "_rows", new=rows),
    ):
        updated = asyncio.run(
            studio_data.change_platform(flag={"name": "maintenance_mode", "enabled": True})
        )

    assert updated["maintenanceMode"] is True
    assert rows.await_args.args[0] == "PATCH"
    saved = rows.await_args.args[3]["value"]
    assert saved["runtimeFeatureFlags"]["maintenance_mode"] is True
    assert saved["platformConfig"]["maintenanceMode"] is True
