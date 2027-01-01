"""gemini_cookie_vault.py — Infisical decode / প্রায়োরিটি-চেইন / fail-soft unit test (#2708 Finding 6)।

কভারেজ:
- `_parse_infisical_cookie_value`: decode ব্রাঞ্চগুলো (gzip+b64, plain b64, JSON mapping,
  JSON cookies-list, cookie-jar string) + `1PSID→__Secure-1PSID` normalization +
  অজানা-নাম passthrough
- `get_cookies`: প্রায়োরিটি-চেইন (fresh Infisical cache → cached → env → local vault)
  + corrupt vault fail-soft
- `get_proxy`: direct-env / no-key / round-robin / webshare fetch (mock httpx — নেটওয়ার্ক নেই)

নিরাপত্তা: HOME সবসময় tmp_path-এ isolate — আসল `~/.supremeai_vault` কখনো ছোঁয় না।
"""

from __future__ import annotations

import asyncio
import base64
import gzip
import json
import time

import pytest
from cryptography.fernet import Fernet

import gemini_cookie_vault as gcv
from gemini_cookie_vault import GeminiCookieVaultMixin


class _Host(GeminiCookieVaultMixin):
    """বাংলা মন্তব্য: mixin-এর প্রয়োজনীয় state বহনকারী ন্যূনতম host —
    GeminiCookieEngine.__init__-এর সংশ্লিষ্ট অংশের প্রতিলিপি।"""

    def __init__(self):
        self._cookies: dict = {}
        self._infisical_cookies: dict = {}
        self._infisical_expiry: float = 0.0
        self._infisical_ttl: float = 3600.0
        self._proxy_list: list = []
        self._proxy_expiry: float = 0.0
        self._proxy_idx: int = 0


_GEMINI_ENV_KEYS = (
    "SUPREMEAI_GEMINI_1PSID",
    "SUPREMEAI_GEMINI_3PSID",
    "SUPREMEAI_GEMINI_SID",
    "SUPREMEAI_GEMINI_1PSIDTS",
    "SUPREMEAI_GEMINI_3PSIDTS",
    "SUPREMEAI_GEMINI_1PSIDCC",
    "SUPREMEAI_GEMINI_3PSIDCC",
)


@pytest.fixture(autouse=True)
def _isolate_home_and_env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    # বাংলা মন্তব্য: Windows-এ pathlib.Path.home() USERPROFILE পড়ে, HOME নয়; তাই উভয় সেট করা হলো।
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    for key in _GEMINI_ENV_KEYS + (
        "HTTPS_PROXY",
        "HTTP_PROXY",
        "ROTATING_PROXY_URL",
        "WEBSHARE_API_KEY",
        "INFISICAL_CLIENT_ID",
        "INFISICAL_CLIENT_SECRET",
        "INFISICAL_WORKSPACE_ID",
        "INFISICAL_PROJECT_ID",
        "CREDENTIAL_MASTER_KEY",
    ):
        monkeypatch.delenv(key, raising=False)
    yield


# ── _parse_infisical_cookie_value ────────────────────────────────────────────


def test_parse_json_mapping_normalizes_secure_prefix():
    raw = json.dumps({"1PSID": "a", "3PSIDTS": "b", "SID": "c", "SAPISID": "d"})
    out = _Host()._parse_infisical_cookie_value(raw)
    # PSID-জাত নাম __Secure- প্রিফিক্স পায়; SID পায় না; mapping-শাখা অজানা key রাখে
    assert out == {
        "__Secure-1PSID": "a",
        "__Secure-3PSIDTS": "b",
        "SID": "c",
        "SAPISID": "d",
    }


def test_parse_cookies_list_filters_to_known_google_cookies():
    jar = {"cookies": [
        {"name": "__Secure-1PSID", "value": "v1", "domain": ".google.com"},
        {"name": "SID", "value": "v2", "domain": "google.com"},
        {"name": "TRACK", "value": "x", "domain": ".google.com"},  # অজানা নাম — filter-এ বাদ
        {"name": "NID", "value": "y", "domain": ".example.com"},   # google-ও নয়, known-ও নয়
        "junk-string",                                             # non-dict — বাদ
    ]}
    assert _Host()._parse_infisical_cookie_value(json.dumps(jar)) == {
        "__Secure-1PSID": "v1",
        "SID": "v2",
    }


def test_parse_gzip_base64_payload():
    payload = json.dumps({"1PSID": "gz1", "SID": "gz2"}).encode()
    raw = base64.b64encode(gzip.compress(payload)).decode()
    assert _Host()._parse_infisical_cookie_value(raw) == {
        "__Secure-1PSID": "gz1",
        "SID": "gz2",
    }


def test_parse_plain_base64_payload():
    payload = json.dumps({"SID": "b64"}).encode()
    raw = base64.b64encode(payload).decode()  # gzip নয় → inner utf-8 decode শাখা
    assert _Host()._parse_infisical_cookie_value(raw) == {"SID": "b64"}


def test_parse_cookie_jar_string_filters_known_names():
    raw = "__Secure-1PSID=abc; SID=def; Other=x"
    assert _Host()._parse_infisical_cookie_value(raw) == {
        "__Secure-1PSID": "abc",
        "SID": "def",
    }


def test_parse_cookie_jar_string_unknown_names_passthrough():
    # known-name filter খালি হলে পুরো jar passthrough হয় (উপরের স্তর সিদ্ধান্ত নেবে)
    assert _Host()._parse_infisical_cookie_value("foo=bar; baz=qux") == {
        "foo": "bar",
        "baz": "qux",
    }


def test_parse_empty_garbage_returns_empty_dict():
    assert _Host()._parse_infisical_cookie_value("   ") == {}


# ── get_cookies প্রায়োরিটি-চেইন ──────────────────────────────────────────────


def test_get_cookies_fresh_infisical_cache_wins():
    host = _Host()
    host._infisical_cookies = {"__Secure-1PSID": "fresh"}
    host._infisical_expiry = time.time() + 999
    host._cookies = {"SID": "stale"}
    assert host.get_cookies() == {"__Secure-1PSID": "fresh"}
    assert host._cookies == {"__Secure-1PSID": "fresh"}  # ক্যাশ-কপিও আপডেট হয়


def test_get_cookies_expired_infisical_falls_back_to_cached():
    host = _Host()
    host._infisical_cookies = {"__Secure-1PSID": "expired"}  # expiry=0 → বাসি
    host._cookies = {"SID": "cached"}
    assert host.get_cookies() == {"SID": "cached"}


def test_get_cookies_env_branch_normalizes_names(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_GEMINI_1PSID", "e1")
    monkeypatch.setenv("SUPREMEAI_GEMINI_SID", "e2")
    monkeypatch.setenv("SUPREMEAI_GEMINI_3PSIDTS", "e3")
    host = _Host()
    out = host.get_cookies()
    assert out == {"__Secure-1PSID": "e1", "SID": "e2", "__Secure-3PSIDTS": "e3"}
    assert host._cookies == out  # পরের কলের জন্য ক্যাশ


def test_get_cookies_local_vault_fallback(tmp_path, monkeypatch):
    key = Fernet.generate_key()
    monkeypatch.setenv("CREDENTIAL_MASTER_KEY", key.decode())  # lazy CredentialVault-ও এই key পাবে
    vdir = tmp_path / ".supremeai_vault"
    vdir.mkdir()
    jar = [
        {"name": "__Secure-1PSID", "value": "lv1", "domain": ".google.com"},
        {"name": "SID", "value": "lv2", "domain": ".google.com"},
        {"name": "OTHER", "value": "zz", "domain": ".google.com"},  # অজানা নাম — বাদ
    ]
    # বাংলা মন্তব্য: সরাসরি Fernet দিয়ে এনক্রিপ্ট — ভল্ট মডিউলের আসল পড়া-পথ টেস্ট হয় get_cookies-এর ভেতরেই
    cipher = Fernet(key)
    (vdir / "ai_fleet_cookies.enc.json").write_text(
        cipher.encrypt(json.dumps(jar).encode()).decode(), encoding="utf-8"
    )
    host = _Host()
    assert host.get_cookies() == {"__Secure-1PSID": "lv1", "SID": "lv2"}


def test_get_cookies_corrupt_vault_fail_soft(tmp_path, monkeypatch):
    monkeypatch.setenv("CREDENTIAL_MASTER_KEY", Fernet.generate_key().decode())
    vdir = tmp_path / ".supremeai_vault"
    vdir.mkdir()
    (vdir / "ai_fleet_cookies.enc.json").write_text("this-is-not-fernet", encoding="utf-8")
    host = _Host()
    # InvalidToken নীরবে গিলে warning — ক্র্যাশ নয়, খালি jar (fail-soft)
    assert host.get_cookies() == {}


# ── get_proxy ────────────────────────────────────────────────────────────────


def test_get_proxy_direct_env_wins(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://direct:1")
    assert asyncio.run(_Host().get_proxy()) == "http://direct:1"


def test_get_proxy_no_key_returns_none():
    # বাংলা মন্তব্য: WEBSHARE_API_KEY ছাড়া ক্যাশ থাকলেও None (আচরণ হুবহু ডকুমেন্ট)
    assert asyncio.run(_Host().get_proxy()) is None


def test_get_proxy_round_robin_without_network(monkeypatch):
    # বাংলা মন্তব্য: ক্যাশড তালিকা ব্যবহারেও key গেট পাস করা লাগে — network কল হয় না
    monkeypatch.setenv("WEBSHARE_API_KEY", "k")
    host = _Host()
    host._proxy_list = ["http://p1", "http://p2"]
    host._proxy_expiry = time.time() + 999
    assert asyncio.run(host.get_proxy()) == "http://p1"
    assert asyncio.run(host.get_proxy()) == "http://p2"
    assert asyncio.run(host.get_proxy()) == "http://p1"  # idx র‍্যাপ


class _FakeResp:
    status_code = 200

    @staticmethod
    def json():
        return {"results": [
            {"username": "u1", "password": "p1", "proxy_address": "1.1.1.1", "port": 8000},
            {"username": "u2", "password": "p2", "proxy_address": "2.2.2.2", "port": 9000},
            {"username": "", "password": "p", "proxy_address": "3.3.3.3", "port": 7000},  # অসম্পূর্ণ — বাদ
        ]}


class _FakeClient:
    def __init__(self, *args, **kwargs): ...
    async def __aenter__(self):
        return self
    async def __aexit__(self, *exc):
        return False
    async def get(self, *args, **kwargs):
        return _FakeResp()


def test_get_proxy_webshare_fetch_via_mock(monkeypatch):
    monkeypatch.setenv("WEBSHARE_API_KEY", "k")
    monkeypatch.setattr(gcv.httpx, "AsyncClient", _FakeClient)
    host = _Host()
    assert asyncio.run(host.get_proxy()) == "http://u1:p1@1.1.1.1:8000"
    assert len(host._proxy_list) == 2
    assert host._proxy_expiry > time.time()  # 1h TTL সেট হয়েছে


def test_get_proxy_webshare_fetch_failure_fail_soft(monkeypatch):
    class _BrokenClient(_FakeClient):
        async def get(self, *args, **kwargs):
            raise RuntimeError("network down")

    monkeypatch.setenv("WEBSHARE_API_KEY", "k")
    monkeypatch.setattr(gcv.httpx, "AsyncClient", _BrokenClient)
    host = _Host()
    # ব্যর্থতা গিলে warning + None — ক্র্যাশ নয় (fail-soft)
    assert asyncio.run(host.get_proxy()) is None


# ── fetch_cookies_from_infisical (credentials ছাড়া) ─────────────────────────


def test_fetch_cookies_without_infisical_creds_falls_back_to_get_cookies(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_GEMINI_SID", "fb")
    host = _Host()
    # INFISICAL_* সব অনুপস্থিত → সরাসরি get_cookies() fallback
    assert asyncio.run(host.fetch_cookies_from_infisical()) == {"SID": "fb"}


# ── fetch_cookies_from_infisical (mock httpx — credentials-সহ path) ───────────
# বাংলা মন্তব্য (#2708 Finding 6 অবশিষ্টাংশ): আগের suite শুধু parse/get_cookies
# branch ছুঁতো; async Infisical fetch-এর login/secret/error branch-গুলো
# (gemini_cookie_vault.py 128-184) অপরীক্ষিত ছিল — এখানে mock httpx দিয়ে
# প্রতিটি shape ও fail-soft fallback pin করা হলো। কোনো network কল হয় না।


class _FakeInfisicalResp:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def _install_fake_infisical(monkeypatch, *, login_payload=None, secret_payload=None,
                            get_status=200, get_raises=False):
    calls = {"post": 0, "get": 0}

    class _FakeInfisicalClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, *args, **kwargs):
            calls["post"] += 1
            return _FakeInfisicalResp(
                login_payload if login_payload is not None else {"accessToken": "tok"}
            )

        async def get(self, *args, **kwargs):
            calls["get"] += 1
            if get_raises:
                raise RuntimeError("network down")
            return _FakeInfisicalResp(secret_payload, status_code=get_status)

    monkeypatch.setattr(gcv.httpx, "AsyncClient", _FakeInfisicalClient)
    return calls


def _set_infisical_creds(monkeypatch):
    monkeypatch.setenv("INFISICAL_CLIENT_ID", "cid")
    monkeypatch.setenv("INFISICAL_CLIENT_SECRET", "csec")
    monkeypatch.setenv("INFISICAL_WORKSPACE_ID", "wid")
    for key in ("INFISICAL_ENV", "INFISICAL_API_URL", "INFISICAL_GEMINI_COOKIES_SECRET"):
        monkeypatch.delenv(key, raising=False)


def test_fetch_cookies_fresh_infisical_cache_short_circuits(monkeypatch):
    _set_infisical_creds(monkeypatch)
    calls = _install_fake_infisical(monkeypatch)
    host = _Host()
    host._infisical_cookies = {"SID": "cached"}
    host._infisical_expiry = time.time() + 999
    assert asyncio.run(host.fetch_cookies_from_infisical()) == {"SID": "cached"}
    assert calls == {"post": 0, "get": 0}  # fresh cache — network ছোঁয়া হয়নি


def test_fetch_cookies_from_infisical_secret_dict_success_and_cache(monkeypatch):
    _set_infisical_creds(monkeypatch)
    raw = json.dumps({"1PSID": "v1", "SID": "v2"})
    calls = _install_fake_infisical(
        monkeypatch, secret_payload={"secret": {"secretValue": raw}}
    )
    host = _Host()
    host._snl = "sentinel"
    host._token_expiry = 123.0
    before = time.time()

    out = asyncio.run(host.fetch_cookies_from_infisical())

    assert out == {"__Secure-1PSID": "v1", "SID": "v2"}
    assert host._infisical_cookies == out
    assert host._cookies == out
    assert before + 3500 < host._infisical_expiry <= before + 3600 + 5  # 1h TTL
    assert host._snl is None and host._token_expiry == 0  # cookies বদলেছে → token cache reset
    # দ্বিতীয় কল fresh cache থেকেই আসে — কোনো নতুন network কল নয়
    assert asyncio.run(host.fetch_cookies_from_infisical()) == out
    assert calls == {"post": 1, "get": 1}


def test_fetch_cookies_from_infisical_secrets_list_shape(monkeypatch):
    _set_infisical_creds(monkeypatch)
    raw = json.dumps({"SID": "lv"})
    _install_fake_infisical(
        monkeypatch, secret_payload={"secrets": [{"secretValue": raw}]}
    )
    host = _Host()
    host._snl = None
    host._token_expiry = 0.0
    assert asyncio.run(host.fetch_cookies_from_infisical()) == {"SID": "lv"}


def test_fetch_cookies_from_infisical_top_level_secret_value_shape(monkeypatch):
    _set_infisical_creds(monkeypatch)
    raw = json.dumps({"SID": "tv"})
    _install_fake_infisical(monkeypatch, secret_payload={"secretValue": raw})
    host = _Host()
    host._snl = None
    host._token_expiry = 0.0
    assert asyncio.run(host.fetch_cookies_from_infisical()) == {"SID": "tv"}


def test_fetch_cookies_unchanged_cookies_keep_token_cache(monkeypatch):
    _set_infisical_creds(monkeypatch)
    raw = json.dumps({"SID": "same"})
    _install_fake_infisical(
        monkeypatch, secret_payload={"secret": {"secretValue": raw}}
    )
    host = _Host()
    host._infisical_cookies = {"SID": "same"}
    host._infisical_expiry = 0.0  # বাসি → refetch হবে
    sentinel = object()
    host._snl = sentinel
    host._token_expiry = 999.0

    assert asyncio.run(host.fetch_cookies_from_infisical()) == {"SID": "same"}
    assert host._snl is sentinel  # একই cookies → token cache reset নয়
    assert host._token_expiry == 999.0


def test_fetch_cookies_login_missing_token_falls_back(monkeypatch):
    _set_infisical_creds(monkeypatch)
    monkeypatch.setenv("SUPREMEAI_GEMINI_SID", "fb")
    _install_fake_infisical(monkeypatch, login_payload={"unexpected": True})
    host = _Host()
    host._snl = None
    host._token_expiry = 0.0
    # accessToken নেই → ValueError ধরে get_cookies() fallback (fail-soft)
    assert asyncio.run(host.fetch_cookies_from_infisical()) == {"SID": "fb"}


def test_fetch_cookies_http_error_falls_back(monkeypatch):
    _set_infisical_creds(monkeypatch)
    monkeypatch.setenv("SUPREMEAI_GEMINI_SID", "fb")
    _install_fake_infisical(monkeypatch, secret_payload={}, get_status=500)
    host = _Host()
    host._snl = None
    host._token_expiry = 0.0
    assert asyncio.run(host.fetch_cookies_from_infisical()) == {"SID": "fb"}


def test_fetch_cookies_network_error_falls_back(monkeypatch):
    _set_infisical_creds(monkeypatch)
    monkeypatch.setenv("SUPREMEAI_GEMINI_SID", "fb")
    _install_fake_infisical(monkeypatch, get_raises=True)
    host = _Host()
    host._snl = None
    host._token_expiry = 0.0
    assert asyncio.run(host.fetch_cookies_from_infisical()) == {"SID": "fb"}


def test_fetch_cookies_empty_secret_falls_back(monkeypatch):
    _set_infisical_creds(monkeypatch)
    monkeypatch.setenv("SUPREMEAI_GEMINI_SID", "fb")
    _install_fake_infisical(
        monkeypatch, secret_payload={"secret": {"secretValue": ""}}
    )
    host = _Host()
    host._snl = None
    host._token_expiry = 0.0
    assert asyncio.run(host.fetch_cookies_from_infisical()) == {"SID": "fb"}


def test_fetch_cookies_unparseable_secret_falls_back(monkeypatch):
    _set_infisical_creds(monkeypatch)
    monkeypatch.setenv("SUPREMEAI_GEMINI_SID", "fb")
    _install_fake_infisical(
        monkeypatch, secret_payload={"secret": {"secretValue": "not-a-cookie-jar"}}
    )
    host = _Host()
    host._snl = None
    host._token_expiry = 0.0
    # parse করে খালি dict → ValueError → fallback (ভাঙা payload cache হয় না)
    assert asyncio.run(host.fetch_cookies_from_infisical()) == {"SID": "fb"}
    assert host._infisical_cookies == {}


def test_parse_corrupt_gzip_base64_payloads_return_empty():
    host = _Host()
    # validate=True-এ ব্যর্থ base64 → debug লগ, ফাঁকা dict
    assert host._parse_infisical_cookie_value("!!!not-base64!!!") == {}
    # gzip ঠিক আছে কিন্তু ভেতরের bytes UTF-8 নয় → দুই decode-ই ব্যর্থ, ফাঁকা dict
    raw = base64.b64encode(gzip.compress(b"\xff\xfe" * 2)).decode()
    assert "=" not in raw and ";" not in raw  # jar-passthrough-এ না পড়ার শর্ত
    assert host._parse_infisical_cookie_value(raw) == {}
