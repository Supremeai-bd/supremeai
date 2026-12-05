# tests/test_api_config_routes.py
"""Tests for API config routes."""

from unittest.mock import AsyncMock, patch

import pytest

# বাংলা মন্তব্য: ল্যাগ-ফ্রি ও হাই-পারফর্মেন্স ইউনিট টেস্টিংয়ের জন্য সকেট/ইনফ্রাস্ট্রাকচার ডিপেনডেন্সি ছাড়াই হ্যান্ডলার মেথডগুলো সরাসরি কল করা হচ্ছে।
from api.routes.config_routes import (
    _ConfigDBClientWrapper,
    db,
    get_config_by_key,
    get_public_config,
    router,
    update_config_by_key,
)
from fastapi import HTTPException, Response

from core.services.config_errors import ConfigBackendUnavailable
from core.services.config_service import ConfigService


@pytest.fixture(autouse=True)
def _no_redis_invalidation():
    # বাংলা: Phase 0 — PUT সফল হলে ConfigService.invalidate Redis key মুছে দেয়;
    # unit test-এ আসল Redis নেই, তাই invalidate stub করা হলো (call যাচাই করা যায়)।
    with patch.object(ConfigService, "invalidate", new=AsyncMock()) as inv:
        yield inv


@pytest.mark.asyncio
async def test_get_public_config():
    """Test getting public configuration."""
    response = Response()
    data = await get_public_config(response)
    assert "ENV" in data
    assert "BACKEND_URL" in data
    assert "FEATURES" in data
    assert response.headers.get("Cache-Control") == "public, max-age=3600, s-maxage=86400"


@pytest.mark.asyncio
async def test_get_config_by_key_success():
    """Test getting config by key with valid admin token."""
    with patch.object(db, "get_config", return_value="test_value"):
        data = await get_config_by_key("test_key", admin={"role": "admin"})
        assert data["key"] == "test_key"
        assert data["value"] == "test_value"


@pytest.mark.asyncio
async def test_get_config_by_key_not_found():
    """Test getting config by key that doesn't exist."""
    with patch.object(db, "get_config", return_value=None):
        with pytest.raises(HTTPException) as exc_info:
            await get_config_by_key("nonexistent_key", admin={"role": "admin"})
        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == "Config key not found"


@pytest.mark.asyncio
async def test_update_config_by_key_success(_no_redis_invalidation):
    """Registered key: validated → persisted with category/actor → cache invalidated."""
    with patch.object(
        db, "set_config", return_value={"version": 2, "previous_version": 1}
    ) as mock_set_config:
        data = await update_config_by_key(
            "runtime.max_concurrency", value=10, admin={"role": "admin", "sub": "owner"}
        )
        assert data["status"] == "success"
        assert data["version"] == 2
        assert data["previous_version"] == 1
        args, kwargs = mock_set_config.call_args
        assert args[:3] == ("runtime.max_concurrency", 10, "runtime")
        assert kwargs["actor"] == "owner"
        assert kwargs["expected_version"] is None
    _no_redis_invalidation.assert_awaited_once_with("runtime.max_concurrency", 10)


def test_config_db_client_wrapper_initialization():
    """Test initialization of config DB client wrapper."""
    wrapper = _ConfigDBClientWrapper()
    assert wrapper.client is None


def test_config_db_client_wrapper_get_config():
    """Test get_config method of config DB client wrapper."""
    wrapper = _ConfigDBClientWrapper()
    result = wrapper.get_config("test_key")
    assert result is None


def test_config_db_client_wrapper_set_config():
    """Without a DB backend the write must fail loudly (was a silent no-op success)."""
    wrapper = _ConfigDBClientWrapper()
    with (
        patch.object(_ConfigDBClientWrapper, "_backend", staticmethod(lambda: None)),
        pytest.raises(ConfigBackendUnavailable),
    ):
        wrapper.set_config("runtime.max_concurrency", 5)


def test_config_router_prefix_and_tags():
    """Test that the router has the correct prefix and tags."""
    assert router.prefix == "/config"
    assert "Global Config" in router.tags


@pytest.mark.asyncio
async def test_update_config_by_key_with_various_types():
    """Every registry value type round-trips; wrong types/bounds are rejected (422)."""
    accepted = [
        ("system.maintenance_message", "down for upgrade", "down for upgrade"),
        ("runtime.retry_count", 4, 4),
        ("retry_budget_refill_rate", 2.5, 2.5),
        ("feature.chat", True, True),
        # tuple-typed keys accept JSON lists and are stored as JSON lists
        ("navigation.user", ["chat", "settings"], ["chat", "settings"]),
        ("model_registry", {"nested": "value"}, {"nested": "value"}),
    ]
    for key, value, stored in accepted:
        with patch.object(db, "set_config", return_value={"version": 1}) as mock_set_config:
            data = await update_config_by_key(key, value=value, admin={"role": "admin"})
            assert data["status"] == "success"
            assert mock_set_config.call_args.args[:2] == (key, stored)

    rejected = [
        ("runtime.retry_count", None),  # null
        ("runtime.retry_count", True),  # bool is not an int here
        ("runtime.retry_count", 11),  # above maximum
        ("feature.chat", "yes"),  # wrong type
        ("model_registry", [1, 2, 3]),  # list for a dict key
    ]
    for key, value in rejected:
        with patch.object(db, "set_config") as mock_set_config:
            with pytest.raises(HTTPException) as exc_info:
                await update_config_by_key(key, value=value, admin={"role": "admin"})
            assert exc_info.value.status_code == 422
            mock_set_config.assert_not_called()


@pytest.mark.asyncio
async def test_get_config_by_key_special_characters():
    """Test getting config by key with special characters."""
    special_keys = [
        "test-key",
        "test_key",
        "test.key",
        "test_key_123",
        "TestKey",
        "test_key_with_underscores",
    ]

    for key in special_keys:
        with patch.object(db, "get_config", return_value=f"value_for_{key}"):
            data = await get_config_by_key(key, admin={"role": "admin"})
            assert data["key"] == key
            assert data["value"] == f"value_for_{key}"


@pytest.mark.asyncio
async def test_update_config_by_key_special_characters():
    """Unregistered keys (any spelling) fail closed with 422 and never reach the DB."""
    special_keys = [
        "test-key",
        "test_key",
        "test.key",
        "test_key_123",
        "TestKey",
        "test_key_with_underscores",
    ]

    for key in special_keys:
        with patch.object(db, "set_config") as mock_set_config:
            with pytest.raises(HTTPException) as exc_info:
                await update_config_by_key(key, value="test_value", admin={"role": "admin"})
            assert exc_info.value.status_code == 422
            assert "config_registry" in exc_info.value.detail
            mock_set_config.assert_not_called()


@pytest.mark.asyncio
async def test_config_public_endpoint_response_structure():
    """Test the structure of the public config response."""
    response = Response()
    data = await get_public_config(response)

    assert "ENV" in data
    assert "BACKEND_URL" in data
    assert "FEATURES" in data

    features = data["FEATURES"]
    assert isinstance(features, dict)
    assert "morphic_rewrite" in features
    assert "sandbox_v2" in features
    assert "background_tasks_enabled" in features


@pytest.mark.asyncio
async def test_config_public_endpoint_caching_headers():
    """Test that the public config endpoint sets correct caching headers."""
    response = Response()
    await get_public_config(response)
    cache_header = response.headers.get("Cache-Control")
    assert cache_header == "public, max-age=3600, s-maxage=86400"


def test_config_router_tags():
    """Test that the config router has the correct tags."""
    assert "Global Config" in router.tags


def test_config_router_methods():
    """Test that the config router has the correct HTTP methods."""
    routes = [route.path for route in router.routes]
    assert "/config/public" in routes
    assert "/config/{key}" in routes
