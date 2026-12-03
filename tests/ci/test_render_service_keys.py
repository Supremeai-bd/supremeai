"""tests/ci/test_render_service_keys.py — registry-driven key resolution (#1506 A3).

SSOT = config/service_registry.yaml (canonical_api_key_env + api_key_aliases)।
mcp: RENDER_API_PAYKARI → alias RENDER_API_KEY_PAYKARI; না পেলে None —
ভুল account (RENDER_API_KEY_4) fallback নিষিদ্ধ।
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "ci" / "render_service_keys.py"


def _load():
    spec = importlib.util.spec_from_file_location("render_service_keys", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("render_service_keys", m)
    spec.loader.exec_module(m)
    return m


def test_mcp_resolves_canonical_paykari(monkeypatch):
    m = _load()
    monkeypatch.setenv("RENDER_API_PAYKARI", "paykari-key")
    monkeypatch.delenv("RENDER_API_KEY_PAYKARI", raising=False)
    monkeypatch.delenv("RENDER_API_KEY_4", raising=False)
    assert m.resolve_api_key_env("supremeai-mcp-tower") == "RENDER_API_PAYKARI"
    assert m.resolve_api_key("mcp") == "paykari-key"


def test_mcp_alias_fallback(monkeypatch):
    m = _load()
    monkeypatch.delenv("RENDER_API_PAYKARI", raising=False)
    monkeypatch.setenv("RENDER_API_KEY_PAYKARI", "alias-key")
    monkeypatch.delenv("RENDER_API_KEY_4", raising=False)
    assert m.resolve_api_key_env("mcp") == "RENDER_API_KEY_PAYKARI"


def test_mcp_never_falls_back_to_wrong_account(monkeypatch):
    m = _load()
    monkeypatch.delenv("RENDER_API_PAYKARI", raising=False)
    monkeypatch.delenv("RENDER_API_KEY_PAYKARI", raising=False)
    monkeypatch.setenv("RENDER_API_KEY_4", "wrong-account-key")
    assert m.resolve_api_key_env("supremeai-mcp-tower") is None
    assert m.resolve_api_key("supremeai-mcp-tower") is None


def test_api_canonical_then_alias(monkeypatch):
    m = _load()
    monkeypatch.setenv("RENDER_API_KEY_5", "k5")
    monkeypatch.delenv("RENDER_API_KEY_API", raising=False)
    assert m.resolve_api_key_env("supremeai-api") == "RENDER_API_KEY_5"
    monkeypatch.delenv("RENDER_API_KEY_5", raising=False)
    monkeypatch.setenv("RENDER_API_KEY_API", "kapi")
    assert m.resolve_api_key_env("supremeai-api") == "RENDER_API_KEY_API"


def test_registry_merges_with_passed_env(monkeypatch):
    m = _load()
    # .env-merge পথ: guard নিজের merged env dict পাস করে
    assert m.resolve_api_key_env("supremeai-mcp-tower", {"RENDER_API_PAYKARI": "from-dotenv"}) == (
        "RENDER_API_PAYKARI"
    )
