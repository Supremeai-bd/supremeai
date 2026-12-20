"""গ্যাপ ফিক্স রিগ্রেশন টেস্ট: production-এ fake screencast frame আর পাঠানো হবে না,
এবং একই takeover token দ্বিতীয়বার ব্যবহার করা যাবে না (replay protection)।"""

import json
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
from api.routes import session_takeover
from fastapi import HTTPException


@pytest.mark.asyncio
async def test_verify_takeover_token_rejects_unknown_token(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_ENV", "test")
    monkeypatch.delenv("ALLOWED_TAKEOVER_TOKENS", raising=False)
    with patch.object(session_takeover, "_redis_client", AsyncMock(return_value=None)):
        result = await session_takeover.verify_takeover_token(
            "tok_not_in_allowlist", "bs_unknown"
        )
    assert result is False


@pytest.mark.asyncio
async def test_verify_takeover_token_rejects_replay_when_redis_available(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_ENV", "test")
    fake_redis = AsyncMock()
    fake_redis.get.side_effect = [
        json.dumps({"session_id": "bs_test"}),
        json.dumps({"session_id": "bs_test"}),
    ]
    # বাংলা মন্তব্য (review-fix #2416 "burn-window"): consume এখন DELETE-first —
    # Redis-এর atomic DELETE-ই single-use claim; প্রথম কলার deleted=1 পায়,
    # replay করা দ্বিতীয় কলার deleted=0 (টোকেন আগেই consumed)।
    fake_redis.delete.side_effect = [1, 0]
    # SET এখন কেবল audit marker (takeover_used:<token>) — রিটার্ন মান ব্যবহৃত হয় না।
    fake_redis.set.return_value = True

    with patch.object(
        session_takeover, "_redis_client", AsyncMock(return_value=fake_redis)
    ):
        first = await session_takeover.verify_takeover_token("tok_abc123", "bs_test")
        second = await session_takeover.verify_takeover_token("tok_abc123", "bs_test")

    assert first is True
    assert second is False
    # atomic claim: দুই কলারই DELETE চেষ্টা করেছে, প্রথমটাই জিতেছে
    assert fake_redis.delete.await_args_list == [
        call("takeover_token:tok_abc123"),
        call("takeover_token:tok_abc123"),
    ]
    # audit marker কেবল সফল প্রথম কলে লেখা হয়
    fake_redis.set.assert_awaited_once_with("takeover_used:tok_abc123", "1", nx=True, ex=300)


def test_is_production_flag(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_ENV", "production")
    assert session_takeover._is_production() is True
    monkeypatch.setenv("SUPREMEAI_ENV", "development")
    assert session_takeover._is_production() is False
    monkeypatch.delenv("SUPREMEAI_ENV", raising=False)
    assert session_takeover._is_production() is False


@pytest.mark.asyncio
async def test_request_takeover_persists_session_binding_with_ttl(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_ENV", "test")
    fake_redis = AsyncMock()
    fake_redis.set.return_value = True
    request = SimpleNamespace(
        state=SimpleNamespace(user={"role": "admin", "sub": "admin-1"})
    )

    with patch.object(
        session_takeover, "_redis_client", AsyncMock(return_value=fake_redis)
    ):
        result = await session_takeover.request_takeover(
            session_takeover.TakeoverRequest(session_id="bs_issued"), request
        )

    assert result["session_id"] == "bs_issued"
    assert result["expires_in"] == 300
    key, raw_record = fake_redis.set.await_args.args
    assert key == f"takeover_token:{result['token']}"
    assert json.loads(raw_record)["session_id"] == "bs_issued"
    assert fake_redis.set.await_args.kwargs == {"ex": 300}


@pytest.mark.asyncio
async def test_request_takeover_fails_closed_when_shared_store_is_unavailable(
    monkeypatch,
):
    monkeypatch.setenv("ALLOWED_TAKEOVER_TOKENS", "tok_existing_static")
    request = SimpleNamespace(
        state=SimpleNamespace(user={"role": "admin", "sub": "admin-1"})
    )

    with (
        patch.object(session_takeover, "_redis_client", AsyncMock(return_value=None)),
        pytest.raises(HTTPException) as error,
    ):
        await session_takeover.request_takeover(
            session_takeover.TakeoverRequest(session_id="bs_unavailable"), request
        )

    assert error.value.status_code == 503
    assert os.environ["ALLOWED_TAKEOVER_TOKENS"] == "tok_existing_static"


@pytest.mark.parametrize("store_failure", ["no_ack", "exception"])
@pytest.mark.asyncio
async def test_request_takeover_fails_closed_when_redis_write_fails(
    monkeypatch, store_failure
):
    monkeypatch.setenv("SUPREMEAI_ENV", "test")
    monkeypatch.setenv("ALLOWED_TAKEOVER_TOKENS", "tok_static")
    fake_redis = AsyncMock()
    if store_failure == "exception":
        fake_redis.set.side_effect = OSError("redis write failed")
    else:
        fake_redis.set.return_value = None
    request = SimpleNamespace(
        state=SimpleNamespace(user={"role": "admin", "sub": "admin-1"})
    )

    with (
        patch.object(
            session_takeover, "_redis_client", AsyncMock(return_value=fake_redis)
        ),
        pytest.raises(HTTPException) as error,
    ):
        await session_takeover.request_takeover(
            session_takeover.TakeoverRequest(session_id="bs_write_failed"), request
        )

    assert error.value.status_code == 503
    assert os.environ["ALLOWED_TAKEOVER_TOKENS"] == "tok_static"


@pytest.mark.parametrize("redis_available", [False, True])
@pytest.mark.asyncio
async def test_production_verification_never_uses_static_allowlist(
    monkeypatch, redis_available
):
    monkeypatch.setenv("SUPREMEAI_ENV", "production")
    monkeypatch.setenv("ALLOWED_TAKEOVER_TOKENS", "tok_prod_static")
    fake_redis = AsyncMock() if redis_available else None
    if fake_redis is not None:
        fake_redis.get.return_value = None

    with patch.object(
        session_takeover, "_redis_client", AsyncMock(return_value=fake_redis)
    ):
        assert (
            await session_takeover.verify_takeover_token("tok_prod_static", "bs_prod")
            is False
        )

    if fake_redis is not None:
        fake_redis.set.assert_not_awaited()


@pytest.mark.asyncio
async def test_development_allowlist_remains_available_only_in_dev_test(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_ENV", "test")
    monkeypatch.setenv("ALLOWED_TAKEOVER_TOKENS", "tok_test_static")
    with patch.object(session_takeover, "_redis_client", AsyncMock(return_value=None)):
        assert (
            await session_takeover.verify_takeover_token("tok_test_static", "bs_test")
            is True
        )

    monkeypatch.setenv("SUPREMEAI_ENV", "staging")
    with patch.object(session_takeover, "_redis_client", AsyncMock(return_value=None)):
        result = await session_takeover.verify_takeover_token(
            "tok_test_static", "bs_staging"
        )
    assert result is False

    monkeypatch.setenv("SUPREMEAI_ENV", "test")
    monkeypatch.setenv("ENV", "production")
    with patch.object(session_takeover, "_redis_client", AsyncMock(return_value=None)):
        result = await session_takeover.verify_takeover_token(
            "tok_test_static", "bs_prod_env"
        )
    assert result is False


@pytest.mark.asyncio
async def test_verify_takeover_token_session_mismatch_is_not_consumed(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_ENV", "test")
    monkeypatch.setenv("ALLOWED_TAKEOVER_TOKENS", "tok_bound")
    fake_redis = AsyncMock()
    fake_redis.get.return_value = json.dumps({"session_id": "bs_owner"})

    with patch.object(
        session_takeover, "_redis_client", AsyncMock(return_value=fake_redis)
    ):
        result = await session_takeover.verify_takeover_token("tok_bound", "bs_other")

    assert result is False
    fake_redis.set.assert_not_awaited()
    fake_redis.delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_release_takeover_revokes_only_target_session():
    class InMemoryRedis:
        def __init__(self):
            self.records = {
                "takeover_token:tok_a1": json.dumps({"session_id": "bs_a"}),
                "takeover_token:tok_a2": json.dumps({"session_id": "bs_a"}),
                "takeover_token:tok_b1": json.dumps({"session_id": "bs_b"}),
            }

        def scan_iter(self, *, match):
            assert match == "takeover_token:*"

            async def keys():
                for key in list(self.records):
                    yield key

            return keys()

        async def get(self, key):
            return self.records.get(key)

        async def delete(self, key):
            return int(self.records.pop(key, None) is not None)

    fake_redis = InMemoryRedis()
    request = SimpleNamespace(state=SimpleNamespace(user={"role": "admin"}))
    with patch.object(
        session_takeover, "_redis_client", AsyncMock(return_value=fake_redis)
    ):
        result = await session_takeover.release_takeover("bs_a", request)

    assert result == {"status": "released", "session_id": "bs_a"}
    assert set(fake_redis.records) == {"takeover_token:tok_b1"}


@pytest.mark.asyncio
async def test_release_takeover_fails_closed_without_shared_store():
    request = SimpleNamespace(state=SimpleNamespace(user={"role": "admin"}))
    with (
        patch.object(session_takeover, "_redis_client", AsyncMock(return_value=None)),
        pytest.raises(HTTPException) as error,
    ):
        await session_takeover.release_takeover("bs_revoke", request)
    assert error.value.status_code == 503


# ── #2253 regression: page resolution via the canonical session manager ─────
# পুরনো কোড PlaywrightBrowserAgent.get_or_create_session() ডাকত — যে method
# ওই class-এ কখনোই ছিল না; প্রতিটা takeover auth-এর ঠিক পরেই AttributeError-এ
# মারা যেত। এই টেস্টগুলো নতুন canonical wiring প্রমাণ করে।


@pytest.mark.asyncio
async def test_get_for_admin_resolves_session_without_owner_check():
    """get_for_admin bypasses the owner check — HITL admin is not the owner."""
    from core.browser_session_manager import BrowserSession, BrowserSessionManager

    mgr = BrowserSessionManager(max_sessions=2, idle_timeout_seconds=60)
    fake_session = BrowserSession(
        id="bs_test",
        owner_id="agent-owner",
        context=object(),
        page=object(),
        created_at=0.0,
        last_used_at=0.0,
    )
    mgr._sessions["bs_test"] = fake_session

    resolved = await mgr.get_for_admin("bs_test")
    assert resolved is fake_session
    # last_used_at refreshed so the idle-reaper cannot kill a live takeover
    assert resolved.last_used_at > 0.0


@pytest.mark.asyncio
async def test_get_for_admin_missing_session_raises_keyerror():
    from core.browser_session_manager import BrowserSessionManager

    mgr = BrowserSessionManager(max_sessions=2, idle_timeout_seconds=60)
    with pytest.raises(KeyError):
        await mgr.get_for_admin("bs_missing")


def test_takeover_websocket_resolves_page_via_canonical_manager(monkeypatch):
    """End-to-end WS regression: auth → canonical page resolution → input ack.

    Pre-fix behavior: AttributeError at agent.get_or_create_session() right
    after auth — the socket dies and no input_ack ever arrives. This test
    fails on the old code and passes on the fixed wiring.
    """
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    monkeypatch.setenv("SUPREMEAI_ENV", "production")
    fake_redis = AsyncMock()
    fake_redis.get.return_value = json.dumps({"session_id": "bs_live"})
    fake_redis.set.return_value = True
    fake_redis.delete.return_value = 1
    monkeypatch.setattr(
        session_takeover, "_redis_client", AsyncMock(return_value=fake_redis)
    )

    fake_page = MagicMock()
    fake_session = SimpleNamespace(page=fake_page)
    monkeypatch.setattr(
        "core.browser_session_manager.session_manager",
        SimpleNamespace(get_for_admin=AsyncMock(return_value=fake_session)),
    )
    # ScreencastStreamer CDP internals are out of scope: stub the stream loop.
    monkeypatch.setattr(
        session_takeover.ScreencastStreamer, "start_stream", AsyncMock()
    )
    monkeypatch.setattr(session_takeover.ScreencastStreamer, "stop_stream", AsyncMock())
    monkeypatch.setattr(
        session_takeover.ScreencastStreamer,
        "handle_input",
        AsyncMock(return_value={"status": "ok"}),
    )

    app = FastAPI()
    app.include_router(session_takeover.router)

    with (
        TestClient(app) as client,
        client.websocket_connect("/ws/session/bs_live/takeover") as ws,
    ):
        ws.send_json({"type": "auth", "token": "tok_ws_regression"})
        ws.send_json({"action": "click", "data": {"selector": "#btn"}})
        ack = ws.receive_json()
        assert ack["channel"] == "input_ack"
        assert ack["action"] == "click"
        assert ack["result"]["status"] == "ok"
