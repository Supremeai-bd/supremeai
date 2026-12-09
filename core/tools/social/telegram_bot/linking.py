"""Telegram account linking — issue #580 slice 1 (Login Widget + /link <code>).

দুইটি linking পথ, দুটোতেই দুই পক্ষের proof মিলে:

* **Login Widget** (ওয়েব): ইউজার আগে থেকেই SupremeAI-তে লগইন থাকে (JWT proof)
  এবং Telegram-এর signed widget payload পাঠায় — সার্ভার HMAC-SHA256 verify
  করে যে এই tg identity-টা প্রমাণিত। দুটোই মিললে app_metadata-তে link বসে।
* **/link <code>** (বট): ওয়েব (JWT) এক-কালীন code ছাড়ে, বট code consume
  করে message.from.id দিয়ে tg identity নেয় — code = ওয়েব-সেশন proof,
  বার্তা = tg-identity proof।

নিরাপত্তা নীতি:
* link লেখা হয় **app_metadata**-তে (শুধু service-role লিখতে পারে;
  user_metadata ব্যবহারকারী নিজেই বদলাতে পারে — তাই নয়)।
* code Redis-এ single-use + TTL; consume হলে মুছে যায়।
* widget hash fail-closed: প্রয়োজনীয় ফিল্ড নেই / stale / future /
  hash মিলে না → কোনোটিই accept হয় না।
* Redis/Supabase admin অনুপলব্ধ হলে honest error (নীরব fallback নয়)।
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import secrets
import string
import time
from typing import Any

from core.monitoring.logging_config import logger

# ── চুক্তি-সংক্রান্ত constants ─────────────────────────────────────────────
LINK_CODE_TTL_S = 600
LINK_CODE_LEN = 8
WIDGET_MAX_AGE_S = 300
WIDGET_CLOCK_SKEW_S = 5
TELEGRAM_META_KEY = "telegram"

_LINK_CODE_PREFIX = "telegram:link:code:"
# অস্পষ্ট অক্ষর (0/O, 1/I) বাদ — code কপি-করে টাইপ করা সহজ হয়।
_LINK_CODE_ALPHABET = "".join(
    c for c in (string.ascii_uppercase + string.digits) if c not in "0O1I"
)

# Telegram Login Widget-এর প্রেরিত ফিল্ডসমূহ (hash বাদ)। check-string এই
# whitelist থেকেই বানানো হয় — ফ্রন্টএন্ড অতিরিক্ত ফিল্ড পাঠালেও valid hash
# ভাঙবে না, আর attacker নতুন ফিল্ড যোগ করলে hash মিলবে না।
_WIDGET_FIELDS = ("auth_date", "first_name", "id", "last_name", "photo_url", "username")


class LinkingUnavailable(RuntimeError):
    """Redis/Supabase admin নেই — নীরবে কাজ নয়, সৎ error।"""


# ── pure: code + widget crypto (কোনো I/O নেই) ─────────────────────────────

def generate_link_code() -> str:
    """এক-কালীন, মানুষে টাইপ-করার মতো ৮-অক্ষরের code।"""
    return "".join(secrets.choice(_LINK_CODE_ALPHABET) for _ in range(LINK_CODE_LEN))


def build_widget_data_check_string(fields: dict[str, Any]) -> str:
    """Telegram spec: hash বাদে প্রেরিত ফিল্ডগুলো ``k=v`` লাইনে, ক্রমানুসারে।"""
    items = [
        (key, str(fields[key]))
        for key in _WIDGET_FIELDS
        if key in fields and fields[key] is not None and fields[key] != ""
    ]
    items.sort(key=lambda kv: kv[0])
    return "\n".join(f"{key}={value}" for key, value in items)


def verify_login_widget(
    payload: dict[str, Any], bot_token: str, now: float | None = None
) -> dict[str, Any] | None:
    """Telegram Login Widget payload যাচাই — fail-closed।

    যাচাই হলে প্রমাণিত tg identity dict, নাহলে ``None``। কোনো exception
    বাইরে যায় না (সব ব্যর্থতা ``None``)।
    """
    try:
        if not bot_token or not isinstance(payload, dict):
            return None
        for required in ("id", "first_name", "auth_date", "hash"):
            if payload.get(required) in (None, ""):
                return None
        auth_date = int(payload["auth_date"])  # type: ignore[arg-type]
        now_s = time.time() if now is None else now
        age = now_s - float(auth_date)
        # পুরনো (expire) বা ভবিষ্যৎ (ঘড়ি-skew ছাড়া) — দুটোই প্রত্যাখ্যাত।
        if age > WIDGET_MAX_AGE_S or age < -WIDGET_CLOCK_SKEW_S:
            return None
        check_string = build_widget_data_check_string(payload)
        # Login Widget scheme: SHA256(bot_token) হলো HMAC key
        # (WebApp initData-এর "WebAppData" key scheme নয় — সেটা অন্য পথ)。
        secret = hashlib.sha256(bot_token.encode("utf-8")).digest()
        expected = hmac.new(
            secret, check_string.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(expected, str(payload["hash"])):
            return None
        return {
            "telegram_user_id": str(payload["id"]),
            "first_name": str(payload["first_name"]),
            "last_name": str(payload.get("last_name") or "") or None,
            "username": str(payload.get("username") or "") or None,
            "auth_date": auth_date,
        }
    except Exception as exc:  # noqa: BLE001 — fail-closed verify
        logger.warning(f"[telegram_link] widget verify failed: {type(exc).__name__}")
        return None


# ── storage: link code (Redis, single-use) ─────────────────────────────────

def _redis_client_or_raise() -> Any:
    from core.cache.redis_manager import redis_manager

    client = getattr(redis_manager, "client", None)
    if client is None:
        raise LinkingUnavailable(
            "Redis is not available — Telegram link codes cannot be issued."
        )
    return client


async def mint_link_code(user_id: str) -> str:
    """JWT-subject-এর জন্য single-use code (TTL ``LINK_CODE_TTL_S``)।"""
    client = _redis_client_or_raise()
    code = generate_link_code()
    await client.set(f"{_LINK_CODE_PREFIX}{code}", str(user_id), ex=LINK_CODE_TTL_S)
    return code


async def consume_link_code(code: str) -> str | None:
    """Code খরচ করে user_id দেয় — দ্বিতীয়বার/অজানা code → ``None``।"""
    client = _redis_client_or_raise()
    key = f"{_LINK_CODE_PREFIX}{(code or '').strip().upper()}"
    getdel = getattr(client, "getdel", None)
    if callable(getdel):
        raw = await getdel(key)
    else:
        raw = await client.get(key)
        if raw is not None:
            await client.delete(key)
    if raw is None:
        return None
    if isinstance(raw, (bytes, bytearray)):
        return raw.decode("utf-8")
    return str(raw)


# ── storage: link record (Supabase auth app_metadata, service-role only) ───

def _admin_auth_or_raise() -> Any:
    from core.database.supabase_client import db

    if not db.client:
        raise LinkingUnavailable(
            "Supabase client is not initialized — Telegram linking unavailable."
        )
    return db.client.auth.admin


def _telegram_from_metadata(app_metadata: Any) -> dict[str, Any] | None:
    if not isinstance(app_metadata, dict):
        return None
    tg = app_metadata.get(TELEGRAM_META_KEY)
    if isinstance(tg, dict) and tg.get("telegram_user_id"):
        return tg
    return None


async def read_link(user_id: str) -> dict[str, Any] | None:
    """লিংক থাকলে telegram dict, নাহলে ``None`` (admin read fail → ``None``)।"""
    admin = _admin_auth_or_raise()
    try:
        res = await asyncio.to_thread(admin.get_user_by_id, str(user_id))
    except Exception as exc:  # noqa: BLE001 — honest log, no fake link
        logger.warning(f"[telegram_link] read failed: {type(exc).__name__}: {exc}")
        return None
    user = getattr(res, "user", None)
    return _telegram_from_metadata(getattr(user, "app_metadata", None))


async def write_link(user_id: str, identity: dict[str, Any]) -> dict[str, Any]:
    """app_metadata-তে link লেখে (read-merge-write — বিদ্যমান metadata অক্ষত)।

    GoTrue admin update app_metadata পুরোটা REPLACE করে, তাই আগে পড়ে merge
    করা বাধ্যতামূলক — না হলে role সহ বাকি metadata উধাও হয়ে যায়।
    """
    admin = _admin_auth_or_raise()
    record = {
        "telegram_user_id": str(identity["telegram_user_id"]),
        "first_name": identity.get("first_name"),
        "last_name": identity.get("last_name"),
        "username": identity.get("username"),
        "chat_id": identity.get("chat_id"),
        "linked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "link_via": identity.get("via", "unknown"),
    }
    res = await asyncio.to_thread(admin.get_user_by_id, str(user_id))
    user = getattr(res, "user", None)
    current = dict(getattr(user, "app_metadata", None) or {})
    current[TELEGRAM_META_KEY] = record
    await asyncio.to_thread(
        admin.update_user_by_id, str(user_id), {"app_metadata": current}
    )
    logger.info(
        f"[telegram_link] linked telegram_user_id={record['telegram_user_id']} "
        f"via={record['link_via']} for user={user_id}"
    )
    return record


async def clear_link(user_id: str) -> bool:
    """লিংক থাকলে সরায়; থাকলেও admin write ব্যর্থ হলে ``False``।"""
    admin = _admin_auth_or_raise()
    res = await asyncio.to_thread(admin.get_user_by_id, str(user_id))
    user = getattr(res, "user", None)
    current = dict(getattr(user, "app_metadata", None) or {})
    if TELEGRAM_META_KEY not in current:
        return False
    current.pop(TELEGRAM_META_KEY, None)
    await asyncio.to_thread(
        admin.update_user_by_id, str(user_id), {"app_metadata": current}
    )
    logger.info(f"[telegram_link] unlinked user={user_id}")
    return True
