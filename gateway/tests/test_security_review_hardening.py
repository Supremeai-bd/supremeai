"""Regression tests for the 2026-12-15 security review fixes.

Covers:
  1. scrypt password hashing (format, legacy SHA-256 verification, rehash-on-login).
  2. Password input is never whitespace-stripped on login/register.
  3. /auth/login is throttled per IP and per email (429 + Retry-After).
  4. /auth/me returns the canonical account id (no ``usr-usr-`` doubling).
  5. CORS_ORIGINS accepts a JSON array as well as a CSV list.
  6. /metrics accepts the scrape token only via header (never ``?token=``).
  7. Telegram webhook honours the optional TELEGRAM_ALLOWED_CHAT_IDS allowlist.
  8. Lazy DB initialization: importing storage/memory_store does not create files.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time

import pytest
from fastapi.testclient import TestClient

from gateway.service import auth_rate_limit, password_hashing


# ── 1. Password hashing ──────────────────────────────────────────────────────

def test_scrypt_hash_format_and_verification():
    stored = password_hashing.hash_password("correct horse battery staple")
    parts = stored.split("$")
    assert parts[0] == "scrypt" and len(parts) == 6
    assert int(parts[1]) == password_hashing.SCRYPT_N
    assert int(parts[2]) == password_hashing.SCRYPT_R
    assert int(parts[3]) == password_hashing.SCRYPT_P
    assert len(bytes.fromhex(parts[4])) == password_hashing.SALT_BYTES
    assert len(bytes.fromhex(parts[5])) == password_hashing.SCRYPT_DKLEN
    assert password_hashing.verify_password("correct horse battery staple", stored)
    assert not password_hashing.verify_password("wrong password", stored)
    assert password_hashing.needs_rehash(stored) is False


def test_hash_salts_are_unique():
    assert password_hashing.hash_password("same-password") != password_hashing.hash_password("same-password")


def test_legacy_sha256_hash_still_verifies_and_needs_rehash():
    import hashlib

    salt = "00112233445566778899aabbccddeeff"
    digest = hashlib.sha256(f"{salt}:legacy-secret".encode()).hexdigest()
    legacy = f"{salt}${digest}"
    assert password_hashing.verify_password("legacy-secret", legacy)
    assert not password_hashing.verify_password("other-secret", legacy)
    assert password_hashing.needs_rehash(legacy) is True
    assert password_hashing.verify_password("anything", "garbage") is False
    assert password_hashing.verify_password("anything", "") is False


def test_malformed_scrypt_parameters_are_rejected():
    bad = "scrypt$1$8$1$00$00"
    assert password_hashing.verify_password("x", bad) is False
    assert password_hashing.verify_password("x", "scrypt$999999999$8$1$00$00") is False


def test_storage_verify_rehashes_legacy_password_on_login(tmp_path, monkeypatch):
    from gateway.service import storage

    monkeypatch.setattr(storage, "_DB_PATH", str(tmp_path / "users.db"))
    monkeypatch.setattr(storage, "_USE_MEM_FALLBACK", False)
    storage._INITIALIZED_PATHS.discard(str(tmp_path / "users.db"))
    storage.init_db()

    # Insert a legacy-scheme user directly, then log in.
    import hashlib

    salt = "aabbccddeeff00112233445566778899"
    legacy = f"{salt}${hashlib.sha256(f'{salt}:legacy-pass'.encode()).hexdigest()}"
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO users (user_id, email, password_hash, name, role, verified, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, 'user', 0, 1, 1);",
            ("usr-0123456789ab", "legacy@example.invalid", legacy, "Legacy"),
        )

    user = storage.verify_user_password("legacy@example.invalid", "legacy-pass")
    assert user is not None and user["user_id"] == "usr-0123456789ab"

    with storage.get_db() as conn:
        row = conn.execute(
            "SELECT password_hash FROM users WHERE user_id = ?;", ("usr-0123456789ab",)
        ).fetchone()
    assert row["password_hash"].startswith("scrypt$")
    assert password_hashing.verify_password("legacy-pass", row["password_hash"])
    assert storage.verify_user_password("legacy@example.invalid", "legacy-pass") is not None


# ── 2. Password whitespace is significant on login/register ──────────────────

@pytest.fixture
def auth_client(monkeypatch, tmp_path):
    from gateway.service import storage

    monkeypatch.setenv("ENV", "test")
    monkeypatch.setenv("SUPREMEAI_MASTER_KEY", "review-hardening-test-signing-secret")
    monkeypatch.setenv("SUPREMEAI_TRIVIAL_FASTPATH", "0")
    monkeypatch.delenv("SUPREMEAI_ADMIN_LOGIN_EMAIL", raising=False)
    monkeypatch.delenv("ADMIN_EMAILS", raising=False)
    monkeypatch.delenv("ADMIN_EMAIL", raising=False)
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    monkeypatch.setattr(storage, "_DB_PATH", str(tmp_path / "auth.db"))
    monkeypatch.setattr(storage, "_USE_MEM_FALLBACK", False)
    storage._INITIALIZED_PATHS.discard(str(tmp_path / "auth.db"))
    storage.init_db()
    auth_rate_limit.reset_rate_limits()
    from gateway.service.app import app

    return TestClient(app)


def test_register_keeps_password_whitespace_on_login(auth_client):
    email = "whitespace@example.invalid"
    reg = auth_client.post("/auth/register", json={"email": email, "password": " pw with spaces "})
    assert reg.status_code == 200, reg.text

    # Leading/trailing spaces are part of the password — stripping must not authenticate.
    stripped = auth_client.post("/auth/login", json={"email": email, "password": "pw with spaces"})
    assert stripped.status_code == 401
    exact = auth_client.post("/auth/login", json={"email": email, "password": " pw with spaces "})
    assert exact.status_code == 200, exact.text


def test_login_me_returns_canonical_user_id(auth_client):
    email = "me-check@example.invalid"
    reg = auth_client.post("/auth/register", json={"email": email, "password": "secretpass"})
    assert reg.status_code == 200, reg.text
    user_id = reg.json()["user_id"]
    assert user_id.startswith("usr-") and not user_id.startswith("usr-usr-")
    token = reg.json()["access_token"]

    me = auth_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    body = me.json()
    assert body["user_id"] == user_id
    assert body["email"] == email
    assert body["name"] == "Me-check"


# ── 3. Login throttling ──────────────────────────────────────────────────────

def test_login_rate_limiter_blocks_with_retry_after(monkeypatch):
    monkeypatch.setenv("LOGIN_RATE_MAX_PER_IP", "2")
    monkeypatch.setenv("LOGIN_RATE_MAX_PER_EMAIL", "2")
    auth_rate_limit.reset_rate_limits()
    assert auth_rate_limit.check_login_attempt("10.0.0.1", "a@example.invalid")[0]
    assert auth_rate_limit.check_login_attempt("10.0.0.1", "a@example.invalid")[0]
    allowed, retry_after = auth_rate_limit.check_login_attempt("10.0.0.1", "a@example.invalid")
    assert allowed is False and retry_after >= 1
    # Different IP or different email has an independent budget.
    assert auth_rate_limit.check_login_attempt("10.0.0.2", "a@example.invalid")[0] is False  # email bucket full
    assert auth_rate_limit.check_login_attempt("10.0.0.2", "b@example.invalid")[0] is True
    auth_rate_limit.reset_rate_limits()


def test_login_endpoint_returns_429_with_retry_after(auth_client, monkeypatch):
    monkeypatch.setenv("LOGIN_RATE_MAX_PER_IP", "2")
    monkeypatch.setenv("LOGIN_RATE_MAX_PER_EMAIL", "2")
    auth_rate_limit.reset_rate_limits()
    for _ in range(2):
        resp = auth_client.post("/auth/login", json={"email": "nobody@example.invalid", "password": "wrongpass"})
        assert resp.status_code == 401
    blocked = auth_client.post("/auth/login", json={"email": "nobody@example.invalid", "password": "wrongpass"})
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) >= 1
    assert "Traceback" not in blocked.text
    auth_rate_limit.reset_rate_limits()


# ── 4. CORS_ORIGINS JSON parsing ─────────────────────────────────────────────

def test_parse_cors_origins_accepts_json_and_csv():
    from gateway.service.app import _parse_cors_origins

    assert _parse_cors_origins('["https://a.example", "https://b.example"]') == [
        "https://a.example",
        "https://b.example",
    ]
    assert _parse_cors_origins("https://a.example, https://b.example") == [
        "https://a.example",
        "https://b.example",
    ]
    assert _parse_cors_origins("") == []
    # Values starting with '[' are JSON; malformed JSON and non-list JSON are dropped.
    assert _parse_cors_origins("[not json") == []
    assert _parse_cors_origins('["https://a.example", 42, null]') == ["https://a.example"]
    assert _parse_cors_origins("[]") == []


# ── 5. /metrics header-only token ────────────────────────────────────────────

def test_metrics_token_is_header_only(auth_client, monkeypatch):
    monkeypatch.setenv("METRICS_SCRAPE_TOKEN", "scrape-secret")
    assert auth_client.get("/metrics").status_code == 403
    assert auth_client.get("/metrics?token=scrape-secret").status_code == 403
    assert auth_client.get("/metrics", headers={"x-metrics-token": "scrape-secret"}).status_code == 200


def test_gateway_main_metrics_token_is_header_only(monkeypatch):
    from gateway.main import create_app
    from gateway.tests.test_streaming_gateway import base_config

    monkeypatch.setenv("METRICS_SCRAPE_TOKEN", "scrape-secret")
    client = TestClient(create_app(base_config()))
    assert client.get("/metrics").status_code == 403
    assert client.get("/metrics?token=scrape-secret").status_code == 403
    assert client.get("/metrics", headers={"x-metrics-token": "scrape-secret"}).status_code == 200


# ── 6. Telegram allowed-chat allowlist ───────────────────────────────────────

def test_telegram_allowed_chat_ids_env_parsing(monkeypatch):
    from gateway.service import telegram_webhook

    monkeypatch.delenv("TELEGRAM_ALLOWED_CHAT_IDS", raising=False)
    assert telegram_webhook._allowed_chat_ids() is None
    monkeypatch.setenv("TELEGRAM_ALLOWED_CHAT_IDS", " 12345 , bad, 67890 ")
    assert telegram_webhook._allowed_chat_ids() == {12345, 67890}
    monkeypatch.setenv("TELEGRAM_ALLOWED_CHAT_IDS", "not-a-number")
    assert telegram_webhook._allowed_chat_ids() == set()


def test_telegram_webhook_rejects_chat_outside_allowlist(monkeypatch):
    from gateway.service import telegram_webhook
    from gateway.service.app import app

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fixture-bot-token")
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "fixture-hook-secret")
    monkeypatch.setenv("TELEGRAM_ALLOWED_CHAT_IDS", "999")
    headers = {"X-Telegram-Bot-Api-Secret-Token": "fixture-hook-secret"}
    update = {"message": {"message_id": 1, "chat": {"id": 12345}, "text": "hello"}}
    client = TestClient(app)
    resp = client.post("/webhook/telegram", json=update, headers=headers)
    assert resp.status_code == 200
    assert resp.json() == {"status": "ignored_unauthorized_chat"}


# ── 7. Lazy DB initialization ────────────────────────────────────────────────

def test_importing_storage_and_memory_store_has_no_filesystem_side_effects(tmp_path):
    data_dir = tmp_path / "data-dir"
    db_path = tmp_path / "storage.db"
    canonical = tmp_path / "canonical.db"
    env = {
        **os.environ,
        "SUPREMEAI_DATA_DIR": str(data_dir),
        "SUPREMEAI_DB_PATH": str(db_path),
        "SUPREMEAI_CANONICAL_DB_PATH": str(canonical),
    }
    script = (
        "import gateway.service.storage as s, gateway.service.memory_store as m;"
        "assert s._USE_MEM_FALLBACK is False;"
        "print('ok')"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-800:]
    assert not data_dir.exists(), "import must not create SUPREMEAI_DATA_DIR"
    assert not db_path.exists(), "import must not create the gateway state DB"
    assert not canonical.exists(), "import must not create the canonical DB"


def test_storage_lazy_init_creates_schema_on_first_use(tmp_path, monkeypatch):
    from gateway.service import storage

    db_file = tmp_path / "lazy" / "state.db"
    monkeypatch.setattr(storage, "_DB_PATH", str(db_file))
    monkeypatch.setattr(storage, "_USE_MEM_FALLBACK", False)
    storage._INITIALIZED_PATHS.discard(str(db_file))
    assert not db_file.exists()
    assert storage.list_conversations(user_id="usr-aaaaaaaaaaaa") == []
    assert db_file.exists()
