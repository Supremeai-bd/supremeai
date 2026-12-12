"""Core boot hydrates Infisical secrets into the process env (2026-12-06).

After litellm shipped (#1759/#1764) every kilo/openrouter chat call failed
``auth``: core/Dockerfile runs ``python main.py`` without the Infisical
bootstrap the gateway image uses, so Infisical-held provider keys never
reached the core process.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[2]
LOADER_PATH = CORE / "security" / "infisical_loader.py"


def _load():
    spec = importlib.util.spec_from_file_location("_test_infisical_loader", LOADER_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


CREDS = {"INFISICAL_CLIENT_ID": "cid", "INFISICAL_CLIENT_SECRET": "csec"}


def test_only_llm_provider_keys_are_hydrated_and_infisical_wins_for_them():
    loader = _load()
    env = {
        **CREDS,
        "PORT": "8080",
        "DATABASE_URL": "postgres://container",
        "OPENROUTER_API_KEY": "stale-container-key",
        "EMPTY_ONE": "",
    }
    secrets = {
        "PORT": "8787",  # gateway's port in the shared vault — must NOT move core
        "DATABASE_URL": "postgres://vault",
        "OPENROUTER_API_KEY": "vault-key",
        "GEMINI_API_KEY_2": "g2",
        "KILO_API_KEY": "k1",
        "EMPTY_ONE": "filled",
        "NEW_FLAG": "x",
        "SUPREMEAI_API_KEY": "vault-api-token",
        # 2026-12-06 21:14 UTC regression: gap-filling this switched OriginShield
        # on and every direct request (eval-bot signin) got 403.
        "ORIGIN_VERIFY_KEY": "shield-secret",
    }
    seen = {}

    def fetch(**kw):
        seen.update(kw)
        return secrets

    summary = loader.hydrate_environ(env, fetch=fetch)
    assert env["OPENROUTER_API_KEY"] == "vault-key"
    assert env["GEMINI_API_KEY_2"] == "g2" and env["KILO_API_KEY"] == "k1"
    assert env["PORT"] == "8080" and env["DATABASE_URL"] == "postgres://container"
    assert env["EMPTY_ONE"] == ""
    for name in ("NEW_FLAG", "SUPREMEAI_API_KEY", "ORIGIN_VERIFY_KEY"):
        assert name not in env, f"{name} must never be hydrated"
    assert summary == {"status": "ok", "loaded": 9, "filled": 0, "provider_keys": 3}
    assert seen == {"token": None, "client_id": "cid", "client_secret": "csec"}
    assert loader.LAST_HYDRATION == summary


def test_summary_never_contains_secret_values():
    loader = _load()
    summary = loader.hydrate_environ(dict(CREDS), fetch=lambda **_: {"GROQ_API_KEY": "super-secret-value"})
    assert "super-secret-value" not in repr(summary)


@pytest.mark.parametrize(
    ("env", "fetch", "status"),
    [
        ({}, None, "skipped"),  # no credentials → today's behaviour
        ({"PYTEST_CURRENT_TEST": "x", **CREDS}, None, "skipped"),
        (dict(CREDS), lambda **_: {}, "empty"),
    ],
)
def test_non_ok_paths_change_nothing(env, fetch, status):
    loader = _load()
    before = dict(env)
    summary = loader.hydrate_environ(env, fetch=fetch or (lambda **_: pytest.fail("must not fetch")))
    assert summary["status"] == status
    assert env == before


def test_vault_error_is_non_fatal():
    loader = _load()

    def boom(**_):
        raise TimeoutError("vault slow")

    env = dict(CREDS)
    summary = loader.hydrate_environ(env, fetch=boom)
    assert summary["status"] == "failed" and summary["reason"] == "TimeoutError"
    assert env == CREDS


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("GEMINI_API_KEY", True), ("GEMINI_API_KEY_11", True), ("GROQ_API_KEY_2", True),
        ("OPENROUTER_API_KEY", True), ("KILO_API_KEY_8", True), ("HF_API_KEYS", True),
        ("GITHUB_MODELS_API_KEY", True), ("CEREBRAS_API_KEY", True),
        ("SUPREMEAI_API_KEY", False), ("RENDER_API_KEY", False), ("STRIPE_API_KEY", False),
        ("GEMINI_PROFILE_DIR", False), ("PORT", False), ("gemini_api_key", False),
    ],
)
def test_provider_key_pattern(name, expected):
    assert _load().is_llm_provider_key(name) is expected


def test_main_hydrates_before_settings_and_without_importing_the_security_package():
    src = (CORE / "main.py").read_text(encoding="utf-8")
    hydrate = src.index("hydrate_environ()")
    assert hydrate < src.index("from core.intelligent_silent_catcher import")
    assert hydrate < src.index("from core.config import settings")
    assert "from core.security.infisical_loader import" not in src
    assert 'sys.modules["_supremeai_boot_hydration"] = _loader' in src


def test_loader_import_by_path_does_not_build_settings():
    code = (
        "import sys, importlib.util as u\n"
        f"s = u.spec_from_file_location('_supremeai_boot_hydration', {str(LOADER_PATH)!r})\n"
        "m = u.module_from_spec(s); s.loader.exec_module(m)\n"
        "print(sorted(k for k in sys.modules if k == 'core' or k.startswith('core.')))\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert out.strip() == "[]"


def test_release_reports_hydration_counts_only(monkeypatch):
    import asyncio

    from core.api.routes import health_routes  # #2199: routes moved with their siblings

    fake = type(sys)("_supremeai_boot_hydration")
    fake.LAST_HYDRATION = {"status": "ok", "loaded": 9, "filled": 2, "provider_keys": 7}
    monkeypatch.setitem(sys.modules, "_supremeai_boot_hydration", fake)
    payload = asyncio.run(health_routes.release_info())
    assert payload["capabilities"]["llm_keys"] == "ok:provider_keys=7"
