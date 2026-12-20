"""High-signal unit coverage for API-key route ownership and lifecycle paths.

বাংলা মন্তব্য: DB, rate limiting, and credentials stay mocked; these tests exercise
actual route decisions, ownership checks, pagination, and failure responses.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from core.api.routes import api_keys as routes


def _request(
    user="owner-1",
    *,
    api_key: dict | None = None,
    client: tuple[str, int] | None = ("192.0.2.10", 1234),
) -> Request:
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/api-keys/test",
            "headers": [],
            "query_string": b"",
            "client": client,
            "state": {},
        }
    )
    if user is not None:
        request.state.user = user
    if api_key is not None:
        request.state.api_key = api_key
    return request


class TestRouteHelpers:
    def test_current_user_supports_mapping_and_string_principals(self):
        assert routes._get_current_user(_request({"sub": "user-1"})) == "user-1"
        assert routes._get_current_user(_request("user-2")) == "user-2"

    def test_current_user_test_fallback_and_unauthenticated_failure(self, monkeypatch):
        import utils.environment as environment

        request = _request(user=None)
        monkeypatch.setattr(environment, "is_test_environment", lambda: True)
        assert routes._get_current_user(request) == "test_owner"

        monkeypatch.setattr(environment, "is_test_environment", lambda: False)
        with pytest.raises(HTTPException) as exc:
            routes._get_current_user(request)
        assert exc.value.status_code == 401

    def test_admin_guard_allows_admin_only(self):
        payload = {"role": "admin", "sub": "admin-1"}
        assert routes._require_admin(payload) is payload
        with pytest.raises(HTTPException) as exc:
            routes._require_admin({"role": "member"})
        assert exc.value.status_code == 403

    @pytest.mark.parametrize(
        ("api_key", "expected"),
        [(None, None), ({}, None), ({"id": 0}, None), ({"id": 7}, "ak_7")],
    )
    def test_api_key_owner_identity(self, api_key, expected):
        assert routes._get_api_key_owner(_request(api_key=api_key)) == expected


class TestCreateAndListRoutes:
    @pytest.mark.asyncio
    async def test_create_key_uses_authenticated_owner_and_expiry(self, monkeypatch):
        raw_key = "sk-supreme-test-secret"
        record = {
            "id": 3,
            "name": "automation",
            "rate_limit_rps": 12,
            "expires_at": 173800,
            "created_at": 1000,
            "scopes": ["read"],
        }
        create = AsyncMock(return_value=record)
        monkeypatch.setattr(routes, "generate_api_key", lambda: raw_key)
        monkeypatch.setattr(routes, "hash_api_key", lambda value: f"hashed:{value}")
        monkeypatch.setattr(routes, "mask_api_key", lambda value: "sk-supreme-***")
        monkeypatch.setattr(routes.time, "time", lambda: 1000)
        monkeypatch.setattr(routes, "db_create_api_key", create)

        response = await routes.create_key(
            routes.CreateAPIKeyRequest(
                user_id="untrusted-request-owner",
                name="automation",
                rate_limit_rps=12,
                expires_in_days=2,
                scopes=["read"],
            ),
            _request({"sub": "owner-1"}, api_key={"id": 8}),
        )

        create.assert_awaited_once_with(
            user_id="owner-1:api_key:ak_8",
            name="automation",
            key_hash=f"hashed:{raw_key}",
            key_masked="sk-supreme-***",
            key_prefix=raw_key[:12],
            rate_limit_rps=12,
            expires_at=1000 + 2 * 86400,
            scopes=["read"],
        )
        assert response["key"] == raw_key
        assert response["id"] == 3
        assert response["warning"].startswith("Store this key securely")

    @pytest.mark.asyncio
    async def test_create_key_without_expiry_and_failed_persistence(self, monkeypatch):
        create = AsyncMock(return_value=None)
        monkeypatch.setattr(routes, "generate_api_key", lambda: "generated")
        monkeypatch.setattr(routes, "hash_api_key", lambda _: "hash")
        monkeypatch.setattr(routes, "mask_api_key", lambda _: "masked")
        monkeypatch.setattr(routes, "db_create_api_key", create)

        with pytest.raises(HTTPException) as exc:
            await routes.create_key(
                routes.CreateAPIKeyRequest(user_id="ignored", name="no-expiry"),
                _request("owner-2", api_key={"id": 0}),
            )
        assert exc.value.status_code == 500
        assert create.await_args.kwargs["user_id"] == "owner-2"
        assert create.await_args.kwargs["expires_at"] is None

    @pytest.mark.asyncio
    async def test_list_user_keys_applies_offset_and_preserves_total(self, monkeypatch):
        keys = [{"id": key_id} for key_id in range(1, 6)]
        fetch = AsyncMock(return_value=keys)
        monkeypatch.setattr(routes, "get_api_keys_by_user", fetch)

        response = await routes.list_user_keys(_request("owner-1"), limit=2, offset=2)

        fetch.assert_awaited_once_with("owner-1")
        assert response == {"keys": keys[2:4], "total": 5}

    @pytest.mark.asyncio
    async def test_list_all_keys_forwards_pagination(self, monkeypatch):
        keys = [{"id": 10}, {"id": 11}]
        fetch = AsyncMock(return_value=keys)
        monkeypatch.setattr(routes, "get_all_api_keys", fetch)

        response = await routes.list_all_keys(
            _request(), limit=2, offset=7, admin_user={"role": "admin"}
        )

        fetch.assert_awaited_once_with(limit=2, offset=7)
        assert response == {"keys": keys, "total": 2}


class TestOwnedKeyRoutes:
    @pytest.mark.asyncio
    async def test_get_key_rejects_missing_and_cross_owner_records(self, monkeypatch):
        fetch = AsyncMock(side_effect=[None, {"id": 4, "user_id": "other-owner"}])
        monkeypatch.setattr(routes, "get_api_key_by_id", fetch)

        for _ in range(2):
            with pytest.raises(HTTPException) as exc:
                await routes.get_key(4, _request("owner-1"))
            assert exc.value.status_code == 404

    @pytest.mark.asyncio
    async def test_get_key_returns_owned_record(self, monkeypatch):
        record = {"id": 4, "user_id": "owner-1"}
        monkeypatch.setattr(routes, "get_api_key_by_id", AsyncMock(return_value=record))
        assert await routes.get_key(4, _request("owner-1")) is record

    @pytest.mark.asyncio
    async def test_revoke_key_checks_owner_then_returns_database_result(self, monkeypatch):
        record = {"id": 4, "user_id": "owner-1"}
        updated = {"id": 4, "revoked": True}
        monkeypatch.setattr(routes, "get_api_key_by_id", AsyncMock(return_value=record))
        revoke = AsyncMock(return_value=updated)
        monkeypatch.setattr(routes, "db_revoke_api_key", revoke)

        assert await routes.revoke_key(4, _request("owner-1")) == {
            "status": "revoked",
            "key": updated,
        }
        revoke.assert_awaited_once_with(4)

        monkeypatch.setattr(
            routes,
            "get_api_key_by_id",
            AsyncMock(side_effect=[{**record, "user_id": "other"}, None]),
        )
        for _ in range(2):
            with pytest.raises(HTTPException) as exc:
                await routes.revoke_key(4, _request("owner-1"))
            assert exc.value.status_code == 404
        revoke.assert_awaited_once_with(4)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("delete_result", [True, False])
    async def test_delete_key_success_and_database_failure(self, monkeypatch, delete_result):
        monkeypatch.setattr(
            routes, "get_api_key_by_id", AsyncMock(return_value={"id": 5, "user_id": "owner-1"})
        )
        delete = AsyncMock(return_value=delete_result)
        monkeypatch.setattr(routes, "delete_api_key", delete)

        if delete_result:
            assert await routes.delete_key(5, _request()) == {"status": "deleted", "key_id": 5}
        else:
            with pytest.raises(HTTPException) as exc:
                await routes.delete_key(5, _request())
            assert exc.value.status_code == 500
        delete.assert_awaited_once_with(5)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("record", [None, {"id": 5, "user_id": "another-owner"}])
    async def test_delete_key_hides_missing_and_foreign_records(self, monkeypatch, record):
        monkeypatch.setattr(routes, "get_api_key_by_id", AsyncMock(return_value=record))
        delete = AsyncMock(return_value=True)
        monkeypatch.setattr(routes, "delete_api_key", delete)

        with pytest.raises(HTTPException) as exc:
            await routes.delete_key(5, _request())
        assert exc.value.status_code == 404
        delete.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_rotate_key_rejects_missing_and_foreign_records(self, monkeypatch):
        fetch = AsyncMock(side_effect=[None, {"id": 5, "user_id": "another-owner"}])
        monkeypatch.setattr(routes, "get_api_key_by_id", fetch)
        verify = AsyncMock(return_value=True)
        monkeypatch.setattr(routes, "verify_api_key", verify)

        for _ in range(2):
            with pytest.raises(HTTPException) as exc:
                await routes.rotate_key(5, routes.RotateAPIKeyRequest(old_key="old"), _request())
            assert exc.value.status_code == 404
        verify.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_rotate_key_rejects_wrong_old_key_and_records_client(self, monkeypatch):
        monkeypatch.setattr(
            routes,
            "get_api_key_by_id",
            AsyncMock(return_value={"id": 5, "user_id": "owner-1", "key_hash": "expected"}),
        )
        monkeypatch.setattr(routes, "verify_api_key", lambda key, expected: False)
        record_event = AsyncMock()
        monkeypatch.setattr(routes, "record_api_key_event", record_event)

        with pytest.raises(HTTPException) as exc:
            await routes.rotate_key(5, routes.RotateAPIKeyRequest(old_key="wrong"), _request())

        assert exc.value.status_code == 400
        record_event.assert_awaited_once_with(5, "rotate_failed", "Old key mismatch", "192.0.2.10")

    @pytest.mark.asyncio
    async def test_rotate_key_success_and_persistence_failure(self, monkeypatch):
        record = {"id": 5, "user_id": "owner-1", "key_hash": "old-hash"}
        monkeypatch.setattr(routes, "get_api_key_by_id", AsyncMock(return_value=record))
        monkeypatch.setattr(routes, "verify_api_key", lambda key, expected: key == "old-key")
        monkeypatch.setattr(routes, "generate_api_key", lambda: "new-secret")
        monkeypatch.setattr(routes, "hash_api_key", lambda value: f"hash:{value}")
        monkeypatch.setattr(routes, "mask_api_key", lambda value: "new-mask")
        rotate = AsyncMock(return_value={"key_masked": "new-mask"})
        record_event = AsyncMock()
        monkeypatch.setattr(routes, "db_rotate_api_key", rotate)
        monkeypatch.setattr(routes, "record_api_key_event", record_event)
        request = routes.RotateAPIKeyRequest(old_key="old-key", grace_period_hours=6)

        result = await routes.rotate_key(5, request, _request())

        assert result == {
            "status": "rotated",
            "new_key": "new-secret",
            "key_masked": "new-mask",
            "grace_period_hours": 6,
        }
        rotate.assert_awaited_once_with(
            key_id=5,
            new_key_hash="hash:new-secret",
            new_key_masked="new-mask",
            new_key_prefix="new-secret"[:12],
        )
        record_event.assert_awaited_once_with(5, "rotated", "Grace period: 6h")

        rotate.return_value = None
        with pytest.raises(HTTPException) as exc:
            await routes.rotate_key(5, request, _request())
        assert exc.value.status_code == 500

    @pytest.mark.asyncio
    async def test_usage_is_capped_and_sliced(self, monkeypatch):
        record = {"id": 5, "user_id": "owner-1"}
        monkeypatch.setattr(routes, "get_api_key_by_id", AsyncMock(return_value=record))
        usage = [{"request": index} for index in range(120)]
        fetch = AsyncMock(side_effect=lambda _key_id, *, limit: usage[:limit])
        monkeypatch.setattr(routes, "get_api_key_usage", fetch)

        response = await routes.key_usage(5, _request(), limit=150)

        fetch.assert_awaited_once_with(5, limit=routes.KEY_USAGE_LIMIT)
        assert response["usage"] == usage[: routes.KEY_USAGE_LIMIT]

        fetch.reset_mock(return_value=True)
        fetch.return_value = usage[:10]
        response = await routes.key_usage(5, _request(), limit=3)
        fetch.assert_awaited_once_with(5, limit=3)
        assert response["usage"] == usage[:3]

    @pytest.mark.asyncio
    async def test_usage_hides_missing_and_foreign_records(self, monkeypatch):
        fetch = AsyncMock(side_effect=[None, {"id": 5, "user_id": "another-owner"}])
        monkeypatch.setattr(routes, "get_api_key_by_id", fetch)
        get_usage = AsyncMock(return_value=[])
        monkeypatch.setattr(routes, "get_api_key_usage", get_usage)

        for _ in range(2):
            with pytest.raises(HTTPException) as exc:
                await routes.key_usage(5, _request())
            assert exc.value.status_code == 404
        get_usage.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_stats_and_usage_recording(self, monkeypatch):
        record = {"id": 5, "user_id": "owner-1"}
        monkeypatch.setattr(routes, "get_api_key_by_id", AsyncMock(return_value=record))
        stats = {"total_requests": 4}
        get_stats = AsyncMock(return_value=stats)
        monkeypatch.setattr(routes, "get_api_key_usage_stats", get_stats)

        assert await routes.key_stats(5, _request()) is stats
        get_stats.assert_awaited_once_with(5)

        usage = AsyncMock()
        monkeypatch.setattr(routes, "record_api_key_usage", usage)
        assert await routes.record_usage_hook(5, _request(client=None), {}) == {"recorded": True}
        usage.assert_awaited_once_with(5, "unknown", 200, 0.0, None)

        usage.reset_mock()
        request = _request(client=("198.51.100.4", 8080))
        payload = {"endpoint": "/chat", "status_code": 503, "latency_ms": 12.5}
        assert await routes.record_usage_hook(5, request, payload) == {"recorded": True}
        usage.assert_awaited_once_with(5, "/chat", 503, 12.5, "198.51.100.4")

    @pytest.mark.asyncio
    async def test_stats_hides_missing_and_foreign_records(self, monkeypatch):
        fetch = AsyncMock(side_effect=[None, {"id": 5, "user_id": "another-owner"}])
        monkeypatch.setattr(routes, "get_api_key_by_id", fetch)
        get_stats = AsyncMock(return_value={})
        monkeypatch.setattr(routes, "get_api_key_usage_stats", get_stats)

        for _ in range(2):
            with pytest.raises(HTTPException) as exc:
                await routes.key_stats(5, _request())
            assert exc.value.status_code == 404
        get_stats.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_usage_recording_rejects_another_users_key(self, monkeypatch):
        monkeypatch.setattr(
            routes, "get_api_key_by_id", AsyncMock(return_value={"id": 5, "user_id": "other"})
        )
        usage = AsyncMock()
        monkeypatch.setattr(routes, "record_api_key_usage", usage)

        with pytest.raises(HTTPException) as exc:
            await routes.record_usage_hook(5, _request(), {})
        assert exc.value.status_code == 404
        usage.assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("stats", "used", "alert"),
        [({}, 0, False), ({"total_requests": 50}, 50, False), ({"total_requests": 51}, 51, True)],
    )
    async def test_quota_alert_boundary(self, monkeypatch, stats, used, alert):
        monkeypatch.setattr(
            routes, "get_api_key_by_id", AsyncMock(return_value={"id": 5, "user_id": "owner-1"})
        )
        monkeypatch.setattr(routes, "get_api_key_usage_stats", AsyncMock(return_value=stats))

        assert await routes.quota_alert(5, _request()) == {
            "key_id": 5,
            "rpm_used": used,
            "alert": alert,
        }

    @pytest.mark.asyncio
    async def test_quota_alert_hides_missing_and_foreign_records(self, monkeypatch):
        fetch = AsyncMock(side_effect=[None, {"id": 5, "user_id": "another-owner"}])
        monkeypatch.setattr(routes, "get_api_key_by_id", fetch)
        get_stats = AsyncMock(return_value={"total_requests": 100})
        monkeypatch.setattr(routes, "get_api_key_usage_stats", get_stats)

        for _ in range(2):
            with pytest.raises(HTTPException) as exc:
                await routes.quota_alert(5, _request())
            assert exc.value.status_code == 404
        get_stats.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_bulk_delete_accumulates_deleted_missing_and_failed_ids(self, monkeypatch):
        fetch = AsyncMock(
            side_effect=[{"id": 1}, None, {"id": 3}]
        )
        delete = AsyncMock(side_effect=[True, False])
        monkeypatch.setattr(routes, "get_api_key_by_id", fetch)
        monkeypatch.setattr(routes, "delete_api_key", delete)

        result = await routes.bulk_delete(
            _request(), routes.BulkDeleteRequest(key_ids=[1, 2, 3]), admin_user={"role": "admin"}
        )

        assert result == {"deleted": [1], "failed": [2, 3]}
        assert fetch.await_count == 3
        assert delete.await_args_list[0].args == (1,)
        assert delete.await_args_list[1].args == (3,)


class TestCompatibilityHelpers:
    @pytest.mark.asyncio
    async def test_create_api_key_delegates_and_supports_database_fallback(self, monkeypatch):
        payload = routes.CreateAPIKeyRequest(user_id="caller", name="cli-key")
        request = _request()
        create_route = AsyncMock(return_value={"id": 1})
        monkeypatch.setattr(routes, "create_key", create_route)

        assert await routes.create_api_key(request, payload) == {"id": 1}
        create_route.assert_awaited_once_with(payload, request)

        create_db = AsyncMock(return_value={"id": 2})
        monkeypatch.setattr(routes, "db_create_api_key", create_db)
        result = await routes.create_api_key(None, None, "hash", "masked", "prefix")
        assert result == {"id": 2}
        create_db.assert_awaited_once_with(
            user_id="", name="", key_hash="hash", key_masked="masked", key_prefix="prefix"
        )

    @pytest.mark.asyncio
    async def test_revoke_api_key_numeric_route_and_database_fallback(self, monkeypatch):
        request = _request()
        revoke_route = AsyncMock(return_value={"status": "revoked"})
        monkeypatch.setattr(routes, "revoke_key", revoke_route)
        assert await routes.revoke_api_key("12", request) == {"status": "revoked"}
        revoke_route.assert_awaited_once_with(12, request)

        revoke_db = AsyncMock(return_value={"id": 0})
        monkeypatch.setattr(routes, "db_revoke_api_key", revoke_db)
        await routes.revoke_api_key("not-a-number", request)
        revoke_db.assert_awaited_once_with(0)
        revoke_db.reset_mock()
        await routes.revoke_api_key(15, None)
        revoke_db.assert_awaited_once_with(15)

    @pytest.mark.asyncio
    async def test_rotate_api_key_requires_old_key_and_delegates_securely(self, monkeypatch):
        request = _request()
        with pytest.raises(HTTPException) as exc:
            await routes.rotate_api_key("12", request)
        assert exc.value.status_code == 400
        assert "old key" in exc.value.detail.lower()

        rotate_route = AsyncMock(return_value={"status": "rotated"})
        monkeypatch.setattr(routes, "rotate_key", rotate_route)
        result = await routes.rotate_api_key(
            "12", request, old_key="previous", grace_period_hours=4
        )
        assert result == {"status": "rotated"}
        assert rotate_route.await_args.args[0] == 12
        assert rotate_route.await_args.args[1] == routes.RotateAPIKeyRequest(
            old_key="previous", grace_period_hours=4
        )
        assert rotate_route.await_args.args[2] is request

        rotate_db = AsyncMock(return_value={"id": 0})
        monkeypatch.setattr(routes, "db_rotate_api_key", rotate_db)
        await routes.rotate_api_key("invalid", None, "new-mask", "new-prefix")
        rotate_db.assert_awaited_once_with(
            key_id=0, new_key_hash="", new_key_masked="new-mask", new_key_prefix="new-prefix"
        )

    def test_legacy_list_name_is_the_same_handler(self):
        assert routes.list_api_keys is routes.list_user_keys
