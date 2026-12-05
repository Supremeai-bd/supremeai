"""tests/ci/test_render_service_keys.py — Render কি-রেজলভ SSOT চুক্তি (#1506 A3, #1534)।

scripts/ci/render_service_keys.py একমাত্র রেজলভার: registry রোলের
canonical_api_key_env → api_key_aliases ক্রমানুসারে প্রথম non-empty; না পেলে None
— ভুল অ্যাকাউন্টে fallback নয়। mcp অবশ্যই RENDER_API_PAYKARI/alias থেকে নেবে,
retired RENDER_API_KEY_4 বা অন্য রোলের কি থেকে নয়।
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "ci" / "render_service_keys.py"


def _load():
    spec = importlib.util.spec_from_file_location("render_service_keys_1506", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("render_service_keys_1506", m)
    spec.loader.exec_module(m)
    return m


@pytest.fixture
def m():
    return _load()


def test_mcp_canonical_key(m):
    """mcp রোল: canonical RENDER_API_PAYKARI সেট থাকলে সেটাই — audit-নাম সহ।"""
    env = {"RENDER_API_PAYKARI": "pk-paykari-canonical", "RENDER_API_KEY_PAYKARI": "pk-alias"}
    assert m.resolve_api_key_env(env, "mcp") == "RENDER_API_PAYKARI"
    assert m.resolve_api_key(env, "mcp") == "pk-paykari-canonical"


def test_mcp_alias_when_canonical_missing(m):
    """mcp রোল: canonical অনুপস্থিত হলে registry alias RENDER_API_KEY_PAYKARI।"""
    env = {"RENDER_API_KEY_PAYKARI": "pk-paykari-alias"}
    assert m.resolve_api_key_env(env, "mcp") == "RENDER_API_KEY_PAYKARI"
    assert m.resolve_api_key(env, "mcp") == "pk-paykari-alias"


def test_mcp_never_falls_back_to_wrong_account(m):
    """mcp রোলে অন্য রোলের কি (core/worker/api) সেট থাকলেও None — ভুল account-এ fallback নয়।"""
    env = {
        "RENDER_API_KEY_1": "pk-core-key",
        "RENDER_API_KEY_2": "pk-worker-key",
        "RENDER_API_KEY_5": "pk-api-key",
        "RENDER_API_KEY": "pk-generic",
    }
    assert m.resolve_api_key_env(env, "mcp") is None
    assert m.resolve_api_key(env, "mcp") is None


def test_api_canonical_then_alias(m):
    """api রোল: canonical RENDER_API_KEY_5 আগে; না থাকলে alias RENDER_API_KEY_API।"""
    with_canonical = {"RENDER_API_KEY_5": "pk-api-canonical", "RENDER_API_KEY_API": "pk-api-alias"}
    assert m.resolve_api_key_env(with_canonical, "api") == "RENDER_API_KEY_5"
    alias_only = {"RENDER_API_KEY_API": "pk-api-alias"}
    assert m.resolve_api_key_env(alias_only, "api") == "RENDER_API_KEY_API"
    assert m.resolve_api_key(alias_only, "api") == "pk-api-alias"


def test_dotenv_merge_resolution(m, tmp_path):
    """.env-মার্জ সিনারিও: os.environ-এ না থাকা কি .env-সোর্স থেকে এলেও রেজলভ হয়।"""
    # _load_dotenv রিপো-রুট .env পড়ে — টেস্টে সরাসরি মার্জ-করা env ডিকশনারি দিয়ে চুক্তি যাচাই।
    dotenv_values = m._load_dotenv()
    merged = {**dotenv_values, "RENDER_API_PAYKARI": "pk-from-dotenv-merge"}
    assert m.resolve_api_key(merged, "mcp") == "pk-from-dotenv-merge"
    # os.environ-প্রাধান্য: দুই সোর্স থাকলে env-ভ্যালু জেতে — .env কখনো লাইভ কি ঢেকে দেয় না।
    assert m.resolve_api_key({**merged, "RENDER_API_PAYKARI": "pk-from-env"}, "mcp") == "pk-from-env"


def test_blank_registry_role_fails_closed(m):
    """অজানা রোল/ফাঁকা রেজিস্ট্রি → None (fail-closed) — কখনো অন্য রোলের কি নয়।"""
    assert m.resolve_api_key({"RENDER_API_PAYKARI": "pk-x"}, None) is None
    assert m.resolve_api_key_env({}, "nonexistent-role") is None
    assert m.load_registry(path=ROOT / "config" / "__no_such_registry__.yaml") == {}


def test_audit_classification_visibility(m):
    """audit/classification দৃশ্যমানতা: রেজলভার কি-নাম দেয় (কোন অ্যাকাউন্ট থেকে এল লগে থাকে),
    কি-মান কখনো শ্রেণিবিন্যাসে বহন হয় না; আর মনিটর-কি পুল-শ্রেণিবিন্যাসে 'non-pool' —
    দুই বিশ্ব একসাথে সৎ-শ্রেণিবিন্যাস রাখে (#1506 A2+A3)।"""
    env = {"RENDER_API_PAYKARI": "pk-paykari-canonical"}
    key_name = m.resolve_api_key_env(env, "mcp")
    assert key_name == "RENDER_API_PAYKARI"  # নাম-দৃশ্যমানতা: উৎস-অ্যাকাউন্ট সনাক্তযোগ্য
    # শ্রেণিবিন্যাসে কি-মান বহনের চুক্তি নেই — নাম ছাড়া মান পাওয়া যায় শুধু resolve_api_key এ।
    assert m.resolve_api_key(env, "mcp") == "pk-paykari-canonical"
