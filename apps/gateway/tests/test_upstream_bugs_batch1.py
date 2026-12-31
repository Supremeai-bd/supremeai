"""supremeai-blood UPSTREAM_BUGS ব্যাচ-১-এর রিগ্রেশন-টেস্ট (#3223)।

বাংলা: প্রতিটি টেস্ট ঠিক সেই বাগটা পিন করে যা supremeai-blood-এর অডিটে ধরা
পড়েছিল এবং বর্তমান main-এ লাইভ পুনরুৎপাদন করা হয়েছিল — টেস্ট ম্যানিপুলেশন
নয়, চুক্তি-স্থিরীকরণ। সবই অফলাইন (নেটওয়ার্ক/DB নেই)।
"""
from __future__ import annotations

import asyncio
import threading
import time
import types

import pytest

from gateway.service.auth_rate_limit import check_login_attempt, reset_rate_limits
from gateway.service.cache import MultiTierResponseCache
from gateway.service.image_cache import cache_key as image_cache_key
from gateway.service.keygen import get_signing_secret
from gateway.service.logging_ring import RingBufferLogHandler
from gateway.service.ttl_cache import cache_put
from gateway.service.tool_schema_gate import validate_tool_arguments


# ── UB-109: বৈধ boolean টুল-আর্গুমেন্ট — TypeError নয় ────────────────────────


class TestUB109BooleanToolArgument:
    def test_valid_boolean_argument_is_accepted(self):
        # বাংলা: আগে len(True) → TypeError: object of type 'bool' has no len() —
        # প্রতিটি বৈধ boolean আর্গুমেন্টেই গেট ক্র্যাশ করত।
        schema = {"type": "object", "properties": {"verbose": {"type": "boolean"}}}
        assert validate_tool_arguments(schema, {"verbose": True}) is None
        assert validate_tool_arguments(schema, {"verbose": False}) is None

    def test_wrong_type_for_boolean_still_rejected(self):
        schema = {"type": "object", "properties": {"verbose": {"type": "boolean"}}}
        assert "boolean" in validate_tool_arguments(schema, {"verbose": "yes"})
        assert "boolean" in validate_tool_arguments(schema, {"verbose": 1})


# ── UB-122: ক্লায়েন্ট বডির _tool_iteration — অনুমতি-বাইপাস নয় ────────────────


class TestUB122ClientToolIterationStrippedAtIngress:
    @staticmethod
    def _request(body: dict) -> types.SimpleNamespace:
        async def _json():
            return body

        return types.SimpleNamespace(json=_json)

    def test_client_sent_flag_is_stripped(self, monkeypatch):
        from gateway.service import openai_parity_routes as opr

        logged: list[str] = []

        class _FakeLogger:
            def warning(self, msg, *a):
                logged.append(msg)

        monkeypatch.setattr(opr, "logger", _FakeLogger())
        body = asyncio.run(opr._read_json_body(self._request({"_tool_iteration": True, "model": "m"})))
        assert "_tool_iteration" not in body
        assert body["model"] == "m"
        assert any("_tool_iteration" in m for m in logged)

    def test_clean_body_passes_untouched(self, monkeypatch):
        from gateway.service import openai_parity_routes as opr

        body = asyncio.run(opr._read_json_body(self._request({"model": "m", "stream": False})))
        assert body == {"model": "m", "stream": False}


# ── UB-124: রেসপন্স-ক্যাশ নিরাপত্তা-চুক্তি ────────────────────────────────


class TestUB124CacheabilityContract:
    def test_string_temperature_is_not_cacheable_without_crash(self):
        # বাংলা: আগে float("zero") → ValueError (500)।
        assert MultiTierResponseCache.is_cacheable({"temperature": "zero"}) is False

    def test_bool_temperature_is_not_cacheable(self):
        # বাংলা: আগে float(False) == 0.0 হয়ে মিথ্যা-ক্যাশেবল হত।
        assert MultiTierResponseCache.is_cacheable({"temperature": False}) is False

    def test_standard_capitalized_cache_control_no_store_is_honored(self):
        # বাংলা: আগে কেবল lowercase "cache-control" কী দেখত — স্ট্যান্ডার্ড
        # "Cache-Control: no-store" উপেক্ষিত → সংবেদনশীল উত্তর ক্যাশ হত।
        assert MultiTierResponseCache.is_cacheable(
            {}, headers={"Cache-Control": "no-store"}
        ) is False
        assert MultiTierResponseCache.is_cacheable(
            {}, headers={"cache-control": "no-store"}
        ) is False

    def test_zero_temperature_without_restrictive_headers_is_cacheable(self):
        assert MultiTierResponseCache.is_cacheable({"temperature": 0}) is True


# ── UB-120: সাইনিং-সিক্রেট হোয়াইটস্পেস-ছায়া ───────────────────────────────


class TestUB120SigningSecretWhitespace:
    def test_whitespace_jwt_secret_falls_through_to_next_source(self, monkeypatch):
        monkeypatch.setenv("SUPREMEAI_MASTER_KEY", "")
        monkeypatch.setenv("API_KEY_SIGNING_SECRET", "real-secret")
        monkeypatch.setenv("JWT_SECRET", "   ")
        assert get_signing_secret() == "real-secret"

    def test_all_whitespace_sources_fail_closed(self, monkeypatch):
        monkeypatch.setenv("SUPREMEAI_MASTER_KEY", "  ")
        monkeypatch.setenv("API_KEY_SIGNING_SECRET", "")
        monkeypatch.setenv("JWT_SECRET", "\t\n")
        with pytest.raises(RuntimeError):
            get_signing_secret()


# ── UB-125: ttl_cache + image_cache কী-চুক্তি ─────────────────────────────


class TestUB125CachePrimitives:
    def test_cache_put_with_nonpositive_max_entries_does_not_crash(self):
        store: dict = {}
        cache_put(store, threading.Lock(), 0, "k", "v")
        assert store["k"][1] == "v"

    def test_updating_existing_key_does_not_evict_oldest(self):
        # বাংলা: ক্ষমতা পূর্ণ থাকলেও বিদ্যমান কী আপডেট করলে অন্য পুরোনো কী ইভিক্ট হত না।
        store = {"a": (1.0, "A"), "b": (2.0, "B")}
        cache_put(store, threading.Lock(), 2, "a", "A2")
        assert set(store) == {"a", "b"} and store["a"][1] == "A2"

    def test_image_cache_key_delimiter_collision_is_gone(self):
        assert image_cache_key("2|x", "a", 1) != image_cache_key("x", "a|1", 2)
        assert image_cache_key("2|x", "a", 1) == image_cache_key("2|x", "a", 1)


# ── UB-127: get_logs-এর শূন্য-সিম্যান্টিক্স ────────────────────────────────


class TestUB127RingBufferLimit:
    def _handler_with(self, n: int) -> RingBufferLogHandler:
        import logging as _logging

        h = RingBufferLogHandler(maxlen=10)
        for i in range(n):
            rec = _logging.LogRecord("t", _logging.INFO, "p", 1, f"m{i}", None, None)
            h.emit(rec)
        return h

    def test_limit_zero_returns_empty_not_everything(self):
        h = self._handler_with(3)
        assert h.get_logs(limit=0) == []

    def test_negative_limit_returns_empty(self):
        h = self._handler_with(3)
        assert h.get_logs(limit=-1) == []

    def test_positive_limit_still_tails(self):
        h = self._handler_with(3)
        logs = h.get_logs(limit=2)
        assert len(logs) == 2


# ── UB-115: লগইন-রেট-লিমিট বাকেট-চুক্তি ──────────────────────────────────


class TestUB115LoginRateLimitBuckets:
    def setup_method(self):
        reset_rate_limits()
        # বাংলা: ছোট, নির্দিষ্ট উইন্ডো — টেস্টে time-monkeypatch ছাড়াই দ্রুত।
        import os
        os.environ["LOGIN_RATE_WINDOW_SECONDS"] = "60"
        os.environ["LOGIN_RATE_MAX_PER_IP"] = "2"
        os.environ["LOGIN_RATE_MAX_PER_EMAIL"] = "2"

    def teardown_method(self):
        import os
        for k in ("LOGIN_RATE_WINDOW_SECONDS", "LOGIN_RATE_MAX_PER_IP", "LOGIN_RATE_MAX_PER_EMAIL"):
            os.environ.pop(k, None)
        reset_rate_limits()

    def test_ip_blocked_attacker_does_not_burn_victim_email_bucket(self):
        # বাংলা: IP-বাকেট শেষ — এখন ভিন্ন ইউজারের ইমেইলে আসা বৈধ লগইন আগ্রহী বাকেট খরচ করবে না।
        for _ in range(2):
            check_login_attempt("9.9.9.9", "attacker@ex.com")
        allowed, _ = check_login_attempt("9.9.9.9", "victim@ex.com")
        assert allowed is False
        # এখনো victim-এর email-bucket অক্ষত — ভিন্ন IP থেকে সে লগইন করতে পারবে।
        allowed, _ = check_login_attempt("1.1.1.1", "victim@ex.com")
        assert allowed is True

    def test_boundary_expired_entry_no_longer_blocks(self):
        # বাংলা: ঠিক window_s পুরোনো এন্ট্রি মেয়াদোত্তীর্ণ — সীমানা-ব্লক নয়।
        import gateway.service.auth_rate_limit as arl

        now = time.time()
        arl._hits["ip:boundary"] = __import__("collections").deque([now - 60.0])
        allowed, retry = arl.check_login_attempt("boundary", "b@ex.com")
        assert allowed is True
