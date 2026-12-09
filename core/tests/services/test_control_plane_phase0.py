"""Phase 0 (dynamic-system plan) — control-plane config foundation.

বাংলা: এই ফাইল চারটা foundation bug-এর regression pin:
  1. PUT /config/{key} — registry validation, atomic RPC (version bump + audit),
     Redis/L3 invalidation, optimistic concurrency (409), সৎ 503।
  2. feature flag cache — (flag, user) key + TTL; আগে প্রথম user-এর ফলাফল সবার জন্য।
  3. ADV_FLAGS rollout — process-salted ``hash()`` বাদ, sha256 bucket।
  4. schema drift — bootstrap DDL / tools_registry route live schema (tool_id PK)-এর সাথে
     মেলে, আর migration idempotent ও portable।
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import core.feature_flags as ff_module
import pytest
from core.feature_flags import MEM0_FLAG, FeatureFlags, feature_flags, rollout_bucket
from core.services.config_errors import (
    ConfigBackendUnavailable,
    ConfigVersionConflict,
    ConfigWriteError,
    UnknownConfigKey,
)
from core.services.config_service import ConfigService
from fastapi import HTTPException

REPO_ROOT = Path(__file__).resolve().parents[3]
MIGRATION = REPO_ROOT / "core/database/migrations/20261204_control_plane_config_phase0.sql"
KV_UNIFY_MIGRATION = REPO_ROOT / "core/database/migrations/20261205_control_plane_kv_unify.sql"


# ─────────────────────────────────────────────────────────── ConfigService writes
class _FakeRedis:
    def __init__(self):
        self.calls: list[tuple] = []

    async def execute_with_retry(self, *args):
        self.calls.append(args)
        return None


@pytest.fixture()
def fake_redis(monkeypatch):
    redis = _FakeRedis()

    async def _get():
        return redis

    import core.optimization.optimized_redis_client as orc

    monkeypatch.setattr(orc, "get_redis_client", _get)
    return redis


@pytest.mark.asyncio
async def test_set_config_rejects_unknown_key_before_any_write():
    writer = MagicMock()
    with pytest.raises(UnknownConfigKey):
        await ConfigService.set_config("not.registered", 1, actor="t", writer=writer)
    writer.assert_not_called()


@pytest.mark.asyncio
async def test_set_config_rejects_out_of_bounds_value_before_any_write():
    writer = MagicMock()
    with pytest.raises(ValueError):
        await ConfigService.set_config("runtime.max_concurrency", 0, actor="t", writer=writer)
    writer.assert_not_called()


@pytest.mark.asyncio
async def test_set_config_persists_json_and_invalidates_cache(fake_redis):
    writer = MagicMock(return_value={"key": "navigation.user", "version": 3})
    ConfigService._last_known_good["navigation.user"] = ("stale",)
    result = await ConfigService.set_config(
        "navigation.user", ["chat", "profile"], actor="owner@x", expected_version=2, writer=writer
    )
    assert result["version"] == 3
    args, kwargs = writer.call_args
    # tuple-typed key: JSONB gets a list, category/description come from the registry
    assert args == ("navigation.user", ["chat", "profile"], "navigation")
    assert kwargs["actor"] == "owner@x"
    assert kwargs["expected_version"] == 2
    assert kwargs["description"] == "User navigation items"
    assert ("delete", "sys_config:navigation.user") in fake_redis.calls
    assert ConfigService._last_known_good["navigation.user"] == ("chat", "profile")


@pytest.mark.asyncio
async def test_invalidate_without_value_drops_last_known_good(fake_redis):
    ConfigService._last_known_good["runtime.retry_count"] = 9
    await ConfigService.invalidate("runtime.retry_count")
    assert "runtime.retry_count" not in ConfigService._last_known_good
    assert ("delete", "sys_config:runtime.retry_count") in fake_redis.calls


# ─────────────────────────────────────────────────────────── PUT /config/{key}
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("exc", "status"),
    [
        (ConfigVersionConflict("conflict"), 409),
        (ConfigBackendUnavailable("no db"), 503),
        (ConfigWriteError("boom"), 502),
    ],
)
async def test_put_config_maps_write_errors_to_honest_status(exc, status):
    from api.routes import config_routes

    with (
        patch.object(config_routes.db, "set_config", side_effect=exc),
        patch.object(ConfigService, "invalidate", new=AsyncMock()) as inv,
    ):
        with pytest.raises(HTTPException) as exc_info:
            await config_routes.update_config_by_key(
                "runtime.retry_count", value=3, expected_version=1, admin={"sub": "a"}
            )
    assert exc_info.value.status_code == status
    inv.assert_not_awaited()  # nothing persisted → cache must stay as-is


@pytest.mark.asyncio
async def test_put_config_passes_expected_version_through():
    from api.routes import config_routes

    with (
        patch.object(config_routes.db, "set_config", return_value={"version": 5}) as w,
        patch.object(ConfigService, "invalidate", new=AsyncMock()),
    ):
        data = await config_routes.update_config_by_key(
            "runtime.retry_count", value=3, expected_version=4, admin={"email": "o@x"}
        )
    assert data["version"] == 5
    assert w.call_args.kwargs == {
        "actor": "o@x",
        "expected_version": 4,
        "description": "Retry count for provider calls",
    }


# ─────────────────────────────────────────────────────────── SupabaseDB RPC writers
def _bare_supabase_db(client):
    from database.supabase_client import SupabaseDB

    inst = object.__new__(SupabaseDB)
    inst.client = client
    inst.service_client = client
    return inst


def test_supabase_set_config_calls_atomic_rpc():
    client = MagicMock()
    client.rpc.return_value.execute.return_value = MagicMock(data={"key": "k", "version": 2})
    out = _bare_supabase_db(client).set_config(
        "runtime.retry_count", 3, "runtime", actor="a", expected_version=1, description="d"
    )
    assert out == {"key": "k", "version": 2}
    client.rpc.assert_called_once_with(
        "config_set",
        {
            "p_key": "runtime.retry_count",
            "p_value": 3,
            "p_category": "runtime",
            "p_actor": "a",
            "p_expected_version": 1,
            "p_description": "d",
        },
    )


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("40001", ConfigVersionConflict),
        ("PGRST202", ConfigBackendUnavailable),
        ("XX000", ConfigWriteError),
    ],
)
def test_supabase_set_config_maps_postgrest_errors(code, expected):
    from postgrest.exceptions import APIError

    client = MagicMock()
    client.rpc.return_value.execute.side_effect = APIError({"code": code, "message": "m"})
    with pytest.raises(expected):
        _bare_supabase_db(client).set_config("runtime.retry_count", 3)


def test_control_plane_writers_bypass_swallowing_retry_wrapper():
    from database.supabase_client import SupabaseDB

    for name in ("set_config", "set_feature_flag"):
        assert not hasattr(getattr(SupabaseDB, name), "__wrapped__"), name


def test_supabase_writers_without_client_are_honest():
    db = _bare_supabase_db(None)
    with pytest.raises(ConfigBackendUnavailable):
        db.set_config("runtime.retry_count", 3)
    with pytest.raises(ConfigBackendUnavailable):
        db.set_feature_flag("mem0_enabled", enabled=True)


def test_supabase_set_feature_flag_calls_atomic_rpc():
    client = MagicMock()
    client.rpc.return_value.execute.return_value = MagicMock(data={"feature_name": "x"})
    _bare_supabase_db(client).set_feature_flag("x", enabled=True, rollout=10, actor="a")
    name, params = client.rpc.call_args.args
    assert name == "config_flag_set"
    assert params["p_name"] == "x" and params["p_rollout"] == 10 and params["p_actor"] == "a"


# ─────────────────────────────────────────────────────────── feature flag cache
@pytest.fixture()
def clean_flags(monkeypatch):
    monkeypatch.delenv(MEM0_FLAG, raising=False)
    monkeypatch.delenv("SUPREMEAI_FLAG_CACHE_TTL_SECONDS", raising=False)
    feature_flags.reset_cache()
    yield
    feature_flags.reset_cache()


def test_flag_cache_is_per_user(clean_flags, monkeypatch):
    # allow-list: only "alice" is enabled. Old cache keyed by flag name only
    # returned alice's True to every later user.
    monkeypatch.setattr(ff_module, "_db_flag", lambda name, user_id=None: user_id == "alice")
    assert feature_flags.mem0_enabled(user_id="alice") is True
    assert feature_flags.mem0_enabled(user_id="bob") is False
    assert feature_flags.mem0_enabled() is False


def test_flag_cache_expires_after_ttl(clean_flags, monkeypatch):
    state = {"db": True, "now": 1000.0}
    monkeypatch.setattr(ff_module, "_db_flag", lambda name, user_id=None: state["db"])
    monkeypatch.setattr(ff_module.time, "monotonic", lambda: state["now"])
    monkeypatch.setenv("SUPREMEAI_FLAG_CACHE_TTL_SECONDS", "30")
    assert feature_flags.mem0_enabled() is True
    state["db"] = False  # admin toggled it off on another worker
    state["now"] += 29
    assert feature_flags.mem0_enabled() is True  # still within TTL
    state["now"] += 2
    assert feature_flags.mem0_enabled() is False  # converged without reset_cache()


def test_flag_cache_ttl_zero_disables_cache(clean_flags, monkeypatch):
    state = {"db": True}
    monkeypatch.setattr(ff_module, "_db_flag", lambda name, user_id=None: state["db"])
    monkeypatch.setenv("SUPREMEAI_FLAG_CACHE_TTL_SECONDS", "0")
    assert feature_flags.mem0_enabled() is True
    state["db"] = False
    assert feature_flags.mem0_enabled() is False


# ─────────────────────────────────────────────────────────── ADV rollout bucket
def test_rollout_bucket_is_sha256_and_matches_db_scheme():
    expected = int(hashlib.sha256(b"adv.x:user-1").hexdigest(), 16) % 100
    assert rollout_bucket("adv.x", "user-1") == expected
    # same "{flag}:{user}" scheme as SupabaseDB.is_feature_enabled
    anon = int(hashlib.sha256(b"adv.x").hexdigest(), 16) % 100
    assert rollout_bucket("adv.x", None) == anon


def test_adv_rollout_uses_stable_bucket(monkeypatch):
    user = "user-1"
    bucket = rollout_bucket("adv.y", user)
    monkeypatch.setattr(FeatureFlags, "ADV_FLAGS", {"adv.y": {"enabled": True, "pct": bucket + 1}})
    assert FeatureFlags.is_enabled("adv.y", user_id=user) is True
    monkeypatch.setattr(
        FeatureFlags, "ADV_FLAGS", {"adv.y": {"enabled": True, "pct": max(bucket, 1)}}
    )
    assert FeatureFlags.is_enabled("adv.y", user_id=user) is (bucket < max(bucket, 1))


def test_feature_flags_module_never_uses_builtin_hash():
    src = (REPO_ROOT / "core/feature_flags.py").read_text(encoding="utf-8")
    code = "\n".join(line.split("#")[0] for line in src.splitlines())
    assert not re.search(r"abs\(hash\(|[^\w.`]hash\((user_id|flag)", code)


# ─────────────────────────────────────────────────────────── admin flag endpoints
class _FlagDB:
    def __init__(self, existing=()):
        self.existing = set(existing)
        self.writes: list[tuple] = []
        table = MagicMock()
        chain = table.select.return_value.eq.return_value
        chain.execute.side_effect = lambda: MagicMock(
            data=[{"feature_name": n} for n in self.existing if n == self._last_eq]
        )

        def _eq(_col, value):
            self._last_eq = value
            return chain

        table.select.return_value.eq.side_effect = _eq
        self.client = MagicMock()
        self.client.table.return_value = table

    def set_feature_flag(self, name, *, actor, **fields):
        self.writes.append((name, actor, fields))
        return {"feature_name": name, **fields}


def test_put_flag_unknown_name_is_404_and_never_writes(monkeypatch):
    import database.supabase_client as supabase_module
    from api.routes.admin_dashboard.endpoints_flags import FlagUpdate, update_feature_flag

    fake = _FlagDB(existing={"mem0_enabled"})
    monkeypatch.setattr(supabase_module, "db", fake)
    with pytest.raises(HTTPException) as exc_info:
        update_feature_flag("3", FlagUpdate(enabled=True), admin={"sub": "a"})
    assert exc_info.value.status_code == 404
    assert fake.writes == []


def test_put_flag_by_name_writes_with_actor(monkeypatch):
    import database.supabase_client as supabase_module
    from api.routes.admin_dashboard.endpoints_flags import FlagUpdate, update_feature_flag

    fake = _FlagDB(existing={"mem0_enabled"})
    monkeypatch.setattr(supabase_module, "db", fake)
    out = update_feature_flag("mem0_enabled", FlagUpdate(rollout=25), admin={"email": "owner@x"})
    assert out["status"] == "success"
    assert fake.writes == [("mem0_enabled", "owner@x", {"rollout": 25})]


@pytest.mark.parametrize(
    "payload",
    [{"name": "x", "rollout": 150}, {"name": ""}, {"name": "Bad Name!"}, {"rollout": 5}],
)
def test_post_flag_rejects_invalid_payload(monkeypatch, payload):
    import database.supabase_client as supabase_module
    from api.routes.admin_dashboard.endpoints_flags import upsert_feature_flag

    fake = _FlagDB()
    monkeypatch.setattr(supabase_module, "db", fake)
    with pytest.raises(HTTPException) as exc_info:
        upsert_feature_flag(payload, actor="a")
    assert exc_info.value.status_code == 422
    assert fake.writes == []


# ─────────────────────────────────────────────────────────── tools_registry schema
def test_tool_payloads_target_live_columns():
    from api.routes.tools_registry import ToolCreate, ToolUpdate, _with_status_mirrors

    created = ToolCreate.model_validate(
        {"id": "web.search", "name": "Search", "config_schema": {"type": "object"}}
    ).model_dump()
    assert created["tool_id"] == "web.search" and "id" not in created
    assert created["input_schema"] == {"type": "object"} and "config_schema" not in created
    assert _with_status_mirrors(dict(created))["enabled"] is True

    archived = _with_status_mirrors(ToolUpdate(status="archived").model_dump(exclude_none=True))
    assert archived == {"status": "archived", "enabled": False, "is_active": False}


def test_tool_code_paths_never_filter_on_missing_id_column():
    route = (REPO_ROOT / "core/api/routes/tools_registry.py").read_text(encoding="utf-8")
    assert '.eq("id"' not in route
    recommender = (REPO_ROOT / "core/tools/learning/skill_recommender.py").read_text(
        encoding="utf-8"
    )
    assert '.eq("tool_id", item["skill_id"])' in recommender
    seed = (REPO_ROOT / "core/scripts/seed_tools_registry.py").read_text(encoding="utf-8")
    assert '"tool_id": tool_id' in seed and '"id": tool_id' not in seed


# ─────────────────────────────────────────────────────────── DDL / migration
def test_bootstrap_ddl_matches_live_schema():
    # বাংলা: boot DDL এখন supabase_ddl_platform.py-তে (supabase_client.py থেকে হুবহু সরানো)।
    src = (REPO_ROOT / "core/database/supabase_ddl_platform.py").read_text(encoding="utf-8")
    sc = src[src.index('"CREATE TABLE IF NOT EXISTS system_config ("') :][:900]
    assert '"key VARCHAR(255) PRIMARY KEY,"' in sc and '"value JSONB NOT NULL,"' in sc
    assert "SERIAL" not in sc
    tr = src[src.index('"CREATE TABLE IF NOT EXISTS tools_registry ("') :][:1500]
    assert '"tool_id TEXT PRIMARY KEY,"' in tr and '"id TEXT PRIMARY KEY,"' not in tr
    fl_start = src.index('"CREATE TABLE IF NOT EXISTS feature_flags ("')
    fl = src[fl_start : src.index('");",', fl_start)]
    assert '"feature_name TEXT PRIMARY KEY,"' in fl and "SERIAL" not in fl


def test_migration_is_idempotent_and_locked_down():
    sql = MIGRATION.read_text(encoding="utf-8")
    code = "\n".join(line for line in sql.splitlines() if not line.lstrip().startswith("--"))
    assert not re.search(r"CREATE TABLE (?!IF NOT EXISTS)", code)
    assert not re.search(r"ADD COLUMN (?!IF NOT EXISTS)", code)
    assert not re.search(r"CREATE (UNIQUE )?INDEX (?!IF NOT EXISTS)", code)
    assert "CREATE FUNCTION" not in code  # always CREATE OR REPLACE
    # RPC lockdown holds across the control-plane migration set: config_set's single
    # source moved to 20261205_control_plane_kv_unify.sql (trigger-based version/audit).
    rpc_code = code + "\n" + "\n".join(
        line
        for line in KV_UNIFY_MIGRATION.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("--")
    )
    assert "CREATE FUNCTION" not in rpc_code
    for fn in ("config_set", "config_flag_set"):
        assert len(re.findall(rf"CREATE OR REPLACE FUNCTION public\.{fn}\(", rpc_code)) == 1
        assert re.search(
            rf"REVOKE ALL ON FUNCTION public\.{fn}\(.*FROM PUBLIC, anon, authenticated", rpc_code
        )
        assert re.search(rf"GRANT EXECUTE ON FUNCTION public\.{fn}\(.*TO service_role", rpc_code)
    # portable to a fresh Control-Plane DB: no dependency on app-schema tables
    assert "audit_logs" not in code
