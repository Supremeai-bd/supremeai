"""বাংলা: DR-এর real HTTP/admin ও supervisor contract; auth weakening/live I/O নয়।"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from core.agents.infrastructure import disaster_recovery_agent as dr
from core.api.routes import admin
from core.startup import agents
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = "/api/admin/infrastructure/disaster-recovery"
PLATFORM = {"sub": "platform@example.invalid", "role": "admin"}


@pytest.fixture
def http(monkeypatch):
    from api import dependencies
    monkeypatch.setenv("ALLOW_TEST_AUTH_BYPASS", "false")
    monkeypatch.setenv("ENABLE_DISASTER_RECOVERY_AGENT", "true")
    monkeypatch.setattr(dependencies.settings, "admin_emails", [PLATFORM["sub"]])
    monkeypatch.setattr(dependencies.settings, "allow_test_auth_bypass", False)
    # বাংলা: GodLayer import-এর existing init বাদে handlers কোনো real provider/Redis ছোঁবে না।
    fake = SimpleNamespace(
        create_backup=AsyncMock(return_value=SimpleNamespace(status="failed")),
        get_backup_schedule_recommendations=AsyncMock(return_value={"offsite_replication": True}),
        backup_history_key="dr:consumer-fixture",
    )
    monkeypatch.setattr(dr, "disaster_recovery_agent", fake)
    redis = SimpleNamespace(get=AsyncMock(return_value="[]"))
    monkeypatch.setattr(admin, "redis_manager", redis)
    app = FastAPI()
    app.include_router(admin.router)
    return TestClient(app), app, dependencies.get_current_user_token, fake, redis


def authorize(http, payload=PLATFORM):
    _, app, token_dependency, _, _ = http
    # বাংলা: শুধু token verification override; আসল role/platform dependencies অক্ষত।
    app.dependency_overrides[token_dependency] = lambda: payload


@pytest.mark.parametrize("path,method", [("/backup", "post"), ("/backups", "get"), ("/schedule", "get")])
@pytest.mark.parametrize("actor", ["anonymous", "user", "tenant-admin"])
def test_dr_routes_reject_unprivileged_before_io(http, actor, path, method):
    client, _, _, fake, redis = http
    if actor != "anonymous":
        authorize(http, {"sub": "tenant@example.invalid", "role": "user" if actor == "user" else "admin"})
    response = getattr(client, method)(BASE + path)
    assert response.status_code == (401 if actor == "anonymous" else 403)
    fake.create_backup.assert_not_awaited()
    fake.get_backup_schedule_recommendations.assert_not_awaited()
    redis.get.assert_not_awaited()


@pytest.mark.parametrize("status", ["failed", "partial", "unknown"])
def test_backup_failure_never_returns_http_success(http, status):
    client, _, _, fake, _ = http
    authorize(http)
    fake.create_backup.return_value.status = status
    response = client.post(BASE + "/backup?backup_type=config_only")
    assert response.status_code == 503
    assert response.json()["detail"] == "Backup could not be verified and published"
    fake.create_backup.assert_awaited_once_with(backup_type="config_only")


def test_backup_success_uses_canonical_agent(http):
    from datetime import datetime
    client, _, _, fake, _ = http
    authorize(http)
    fake.create_backup.return_value = SimpleNamespace(
        backup_id="backup_fixture", timestamp=datetime(2026, 12, 4), size_bytes=128,
        location="s3://fixture/dr/backup.zip", status="success", verification_hash="a" * 64,
        components_backed_up=["configuration"], duration_seconds=0.5,
    )
    response = client.post(BASE + "/backup?backup_type=config_only")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == body["backup_status"] == "success"
    assert body["verification_hash"] == "a" * 64
    fake.create_backup.assert_awaited_once_with(backup_type="config_only")


@pytest.mark.parametrize("path", ["/backup", "/backups", "/schedule"])
def test_disabled_agent_rejected_before_io(http, monkeypatch, path):
    client, _, _, fake, redis = http
    authorize(http)
    monkeypatch.setenv("ENABLE_DISASTER_RECOVERY_AGENT", "false")
    response = client.post(BASE + path) if path == "/backup" else client.get(BASE + path)
    assert response.status_code == 503
    fake.create_backup.assert_not_awaited()
    redis.get.assert_not_awaited()


def test_invalid_type_rejected_before_backup(http):
    client, _, _, fake, _ = http
    authorize(http)
    assert client.post(BASE + "/backup?backup_type=typo").status_code == 400
    fake.create_backup.assert_not_awaited()


@pytest.mark.parametrize("path", ["/backups", "/schedule", "/backup"])
def test_provider_errors_never_expose_secret(http, path):
    client, _, _, fake, redis = http
    authorize(http)
    fake.create_backup.side_effect = RuntimeError("provider-secret-marker")
    fake.get_backup_schedule_recommendations.side_effect = RuntimeError("provider-secret-marker")
    redis.get.side_effect = RuntimeError("provider-secret-marker")
    response = client.post(BASE + path) if path == "/backup" else client.get(BASE + path)
    assert response.status_code == 503
    assert "provider-secret-marker" not in response.text


def test_history_and_schedule_use_same_canonical_agent(http):
    client, _, _, fake, redis = http
    authorize(http)
    assert client.get(BASE + "/backups").json() == {"status": "success", "total_backups": 0, "recent": []}
    redis.get.assert_awaited_once_with("dr:consumer-fixture")
    assert client.get(BASE + "/schedule").json()["offsite_replication"] is True
    fake.get_backup_schedule_recommendations.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["failed", "partial"])
async def test_loop_propagates_failed_result_to_supervisor(status):
    fake = SimpleNamespace(initialize_recovery_plans=AsyncMock(),
                           create_backup=AsyncMock(return_value=SimpleNamespace(status=status)),
                           verify_backup_integrity=AsyncMock())
    loop = agents._build_disaster_recovery_loop(fake)
    with pytest.raises(RuntimeError, match="backup was not successful"):
        await loop()
    fake.verify_backup_integrity.assert_not_awaited()


@pytest.mark.asyncio
async def test_loop_propagates_integrity_failure_to_supervisor():
    fake = SimpleNamespace(initialize_recovery_plans=AsyncMock(),
                           create_backup=AsyncMock(return_value=SimpleNamespace(status="success", backup_id="fixture")),
                           verify_backup_integrity=AsyncMock(return_value={"status": "corrupted"}))
    loop = agents._build_disaster_recovery_loop(fake)
    with pytest.raises(RuntimeError, match="integrity verification failed"):
        await loop()
    fake.verify_backup_integrity.assert_awaited_once_with("fixture")


@pytest.mark.asyncio
async def test_loop_verifies_success_and_preserves_cancel(monkeypatch):
    fake = SimpleNamespace(initialize_recovery_plans=AsyncMock(),
                           create_backup=AsyncMock(return_value=SimpleNamespace(status="success", backup_id="fixture")),
                           verify_backup_integrity=AsyncMock(return_value={"status": "verified"}))
    sleep = AsyncMock(side_effect=asyncio.CancelledError())
    monkeypatch.setattr(agents.asyncio, "sleep", sleep)
    loop = agents._build_disaster_recovery_loop(fake)
    with pytest.raises(asyncio.CancelledError):
        await loop()
    fake.initialize_recovery_plans.assert_awaited_once()
    fake.create_backup.assert_awaited_once_with(backup_type="incremental")
    fake.verify_backup_integrity.assert_awaited_once_with("fixture")
    sleep.assert_awaited_once_with(21600)


@pytest.mark.parametrize("corrupt", [False, True])
def test_http_to_real_durable_backup_and_restore(http, tmp_path, monkeypatch, corrupt):
    from core.tests.agents.test_disaster_recovery_regression import MemoryStorage
    client, _, _, _, _ = http
    authorize(http)
    monkeypatch.setenv("DR_BACKUP_DESTINATION", "s3://fixture/dr")
    monkeypatch.delenv("DR_BACKUP_ENCRYPTION_KEY", raising=False)
    monkeypatch.setattr(dr, "DR_STAGING_DIR", str(tmp_path / "staging"))
    source = tmp_path / "source"
    source.mkdir()
    file = source / "config.json"
    file.write_text('{"fixture": true}')
    real = dr.DisasterRecoveryAgent()
    real.critical_components = {"configuration": {"paths": [str(source)], "backup_method": "file_copy", "restore_method": "file_copy"}}
    real._store_backup_result = AsyncMock()
    real._store_recovery_result = AsyncMock()
    real._update_system_state = AsyncMock()
    storage = MemoryStorage()
    storage.corrupt = corrupt
    monkeypatch.setattr(real, "_storage_client", lambda _: storage)
    monkeypatch.setattr(dr, "disaster_recovery_agent", real)
    monkeypatch.setattr(dr.redis_manager, "get", AsyncMock(return_value=None))
    response = client.post(BASE + "/backup?backup_type=config_only")
    if corrupt:
        assert response.status_code == 503
        real._update_system_state.assert_not_awaited()
        return
    assert response.status_code == 200
    body = response.json()
    assert body["location"].startswith("s3://fixture/dr/")
    assert body["components_backed_up"] == ["configuration"]
    file.write_text("changed")
    # বাংলা: HTTP-এ তৈরি durable catalog দিয়েই cache-loss restore, fake backup-result নয়।
    recovered = asyncio.run(real.restore_from_backup(body["backup_id"], components=["configuration"]))
    assert recovered.status == "success"
    assert file.read_text() == '{"fixture": true}'
    assert not list((tmp_path / "staging").iterdir())


@pytest.mark.asyncio
async def test_startup_registers_verified_loop_factory_once(monkeypatch):
    import core.learning as learning
    for flag in (
        "ENABLE_SENTINEL_AGENT", "ENABLE_SYSTEM_TELEMETRY", "ENABLE_BUG_PROPHET",
        "ENABLE_AGENT_HEARTBEAT", "ENABLE_TIER8", "ENABLE_EVOLUTION", "ENABLE_DAILY_LEARNER",
        "ENABLE_AUTO_HEALER", "ENABLE_AUTOSCALING_AGENT", "ENABLE_PERFORMANCE_TUNING_AGENT",
        "ENABLE_COST_OPTIMIZATION_AGENT", "ENABLE_AI_MEMORY_RETENTION", "ENABLE_SYNAPTIC_DREAM",
        "ENABLE_ORCHESTRATOR_TICK",
    ):
        monkeypatch.setenv(flag, "false")
    monkeypatch.setenv("ENABLE_DISASTER_RECOVERY_AGENT", "true")
    monkeypatch.setattr(learning, "get_learning_store", lambda: SimpleNamespace(start=lambda: None, flush=AsyncMock()))
    start = AsyncMock()
    monkeypatch.setattr(agents.agent_supervisor, "start_agent", start)
    builder = Mock(wraps=agents._build_disaster_recovery_loop)
    monkeypatch.setattr(agents, "_build_disaster_recovery_loop", builder)
    await agents.start_background_services(SimpleNamespace(state=SimpleNamespace(orchestrator=None)))
    calls = [call for call in start.call_args_list if call.args[0] == "disaster-recovery"]
    assert len(calls) == 1
    builder.assert_called_once_with(dr.disaster_recovery_agent)
    for _ in range(2):
        coroutine = calls[0].args[1]()
        assert asyncio.iscoroutine(coroutine)
        coroutine.close()
