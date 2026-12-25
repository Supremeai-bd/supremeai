"""Source contract for the model-binding Supabase ACL hardening migration."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MIGRATION = ROOT / "infra/supabase/migrations/20261224103000_harden_model_binding_access.sql"


def test_binding_migration_is_guarded_idempotent_and_server_only():
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "to_regclass('public.binding_audit')" in sql
    assert "to_regclass('public.model_bindings')" in sql
    assert "IF binding_table IS NOT NULL THEN" in sql
    assert "ALTER TABLE %s ENABLE ROW LEVEL SECURITY" in sql
    assert "ALTER TABLE %s FORCE ROW LEVEL SECURITY" in sql
    assert "REVOKE ALL PRIVILEGES ON TABLE %s FROM PUBLIC, anon, authenticated" in sql
    assert "REVOKE" in sql and "FROM service_role" not in sql
    assert "BEGIN;" in sql and "COMMIT;" in sql


def test_gateway_binding_routes_remain_superadmin_gated():
    source = (ROOT / "apps/gateway/service/model_binding_routes.py").read_text(encoding="utf-8")
    assert "def _require_superadmin" in source
    assert source.count("_require_superadmin(x_superadmin_key)") >= 3
