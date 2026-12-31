"""#1590 — admin identities come only from env/vault, never from source.

Pins three contracts:
  1. No personal mailbox literal remains in the gateway auth modules.
  2. With no admin env configured the whitelist path is fail-closed: a correct
     admin password alone does not mint an admin session.
  3. The env helpers parse comma-separated lists and stay empty when unset.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import pytest

GATEWAY = Path(__file__).resolve().parents[1]
if str(GATEWAY) not in sys.path:
    sys.path.insert(0, str(GATEWAY))

try:
    from service import admin_auth
    from service import app as app_module
except ImportError:  # pragma: no cover - repo-root import layout
    from gateway.service import admin_auth
    from gateway.service import app as app_module

from starlette.testclient import TestClient

_ADMIN_VARS = ("ADMIN_EMAILS", "ADMIN_EMAIL", "SUPREMEAI_ADMIN_LOGIN_EMAIL")
_PERSONAL = re.compile(r"[A-Za-z0-9._%+-]+@(?:gmail|yahoo|outlook|hotmail)\.com")


@pytest.fixture
def no_admin_env(monkeypatch):
    for var in _ADMIN_VARS + ("SUPREMEAI_ADMIN_BOOTSTRAP_EMAIL",):
        monkeypatch.delenv(var, raising=False)
    return monkeypatch


# বাংলা: app.py-র route বডি service/*_routes.py-তে সরেছে — সেগুলোও একই গার্ডে।
_ROUTE_RELS = sorted(f"service/{p.name}" for p in (GATEWAY / "service").glob("*_routes.py"))


@pytest.mark.parametrize("rel", ["service/app.py", "service/admin_auth.py", "admin_auth.py", *_ROUTE_RELS])
def test_no_personal_mailbox_literal_in_gateway_auth(rel):
    src = (GATEWAY / rel).read_text(encoding="utf-8")
    assert not _PERSONAL.search(src), f"{rel} hardcodes a personal mailbox (#1590)"


def test_removed_constants_are_gone():
    assert not hasattr(admin_auth, "DEFAULT_ADMIN_EMAIL")
    assert not hasattr(admin_auth, "PRIMARY_OWNER_EMAIL")


def test_env_helpers_are_empty_without_config(no_admin_env):
    assert app_module._env_admin_emails() == set()
    assert admin_auth.primary_admin_email() == ""


def test_env_helpers_parse_lists(no_admin_env):
    no_admin_env.setenv("ADMIN_EMAILS", " First@Example.invalid , second@example.invalid ")
    no_admin_env.setenv("SUPREMEAI_ADMIN_LOGIN_EMAIL", "login@example.invalid")
    assert app_module._env_admin_emails() == {
        "first@example.invalid", "second@example.invalid", "login@example.invalid",
    }
    # ADMIN_EMAIL is unset, so the first ADMIN_EMAILS entry is the primary.
    assert admin_auth.primary_admin_email() == "first@example.invalid"
    no_admin_env.setenv("ADMIN_EMAIL", "solo@example.invalid")
    assert admin_auth.primary_admin_email() == "solo@example.invalid"


def test_env_helpers_parse_json_array_from_vault(no_admin_env):
    """(#3238 ফলো-আপ, live audit 2027-01-01) Infisical vault-এ ADMIN_EMAILS
    JSON-array string হিসেবে থাকে — CSV split করলে raw '["a@b.com"]' পুরোটাই
    allowlist-এ ঢুকে যেত এবং /auth/me email ফিল্ড ভাঙত।"""
    no_admin_env.setenv("ADMIN_EMAILS", '["NiloyJoy7@example.invalid"]')
    parsed = app_module._env_admin_emails()
    assert parsed == {"niloyjoy7@example.invalid"}
    assert "[" not in next(iter(parsed))
    assert '"' not in next(iter(parsed))

    # multi-address JSON array
    no_admin_env.setenv("ADMIN_EMAILS", '["a@example.invalid", "b@example.invalid"]')
    assert app_module._env_admin_emails() == {"a@example.invalid", "b@example.invalid"}

    # ADMIN_EMAIL single JSON array also parses
    no_admin_env.setenv("ADMIN_EMAILS", "")
    no_admin_env.setenv("ADMIN_EMAIL", '["solo@example.invalid"]')
    assert app_module._env_admin_emails() == {"solo@example.invalid"}

    # broken JSON falls back to the CSV path instead of dropping the entry
    no_admin_env.delenv("ADMIN_EMAIL", raising=False)
    no_admin_env.setenv("ADMIN_EMAILS", '["broken@example.invalid')
    assert app_module._env_admin_emails() == {"broken@example.invalid"}

    # CSV behaviour unchanged (regression guard)
    no_admin_env.setenv("ADMIN_EMAILS", "a@example.invalid,b@example.invalid")
    assert app_module._env_admin_emails() == {"a@example.invalid", "b@example.invalid"}


def test_login_is_fail_closed_without_admin_env(no_admin_env):
    no_admin_env.setenv("SUPREMEAI_ADMIN_PASSWORD", "correct-horse-1590")
    no_admin_env.setenv("SUPREMEAI_MASTER_KEY", "test-master-key-32-bytes-supersecret-token")
    client = TestClient(app_module.app)
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": "formerly-whitelisted@example.invalid", "password": "correct-horse-1590"},
    )
    if resp.status_code == 200:
        assert resp.json().get("role") != "admin"
    else:
        assert resp.status_code in (400, 401, 403)


def test_login_accepts_env_configured_admin(no_admin_env):
    no_admin_env.setenv("SUPREMEAI_ADMIN_PASSWORD", "correct-horse-1590")
    no_admin_env.setenv("SUPREMEAI_MASTER_KEY", "test-master-key-32-bytes-supersecret-token")
    no_admin_env.setenv("ADMIN_EMAILS", "owner@example.invalid,ops@example.invalid")
    client = TestClient(app_module.app)
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": "ops@example.invalid", "password": "correct-horse-1590"},
    )
    assert resp.status_code == 200, resp.text[:200]
    assert resp.json()["role"] == "admin"
    assert os.environ.get("ADMIN_EMAIL") is None
