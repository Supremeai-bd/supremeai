"""Space app multi-adapter allowlist tests (2026-12-31 plan Phase E).

App.py gradio/fastapi ছাড়া import হয় না — HF Space environment-এই চলে;
অন্য পরিবেশে skip হয় (helpers pure-string logic, তবু import-bound)।
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

pytest.importorskip("gradio")
pytest.importorskip("fastapi")

SPACE_DIR = Path(__file__).resolve().parents[1]
if str(SPACE_DIR) not in sys.path:
    sys.path.insert(0, str(SPACE_DIR))


def _load_app():
    spec = importlib.util.spec_from_file_location("space_app", SPACE_DIR / "app.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def test_parse_adapters_env_shapes():
    app = _load_app()
    assert app._parse_adapters_env("", "repo/default") == {"default": "repo/default"}
    parsed = app._parse_adapters_env("planner=org/p, security=org/s", "repo/default")
    assert parsed == {"planner": "org/p", "security": "org/s", "default": "repo/default"}
    assert app._parse_adapters_env("default=org/custom", "repo/default") == {"default": "org/custom"}
    assert app._parse_adapters_env("junk,=novalue,ok=org/ok", "") == {"ok": "org/ok"}


def test_resolve_adapter_falls_back_to_default(monkeypatch):
    app = _load_app()
    monkeypatch.setattr(app, "ADAPTERS", {"default": "org/d", "security": "org/s"})
    assert app._resolve_adapter(None) == ("default", "org/d")
    assert app._resolve_adapter("security") == ("security", "org/s")
    # Allowlist-এর বাইরের repo নাম কখনো সরাসরি load হয় না (fork-protection)।
    assert app._resolve_adapter("evil-owner/evil-repo") == ("default", "org/d")
