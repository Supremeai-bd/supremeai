"""ApiKeyVault ⇄ Supabase Vault RPC (Refs #1742; fixes the hollow #1745 path).

বাংলা: regression pin —
  1. lookup যায় service-role RPC ``vault_get_api_key`` দিয়ে (PostgREST `vault` schema
     expose করে না; নেই এমন `get_control_plane_client` import আর নয়)।
  2. vault → env precedence; cache-hit-এ source সঠিক (আগে সবসময় "env" বলত)।
  3. miss negative-cache হয় — status() বারবার network-এ যায় না; backend down → env।
  4. migration: regex guard, SECURITY DEFINER + খালি search_path, শুধু service_role।
"""

from __future__ import annotations

import os
from pathlib import Path
from unittest import mock
from unittest.mock import MagicMock

import core.database.control_plane_client as cp
from core.security.api_key_vault import ApiKeyVault

MIGRATION = (
    Path(__file__).resolve().parents[3]
    / "core/database/migrations/20261207_vault_get_api_key_rpc.sql"
)
FAKE_VAULT_VALUE = "vault-" + "v" * 8
FAKE_ENV_VALUE = "env-" + "e" * 8


def _client(data):
    client = MagicMock()
    client.rpc.return_value.execute.return_value = MagicMock(data=data)
    return client


def test_vault_value_wins_and_cache_keeps_source():
    client = _client(FAKE_VAULT_VALUE)
    with mock.patch.object(cp, "control_plane_handle", return_value=client):
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": FAKE_ENV_VALUE}):
            vault = ApiKeyVault()
            first = vault.resolve("openai")
            second = vault.resolve("openai")
    assert (first.key, first.source) == (FAKE_VAULT_VALUE, "supabase_vault")
    assert second.source == "supabase_vault"
    client.rpc.assert_called_once_with("vault_get_api_key", {"p_name": "openai_primary_api_key"})


def test_vault_miss_falls_back_to_env_and_is_negative_cached():
    client = _client(None)
    env = {k: v for k, v in os.environ.items() if not k.startswith("GROQ_API_KEY")}
    with mock.patch.object(cp, "control_plane_handle", return_value=client):
        with mock.patch.dict(os.environ, env, clear=True):
            vault = ApiKeyVault()
            assert vault.resolve("groq").source == "missing"
            assert vault.resolve("groq").source == "missing"
            os.environ["GROQ_API_KEY"] = FAKE_ENV_VALUE
            key = vault.resolve("groq")
    assert (key.key, key.source) == (FAKE_ENV_VALUE, "env")
    assert client.rpc.call_count == 1  # 60s negative cache


def test_backend_down_never_raises():
    with mock.patch.object(cp, "control_plane_handle", side_effect=RuntimeError("down")):
        with mock.patch.dict(os.environ, {"MISTRAL_API_KEY": FAKE_ENV_VALUE}):
            key = ApiKeyVault().resolve("mistral")
    assert key.source == "env"


def test_rotation_reports_rotated_source():
    with mock.patch.object(cp, "control_plane_handle", return_value=_client(None)):
        vault = ApiKeyVault()
        vault.rotate("anthropic", "primary", FAKE_ENV_VALUE)
        assert vault.resolve("anthropic").source == "rotated"


def test_status_never_contains_key_material():
    with mock.patch.object(cp, "control_plane_handle", return_value=_client(FAKE_VAULT_VALUE)):
        status = ApiKeyVault().status()
    assert FAKE_VAULT_VALUE not in repr(status)
    assert status["openai/primary"] == {"status": "present", "source": "supabase_vault"}


def test_migration_is_narrow_and_service_role_only():
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "SECURITY DEFINER" in sql and "SET search_path = ''" in sql
    assert "_api_key$'" in sql  # name guard: other vault secrets unreachable
    assert "FROM PUBLIC, anon, authenticated" in sql
    assert "TO service_role" in sql
    assert "CREATE OR REPLACE FUNCTION public.vault_get_api_key(p_name text)" in sql
