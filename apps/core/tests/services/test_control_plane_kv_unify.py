"""Control-plane KV unification + Control-Plane DB seam (blueprint v2 §2/§3.1).

বাংলা: regression pin —
  1. ``system_configs`` আর আলাদা টেবিল নয়: 20261205 migration সেটাকে canonical
     ``system_config``-এর উপর view বানায়; version + config_audit trigger-এ, তাই RPC-র
     ভেতরে দ্বিতীয় audit row নেই।
  2. ``CREATE POLICY IF NOT EXISTS`` (invalid PostgreSQL) repo-র কোনো SQL-এ নেই।
  3. ``control_plane_handle`` — CONTROL_PLANE_SUPABASE_URL/KEY দিয়ে zero-code cutover;
     URL আছে কিন্তু key নেই → primary key কখনো অন্য project-এ যায় না (fail-closed)।
  4. সব control-plane read/write (SupabaseDB, flags admin, tools_registry route,
     feature_flag_service) একই seam দিয়ে যায়।
"""

from __future__ import annotations

import re
from pathlib import Path
from unittest import mock
from unittest.mock import MagicMock

import pytest
from core.services.config_errors import ConfigBackendUnavailable
from fastapi import HTTPException

REPO_ROOT = Path(__file__).resolve().parents[3]
KV_MIGRATION = REPO_ROOT / "core/database/migrations/20261205_control_plane_kv_unify.sql"
CP_URL = "CONTROL_PLANE_SUPABASE_URL"
CP_KEY = "CONTROL_PLANE_SUPABASE_KEY"
FAKE_KEY = "cp-service-role-" + "x" * 8


@pytest.fixture()
def cp():
    import database.control_plane_client as module

    module.reset_control_plane_client_cache()
    yield module
    module.reset_control_plane_client_cache()


def _clean_env(**extra):
    env = {k: v for k, v in __import__("os").environ.items() if k not in (CP_URL, CP_KEY)}
    env.update(extra)
    return mock.patch.dict("os.environ", env, clear=True)


# ─────────────────────────────────────────────────────────── target resolution
def test_resolve_shared_when_control_plane_env_unset(cp):
    target = cp.resolve_control_plane_target({})
    assert target.mode == "shared"
    assert target.url is None


def test_resolve_dedicated_project(cp):
    target = cp.resolve_control_plane_target(
        {CP_URL: " https://cp.supabase.co ", CP_KEY: FAKE_KEY}
    )
    assert target.mode == "dedicated"
    assert target.url == "https://cp.supabase.co"
    assert target.key == FAKE_KEY


def test_url_without_key_is_fail_closed(cp):
    target = cp.resolve_control_plane_target({CP_URL: "https://cp.supabase.co"})
    assert target.mode == "misconfigured"
    assert CP_KEY in target.reason
    assert target.key is None


def test_key_without_url_targets_primary_project(cp):
    target = cp.resolve_control_plane_target(
        {CP_KEY: FAKE_KEY}, primary_url="https://primary.supabase.co"
    )
    assert target.mode == "dedicated"
    assert target.url == "https://primary.supabase.co"


def test_key_without_any_valid_url_is_misconfigured(cp):
    assert cp.resolve_control_plane_target({CP_KEY: FAKE_KEY}).mode == "misconfigured"
    assert (
        cp.resolve_control_plane_target({CP_URL: "cp.supabase.co", CP_KEY: FAKE_KEY}).mode
        == "misconfigured"
    )


def test_secret_never_leaks_through_repr_or_describe(cp):
    env = {CP_URL: "https://cp.supabase.co", CP_KEY: FAKE_KEY}
    target = cp.resolve_control_plane_target(env)
    assert FAKE_KEY not in repr(target)
    assert FAKE_KEY not in str(cp.describe_control_plane(env))
    assert FAKE_KEY not in target.cache_id


# ─────────────────────────────────────────────────────────── handle selection
def test_shared_handle_prefers_service_client(cp):
    db = MagicMock()
    with _clean_env():
        assert cp.control_plane_handle(db) is db.service_client


def test_shared_handle_falls_back_to_primary_client(cp):
    class _DB:
        service_client = None
        client = object()

    with _clean_env():
        assert cp.control_plane_handle(_DB()) is _DB.client


def test_shared_handle_without_any_client_is_honest_503(cp):
    class _DB:
        service_client = None
        client = None

    with _clean_env(), pytest.raises(ConfigBackendUnavailable):
        cp.control_plane_handle(_DB())


def test_misconfigured_never_falls_back_to_primary(cp):
    db = MagicMock()
    with _clean_env(**{CP_URL: "https://cp.supabase.co"}), mock.patch(
        "supabase.create_client"
    ) as create, pytest.raises(ConfigBackendUnavailable):
        cp.control_plane_handle(db)
    create.assert_not_called()
    db.service_client.table.assert_not_called()


def test_dedicated_handle_creates_one_cached_client(cp):
    sentinel = object()
    db = MagicMock()
    with _clean_env(**{CP_URL: "https://cp.supabase.co", CP_KEY: FAKE_KEY}), mock.patch(
        "supabase.create_client", return_value=sentinel
    ) as create:
        assert cp.control_plane_handle(db) is sentinel
        assert cp.control_plane_handle(db) is sentinel
    create.assert_called_once_with("https://cp.supabase.co", FAKE_KEY)
    db.service_client.table.assert_not_called()


# ─────────────────────────────────────────────────────────── SupabaseDB wiring
def _bare_db(client):
    from database.supabase_client import SupabaseDB

    inst = object.__new__(SupabaseDB)
    inst.client = client
    inst.service_client = client
    inst.url = "https://primary.supabase.co"
    return inst


def test_set_config_rpc_goes_to_dedicated_control_plane(cp):
    primary = MagicMock()
    dedicated = MagicMock()
    dedicated.rpc.return_value.execute.return_value = MagicMock(data={"key": "k", "version": 1})
    with _clean_env(**{CP_URL: "https://cp.supabase.co", CP_KEY: FAKE_KEY}), mock.patch(
        "supabase.create_client", return_value=dedicated
    ):
        out = _bare_db(primary).set_config("runtime.retry_count", 3, actor="t")
    assert out["version"] == 1
    dedicated.rpc.assert_called_once()
    assert dedicated.rpc.call_args.args[0] == "config_set"
    primary.rpc.assert_not_called()


def test_set_config_misconfigured_raises_typed_error(cp):
    primary = MagicMock()
    with _clean_env(**{CP_URL: "https://cp.supabase.co"}), pytest.raises(
        ConfigBackendUnavailable
    ):
        _bare_db(primary).set_config("runtime.retry_count", 3)
    primary.rpc.assert_not_called()


def test_reads_route_through_seam_and_degrade_when_misconfigured(cp):
    primary = MagicMock()
    primary.table.return_value.select.return_value.eq.return_value.execute.return_value = (
        MagicMock(data=[{"value": 7}])
    )
    db = _bare_db(primary)
    with _clean_env():
        assert db.get_config("runtime.retry_count") == 7
    with _clean_env(**{CP_URL: "https://cp.supabase.co"}):
        primary.reset_mock()
        assert db.get_config("runtime.retry_count") is None
        assert db.get_configs_by_category("runtime") == []
        assert db.is_feature_enabled("mem0_enabled") is False
    primary.table.assert_not_called()


# ─────────────────────────────────────────────────────────── call sites
def test_flags_admin_misconfigured_is_503_not_wrong_project(cp, monkeypatch):
    import database.supabase_client as supabase_module
    from api.routes.admin_dashboard.endpoints_flags import get_feature_flags

    fake = MagicMock()
    monkeypatch.setattr(supabase_module, "db", fake)
    with _clean_env(**{CP_URL: "https://cp.supabase.co"}), pytest.raises(HTTPException) as exc:
        get_feature_flags()
    assert exc.value.status_code == 503
    fake.service_client.table.assert_not_called()
    fake.client.table.assert_not_called()


def test_tools_registry_route_uses_control_plane_seam(cp, monkeypatch):
    import api.routes.tools_registry as tools_module

    fake = MagicMock()
    monkeypatch.setattr(tools_module, "db", fake)
    with _clean_env():
        assert tools_module._tools_table() is fake.service_client.table.return_value
    fake.service_client.table.assert_called_with("tools_registry")
    with _clean_env(**{CP_URL: "https://cp.supabase.co"}), pytest.raises(HTTPException) as exc:
        tools_module._tools_table()
    assert exc.value.status_code == 503


def test_feature_flag_service_writes_through_audited_rpc(monkeypatch):
    import core.feature_flag_service as svc

    import database.supabase_client as supabase_module

    fake = MagicMock()
    monkeypatch.setattr(supabase_module, "db", fake)
    name = sorted(svc.RUNTIME_FLAG_NAMES)[0]
    monkeypatch.setattr(svc, "reset_cache", lambda: None)
    out = svc.set_flag(name, True)
    assert out == {"name": name, "enabled": True, "persisted": True}
    fake.set_feature_flag.assert_called_once_with(
        name, enabled=True, actor="feature_flag_service"
    )
    fake.client.table.assert_not_called()


# ─────────────────────────────────────────────────────────── migration contract
def _sql_body(path: Path) -> str:
    return "\n".join(
        line for line in path.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("--")
    )


def test_kv_migration_turns_system_configs_into_view_over_canonical_table():
    sql = _sql_body(KV_MIGRATION)
    assert re.search(
        r"CREATE OR REPLACE VIEW public\.system_configs\s+WITH \(security_invoker = true\)", sql
    )
    assert "FROM public.system_config;" in sql
    # existing rows copied before the table is dropped, guarded so re-runs are no-ops
    assert "relkind = 'r'" in sql
    assert sql.index("ON CONFLICT (key) DO NOTHING") < sql.index("DROP TABLE public.system_configs")
    assert "REVOKE ALL ON public.system_configs FROM PUBLIC, anon, authenticated" in sql


def test_kv_migration_audits_in_trigger_not_twice_in_rpc():
    sql = _sql_body(KV_MIGRATION)
    assert "DROP TRIGGER IF EXISTS system_config_audit ON public.system_config" in sql
    assert "AFTER INSERT OR UPDATE OR DELETE ON public.system_config" in sql
    assert "BEFORE INSERT OR UPDATE ON public.system_config" in sql
    rpc = sql[sql.index("FUNCTION public.config_set(") :]
    rpc = rpc[: rpc.index("$$;")]
    assert "config_audit" not in rpc, "config_set must not write a second audit row"
    assert "USING ERRCODE = '40001'" in rpc
    # pg_notify payload carries the key only — never config values
    assert "pg_notify('config_changed', 'system_config:' || v_key)" in sql


def test_kv_migration_is_portable_and_transactional():
    sql = _sql_body(KV_MIGRATION)
    assert sql.lstrip().startswith("BEGIN;")
    assert "COMMIT;" in sql
    assert "xtvkltzmberxekoamala" not in KV_MIGRATION.read_text(encoding="utf-8")
    assert "GRANT EXECUTE ON FUNCTION public.config_set" in sql


def test_no_invalid_create_policy_if_not_exists_anywhere():
    offenders = []
    for path in (REPO_ROOT / "core/database").rglob("*.sql"):
        if re.search(r"CREATE\s+POLICY\s+IF\s+NOT\s+EXISTS", _sql_body(path), re.IGNORECASE):
            offenders.append(str(path.relative_to(REPO_ROOT)))
    assert offenders == []


def test_legacy_control_plane_sql_no_longer_creates_system_configs_table():
    sql = _sql_body(REPO_ROOT / "core/database/supabase/control_plane_dynamic_tools.sql")
    assert "TABLE IF NOT EXISTS public.system_configs" not in sql
    assert "ALTER TABLE public.system_configs" not in sql
