"""#580 slice 1 — Telegram account linking contract tests.

* Login Widget verify: HMAC-SHA256(SHA256(bot_token)) scheme, freshness,
  tamper/missing-field fail-closed (pure — no I/O).
* /link code: single-use Redis consumption + TTL (fakeredis).
* app_metadata write: read-merge-write (role সহ বাকি metadata অক্ষত) — mocked admin.
* Bot /link command: dispatch, success/denial/unavailable messages (mocked send).
"""

from __future__ import annotations

import hashlib
import hmac
import time

import pytest
from core.cache.redis_manager import redis_manager
from core.tools.social.telegram_bot import linking as link_svc
from core.tools.social.telegram_bot.handler import TelegramBotHandler

BOT_TOKEN = "123456789:TEST-TOKEN-for-widget-hmac-abcDEF"

def _sign_widget(payload: dict, bot_token: str = BOT_TOKEN) -> str:
    """Telegram Login Widget spec: key = SHA256(bot_token)."""
    check = link_svc.build_widget_data_check_string(payload)
    secret = hashlib.sha256(bot_token.encode("utf-8")).digest()
    return hmac.new(secret, check.encode("utf-8"), hashlib.sha256).hexdigest()

def _valid_payload(**overrides) -> dict:
    payload = {
        "id": 987654321,
        "first_name": "Rafi",
        "username": "rafi_bd",
        "auth_date": int(time.time()),
    }
    payload.update(overrides)
    payload["hash"] = _sign_widget(payload)
    return payload

# ── Login Widget verify (pure) ─────────────────────────────────────────────

def test_widget_valid_payload_accepted():
    payload = _valid_payload()
    identity = link_svc.verify_login_widget(payload, BOT_TOKEN)
    assert identity is not None
    assert identity["telegram_user_id"] == "987654321"
    assert identity["first_name"] == "Rafi"
    assert identity["username"] == "rafi_bd"

def test_widget_data_check_string_sorted_and_hash_excluded():
    check = link_svc.build_widget_data_check_string(
        {"username": "u", "id": 5, "hash": "deadbeef", "first_name": "F", "auth_date": 1}
    )
    assert check == "auth_date=1\nfirst_name=F\nid=5\nusername=u"
    assert "hash" not in check

def test_widget_expired_auth_date_rejected():
    payload = _valid_payload(auth_date=int(time.time()) - link_svc.WIDGET_MAX_AGE_S - 10)
    assert link_svc.verify_login_widget(payload, BOT_TOKEN) is None

def test_widget_future_auth_date_rejected():
    payload = _valid_payload(auth_date=int(time.time()) + link_svc.WIDGET_CLOCK_SKEW_S + 30)
    assert link_svc.verify_login_widget(payload, BOT_TOKEN) is None

def test_widget_tampered_first_name_rejected():
    payload = _valid_payload()
    payload["first_name"] = "Attacker"
    assert link_svc.verify_login_widget(payload, BOT_TOKEN) is None

def test_widget_missing_required_fields_rejected():
    for missing in ("id", "first_name", "auth_date", "hash"):
        payload = _valid_payload()
        del payload[missing]
        assert link_svc.verify_login_widget(payload, BOT_TOKEN) is None

def test_widget_wrong_bot_token_rejected():
    payload = _valid_payload()
    assert link_svc.verify_login_widget(payload, "999999:OTHER-TOKEN") is None

def test_widget_empty_token_or_garbage_rejected():
    assert link_svc.verify_login_widget(_valid_payload(), "") is None
    assert link_svc.verify_login_widget("not-a-dict", BOT_TOKEN) is None
    assert link_svc.verify_login_widget({"auth_date": "x"}, BOT_TOKEN) is None

# ── /link code store (fakeredis) ───────────────────────────────────────────

class _MemRedis:
    def __init__(self):
        self._data: dict[str, tuple[str, int]] = {}
    async def set(self, k: str, v: str, ex: int = 0):
        self._data[k] = (v, ex)
    async def getdel(self, k: str):
        item = self._data.pop(k, None)
        return item[0] if item else None
    async def ttl(self, k: str) -> int:
        return self._data[k][1] if k in self._data else -2

@pytest.fixture
def fake_redis(monkeypatch):
    redis = _MemRedis()
    monkeypatch.setattr(redis_manager, "_client", redis)
    monkeypatch.setattr(redis_manager, "_initialized", True)
    return redis

@pytest.mark.asyncio
async def test_mint_then_consume_single_use(fake_redis):
    code = await link_svc.mint_link_code("user-abc")
    assert len(code) == link_svc.LINK_CODE_LEN
    assert all(c not in "0O1I" for c in code)
    assert await link_svc.consume_link_code(code) == "user-abc"
    # দ্বিতীয়বার খরচ যায় না — single-use।
    assert await link_svc.consume_link_code(code) is None

@pytest.mark.asyncio
async def test_consume_unknown_or_mangled_code(fake_redis):
    assert await link_svc.consume_link_code("NOPE9999") is None
    code = await link_svc.mint_link_code("user-abc")
    # কেস-ইনসেনসিটিভ normalize (বট lowercase পাঠালেও কাজ করবে)।
    assert await link_svc.consume_link_code(code.lower()) == "user-abc"

@pytest.mark.asyncio
async def test_link_code_has_ttl(fake_redis):
    code = await link_svc.mint_link_code("user-abc")
    ttl = await fake_redis.ttl(f"{link_svc._LINK_CODE_PREFIX}{code}")
    assert 0 < ttl <= link_svc.LINK_CODE_TTL_S

@pytest.mark.asyncio
async def test_mint_fails_closed_without_redis(monkeypatch):
    monkeypatch.setattr(redis_manager, "_client", None)
    with pytest.raises(link_svc.LinkingUnavailable):
        await link_svc.mint_link_code("user-abc")

# ── app_metadata read-merge-write (mocked supabase admin) ──────────────────

class _FakeUser:
    def __init__(self, app_metadata):
        self.app_metadata = app_metadata

class _FakeRes:
    def __init__(self, app_metadata):
        self.user = _FakeUser(app_metadata)

class _FakeAdmin:
    def __init__(self, app_metadata):
        self.app_metadata = app_metadata
        self.updates = []

    def get_user_by_id(self, uid):
        return _FakeRes(self.app_metadata)

    def update_user_by_id(self, uid, attributes):
        self.updates.append((uid, attributes))
        self.app_metadata = attributes["app_metadata"]
        return _FakeRes(self.app_metadata)

@pytest.fixture
def fake_admin(monkeypatch):
    admin = _FakeAdmin({"role": "admin", "tier": "pro"})
    monkeypatch.setattr(
        link_svc, "_admin_auth_or_raise", lambda: admin, raising=False
    )
    # _admin_auth_or_raise হলো module-level function — patch directly:
    monkeypatch.setattr(link_svc, "_admin_auth_or_raise", lambda: admin)
    return admin

@pytest.mark.asyncio
async def test_write_link_merges_and_preserves_existing_metadata(fake_admin):
    record = await link_svc.write_link(
        "user-abc",
        {"telegram_user_id": "987654321", "first_name": "Rafi", "via": "link_code"},
    )
    assert record["telegram_user_id"] == "987654321"
    assert fake_admin.app_metadata["role"] == "admin", "role উধাও হওয়া উচিত নয়"
    assert fake_admin.app_metadata["tier"] == "pro"
    assert fake_admin.app_metadata["telegram"]["telegram_user_id"] == "987654321"
    assert fake_admin.app_metadata["telegram"]["link_via"] == "link_code"

@pytest.mark.asyncio
async def test_read_link_returns_none_when_unlinked(fake_admin):
    assert await link_svc.read_link("user-abc") is None

@pytest.mark.asyncio
async def test_read_link_returns_record_after_write(fake_admin):
    await link_svc.write_link(
        "user-abc", {"telegram_user_id": "42", "first_name": "X", "via": "login_widget"}
    )
    tg = await link_svc.read_link("user-abc")
    assert tg is not None and tg["telegram_user_id"] == "42"

@pytest.mark.asyncio
async def test_clear_link_removes_only_telegram_key(fake_admin):
    await link_svc.write_link("user-abc", {"telegram_user_id": "42", "via": "link_code"})
    assert await link_svc.clear_link("user-abc") is True
    assert "telegram" not in fake_admin.app_metadata
    assert fake_admin.app_metadata["role"] == "admin"
    # আগে থেকে লিংক না থাকলে False।
    assert await link_svc.clear_link("user-abc") is False

# ── bot /link command dispatch ─────────────────────────────────────────────

def _link_update(text: str) -> dict:
    return {
        "message": {
            "chat": {"id": 555},
            "from": {
                "id": 987654321,
                "first_name": "Rafi",
                "username": "rafi_bd",
            },
            "text": text,
        }
    }

@pytest.fixture
def bot(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_CHAT_ID", "7804133572")
    handler = TelegramBotHandler()
    handler.bot_token = BOT_TOKEN
    sent: list[tuple] = []

    async def _send(chat_id, text, parse_mode=None, reply_markup=None):
        sent.append((chat_id, text))
        return True

    handler.send_message = _send  # type: ignore[method-assign]
    handler.sent = sent  # type: ignore[attr-defined]
    return handler

@pytest.mark.asyncio
async def test_link_command_without_code_shows_usage(bot):
    await bot.handle_update(_link_update("/link"))
    assert len(bot.sent) == 1
    assert "Usage" in bot.sent[0][1]

@pytest.mark.asyncio
async def test_link_command_invalid_code_rejected(bot, monkeypatch):
    async def _consume(code):
        return None

    monkeypatch.setattr(link_svc, "consume_link_code", _consume)
    await bot.handle_update(_link_update("/link BADCODE9"))
    assert len(bot.sent) == 1
    assert "Invalid or expired" in bot.sent[0][1]

@pytest.mark.asyncio
async def test_link_command_success_writes_identity(bot, monkeypatch):
    calls = {}

    async def _consume(code):
        # dispatcher শুধু command-token lowercase করে; code যেমন আসে তেমনই —
        # বাস্তব consume_link_code নিজে upper-normalize করে (নিচের TTL test)।
        assert code == "goodcode9"
        return "user-abc"

    async def _write(user_id, identity):
        calls["user_id"] = user_id
        calls["identity"] = identity
        return {"telegram_user_id": identity["telegram_user_id"]}

    monkeypatch.setattr(link_svc, "consume_link_code", _consume)
    monkeypatch.setattr(link_svc, "write_link", _write)
    await bot.handle_update(_link_update("/link goodcode9"))
    assert calls["user_id"] == "user-abc"
    assert calls["identity"]["telegram_user_id"] == "987654321" and calls["identity"]["chat_id"] == 555
    assert calls["identity"]["via"] == "link_code" and calls["identity"]["username"] == "rafi_bd"
    assert len(bot.sent) == 1 and "Linked" in bot.sent[0][1]

@pytest.mark.asyncio
async def test_link_command_storage_down_is_honest(bot, monkeypatch):
    async def _consume(code):
        raise link_svc.LinkingUnavailable("redis down")
    monkeypatch.setattr(link_svc, "consume_link_code", _consume)
    await bot.handle_update(_link_update("/link GOODCODE9"))
    assert len(bot.sent) == 1 and "unavailable" in bot.sent[0][1].lower()

@pytest.mark.asyncio
async def test_link_command_write_failure_is_honest(bot, monkeypatch):
    async def _consume(code):
        return "user-abc"
    async def _write(user_id, identity):
        raise RuntimeError("supabase 500")
    monkeypatch.setattr(link_svc, "consume_link_code", _consume)
    monkeypatch.setattr(link_svc, "write_link", _write)
    await bot.handle_update(_link_update("/link GOODCODE9"))
    assert len(bot.sent) == 1 and "failed" in bot.sent[0][1].lower() and "✅" not in bot.sent[0][1]
