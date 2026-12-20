"""বাংলা: durability producer হারানো ও verify-before-write regression; live I/O নয়।"""
from __future__ import annotations

import hashlib
import importlib
import io
import os
import stat
import sys
import types
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock

import pytest


class MemoryStorage:
    def __init__(self):
        self.objects = {}
        self.fail_upload = False
        self.fail_download = False
        self.corrupt = False

    def upload_file(self, local, key):
        if self.fail_upload:
            return {"status": "error"}
        self.objects[key] = Path(local).read_bytes()
        return {"status": "success"}

    def download_file(self, key, local):
        if self.fail_download:
            return {"status": "error"}
        Path(local).write_bytes(self.objects[key] + (b"corrupt" if self.corrupt else b""))
        return {"status": "success"}


@pytest.fixture
def harness(tmp_path, monkeypatch):
    mod = importlib.import_module("core.agents.infrastructure.disaster_recovery_agent")
    monkeypatch.setenv("ENV", "test")
    monkeypatch.setenv("DR_BACKUP_DESTINATION", "s3://private-bucket/dr")
    monkeypatch.delenv("DR_BACKUP_ENCRYPTION_KEY", raising=False)
    monkeypatch.delenv("DR_ALLOW_EPHEMERAL_BACKUP", raising=False)
    monkeypatch.delenv("DR_BACKUP_MAX_BYTES", raising=False)
    monkeypatch.setattr(mod, "DR_STAGING_DIR", str(tmp_path / "staging"))
    agent = mod.DisasterRecoveryAgent()
    agent._store_backup_result = AsyncMock()
    agent._store_recovery_result = AsyncMock()
    agent._update_system_state = AsyncMock()
    agent._get_recovery_plans = AsyncMock(return_value=agent.default_recovery_plans)
    source = tmp_path / "source"
    source.mkdir()
    (source / "config.txt").write_text("original")
    agent.critical_components = {"configuration": {"paths": [str(source)], "restore_method": "file_copy"}}
    fake = MemoryStorage()
    storage = types.ModuleType("database.storage_client")
    storage.StorageClient = lambda provider: fake
    monkeypatch.setitem(sys.modules, "database.storage_client", storage)
    return mod, agent, fake, source


@pytest.mark.parametrize("location", [
    "s3://user:secret@bucket/a", "s3://bucket/a?token=secret", "s3://bucket/a#x",
    "s3://bucket/a/../x", "s3://bucket/%2e%2e/x", "s3://bucket/a\\b",
    "s3://bucket:8080/a", "file:///tmp/a", "s3://bucket/a//b", "s3://bucket/./a",
    "s3://bucket/a b", "https://bucket/a",
])
def test_destination_rejects_unsafe_uris(harness, location):
    _, agent, _, _ = harness
    assert agent._parse_durable_destination(location) is None


@pytest.mark.parametrize("environment", ["production", "prod", "staging"])
@pytest.mark.asyncio
async def test_ephemeral_hatch_never_bypasses_production(harness, monkeypatch, environment):
    _, agent, fake, _ = harness
    monkeypatch.setenv("ENV", environment)
    monkeypatch.setenv("DR_ALLOW_EPHEMERAL_BACKUP", "true")
    agent.durable_destination = None
    result = await agent.create_backup(components=["configuration"])
    assert result.status == "failed"
    assert not fake.objects


@pytest.mark.parametrize("encrypt", [False, True])
@pytest.mark.asyncio
async def test_real_file_roundtrip_verified_and_restored_without_wrapper(harness, monkeypatch, encrypt):
    from cryptography.fernet import Fernet
    mod, agent, fake, source = harness
    if encrypt:
        monkeypatch.setenv("DR_BACKUP_ENCRYPTION_KEY", Fernet.generate_key().decode())
    result = await agent.create_backup(components=["configuration"])
    assert result.status == "success"
    data = next(iter(fake.objects.values()))
    assert result.verification_hash == hashlib.sha256(data).hexdigest()
    assert result.size_bytes == len(data)
    assert data.startswith(b"PK") is not encrypt
    agent._get_backup_info = AsyncMock(return_value=vars(result))
    assert (await agent.verify_backup_integrity(result.backup_id))["status"] == "verified"
    (source / "config.txt").write_text("changed")
    recovered = await agent.restore_from_backup(result.backup_id, components=["configuration"])
    assert recovered.status == "success"
    assert (source / "config.txt").read_text() == "original"
    assert not (source / "configuration").exists()
    assert not list(Path(mod.DR_STAGING_DIR).iterdir())


@pytest.mark.asyncio
async def test_multiroot_and_single_file_mapping(harness, tmp_path):
    _, agent, _, source = harness
    file = tmp_path / "db.sqlite"
    file.write_bytes(b"sqlite fixture bytes")
    agent.critical_components["configuration"]["paths"].append(str(file))
    result = await agent.create_backup(components=["configuration"])
    assert result.status == "success"
    agent._get_backup_info = AsyncMock(return_value=vars(result))
    (source / "config.txt").unlink()
    file.write_bytes(b"changed")
    recovered = await agent.restore_from_backup(result.backup_id, components=["configuration"])
    assert recovered.status == "success"
    assert file.read_bytes() == b"sqlite fixture bytes"
    assert (source / "config.txt").read_text() == "original"


@pytest.mark.parametrize("failure", ["fail_upload", "fail_download", "corrupt"])
@pytest.mark.asyncio
async def test_storage_failure_not_success_and_staging_clean(harness, failure):
    mod, agent, fake, _ = harness
    setattr(fake, failure, True)
    result = await agent.create_backup(components=["configuration"])
    assert result.status == "failed"
    assert result.location == ""
    assert not list(Path(mod.DR_STAGING_DIR).iterdir())
    agent._update_system_state.assert_not_awaited()


@pytest.mark.parametrize("change", ["bytes", "size", "hash", "key", "location"])
@pytest.mark.asyncio
async def test_corrupt_metadata_or_artifact_never_writes_restore(harness, monkeypatch, change):
    from cryptography.fernet import Fernet
    mod, agent, fake, source = harness
    monkeypatch.setenv("DR_BACKUP_ENCRYPTION_KEY", Fernet.generate_key().decode())
    result = await agent.create_backup(components=["configuration"])
    assert result.status == "success"
    info = vars(result).copy()
    if change == "bytes":
        fake.corrupt = True
    elif change == "size":
        info["size_bytes"] += 1
    elif change == "hash":
        info["verification_hash"] = ""
    elif change == "key":
        monkeypatch.delenv("DR_BACKUP_ENCRYPTION_KEY")
    else:
        info["location"] = info["location"].replace("/dr/", "/elsewhere/")
    agent._get_backup_info = AsyncMock(return_value=info)
    (source / "config.txt").write_text("must remain")
    agent._restore_component = AsyncMock(return_value=True)
    assert (await agent.verify_backup_integrity(result.backup_id))["status"] == "corrupted"
    assert (await agent.restore_from_backup(result.backup_id, components=["configuration"])).status == "failed"
    agent._restore_component.assert_not_awaited()
    assert (source / "config.txt").read_text() == "must remain"
    assert not list(Path(mod.DR_STAGING_DIR).iterdir())


@pytest.mark.parametrize("name", ["configuration/../../escaped", "/tmp/escaped", "configuration/0/../x", "configuration/0/C:x", "configuration/0/a\\b"])
@pytest.mark.asyncio
async def test_zip_path_escape_rejected_before_restore(harness, tmp_path, name):
    _, agent, _, source = harness
    path = tmp_path / "evil.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(name, "evil")
    assert await agent._restore_component("configuration", str(path)) is False
    assert (source / "config.txt").read_text() == "original"


@pytest.mark.asyncio
async def test_zip_symlink_refused(harness, tmp_path):
    _, agent, _, _ = harness
    path = tmp_path / "link.zip"
    with zipfile.ZipFile(path, "w") as archive:
        info = zipfile.ZipInfo("configuration/0/link")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(info, "../../outside")
    with pytest.raises(ValueError):
        agent._validate_archive(str(path))


@pytest.mark.asyncio
async def test_source_symlink_refused(harness, tmp_path):
    _, agent, fake, source = harness
    secret = tmp_path / "outside"
    secret.write_text("not backed up")
    (source / "link").symlink_to(secret)
    result = await agent.create_backup(components=["configuration"])
    assert result.status == "failed"
    assert not fake.objects


@pytest.mark.asyncio
async def test_restore_symlink_does_not_overwrite_outside(harness, tmp_path):
    _, agent, _, source = harness
    result = await agent.create_backup(components=["configuration"])
    agent._get_backup_info = AsyncMock(return_value=vars(result))
    (source / "config.txt").unlink()
    outside = tmp_path / "outside"
    outside.write_text("untouched")
    (source / "config.txt").symlink_to(outside)
    recovered = await agent.restore_from_backup(result.backup_id, components=["configuration"])
    assert recovered.status != "success"
    assert outside.read_text() == "untouched"


@pytest.mark.parametrize("components", [[], ["unknown"]])
@pytest.mark.asyncio
async def test_no_empty_or_unknown_backup_success(harness, components):
    _, agent, fake, _ = harness
    assert (await agent.create_backup(components=components)).status == "failed"
    assert not fake.objects


@pytest.mark.asyncio
async def test_missing_component_and_remote_db_uri_not_claimed_as_backed_up(harness):
    _, agent, fake, _ = harness
    agent.critical_components["configuration"]["paths"] = ["postgresql://user:secret@db/prod"]
    assert (await agent.create_backup(components=["configuration"])).status == "failed"
    assert not fake.objects


@pytest.mark.asyncio
async def test_no_matching_restore_component_is_failure(harness):
    _, agent, _, _ = harness
    result = await agent.create_backup(components=["configuration"])
    agent._get_backup_info = AsyncMock(return_value=vars(result))
    assert (await agent.restore_from_backup(result.backup_id, components=["missing"])).status == "failed"


@pytest.mark.asyncio
async def test_size_ceiling_fails_without_upload(harness, monkeypatch):
    _, agent, fake, _ = harness
    monkeypatch.setenv("DR_BACKUP_MAX_BYTES", "5")
    assert (await agent.create_backup(components=["configuration"])).status == "failed"
    assert not fake.objects


@pytest.mark.asyncio
async def test_missing_hash_file_raises_not_empty_hash(harness, tmp_path):
    _, agent, _, _ = harness
    with pytest.raises(FileNotFoundError):
        await agent._generate_file_hash(str(tmp_path / "missing"))


@pytest.mark.asyncio
async def test_cancelled_download_removes_owned_staging(harness):
    import asyncio
    mod, agent, _, _ = harness
    async def cancelled(*args):
        raise asyncio.CancelledError()
    agent._transfer = cancelled
    with pytest.raises(asyncio.CancelledError):
        await agent._materialize_durable_artifact("s3://private-bucket/dr/b.zip", "0" * 64, "../../bad")
    assert not list(Path(mod.DR_STAGING_DIR).iterdir())


@pytest.mark.parametrize("redis_mode", ["empty", "unavailable"])
@pytest.mark.asyncio
async def test_redis_loss_can_recover_catalog_and_real_bytes(harness, monkeypatch, redis_mode):
    mod, agent, _, source = harness
    result = await agent.create_backup(components=["configuration"])
    assert result.status == "success"
    get = AsyncMock(return_value=None)
    if redis_mode == "unavailable":
        get.side_effect = ConnectionError("redis lost")
    monkeypatch.setattr(mod.redis_manager, "get", get)
    (source / "config.txt").write_text("changed")
    recovered = await agent.restore_from_backup(result.backup_id, components=["configuration"])
    assert recovered.status == "success"
    assert (source / "config.txt").read_text() == "original"
    assert (await agent.verify_backup_integrity(result.backup_id))["status"] == "verified"


@pytest.mark.parametrize("field,value", [("backup_id", "backup_0_deadbeef"), ("location", "s3://other/dr/b.zip"),
                                          ("verification_hash", ""), ("size_bytes", -1), ("components_backed_up", "configuration")])
@pytest.mark.asyncio
async def test_invalid_durable_catalog_never_drives_restore(harness, monkeypatch, field, value):
    import json
    mod, agent, fake, source = harness
    result = await agent.create_backup(components=["configuration"])
    key = "dr/" + result.backup_id + ".json"
    info = json.loads(fake.objects[key])
    info[field] = value
    fake.objects[key] = json.dumps(info).encode()
    monkeypatch.setattr(mod.redis_manager, "get", AsyncMock(return_value=None))
    agent._restore_component = AsyncMock()
    assert (await agent.restore_from_backup(result.backup_id, components=["configuration"])).status == "failed"
    agent._restore_component.assert_not_awaited()
    assert (source / "config.txt").read_text() == "original"


@pytest.mark.asyncio
async def test_metadata_publication_failure_is_not_backup_success(harness):
    _, agent, fake, _ = harness
    upload = fake.upload_file
    def fail_catalog(local, key):
        if key.endswith(".json"):
            return {"status": "error"}
        return upload(local, key)
    fake.upload_file = fail_catalog
    result = await agent.create_backup(components=["configuration"])
    assert result.status == "failed"
    agent._update_system_state.assert_not_awaited()


@pytest.mark.asyncio
async def test_real_worker_finishes_before_cancelled_operation_cleanup(harness):
    import asyncio
    import threading
    mod, agent, fake, _ = harness
    entered = threading.Event()
    release = threading.Event()
    def delayed_download(key, local):
        entered.set()
        assert release.wait(5)
        Path(local).write_bytes(b"worker wrote after cancellation")
        return {"status": "success"}
    fake.download_file = delayed_download
    task = asyncio.create_task(agent._materialize_durable_artifact("s3://private-bucket/dr/b.zip", "0" * 64, "x"))
    assert await asyncio.to_thread(entered.wait, 5)
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not list(Path(mod.DR_STAGING_DIR).iterdir())


@pytest.mark.asyncio
async def test_executable_bit_preserved_but_private_permissions(harness):
    _, agent, _, source = harness
    path = source / "config.txt"
    path.chmod(0o755)
    result = await agent.create_backup(components=["configuration"])
    agent._get_backup_info = AsyncMock(return_value=vars(result))
    path.unlink()
    assert (await agent.restore_from_backup(result.backup_id, components=["configuration"])).status == "success"
    assert stat.S_IMODE(path.stat().st_mode) == 0o700


@pytest.mark.parametrize("variant", ["duplicate", "file_directory", "bad_crc", "truncated"])
def test_archive_structure_rejects_inconsistent_entries(harness, tmp_path, variant):
    _, agent, _, _ = harness
    path = tmp_path / "bad.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("configuration/0/a", b"unique-payload")
        if variant == "duplicate":
            with pytest.warns(UserWarning, match="Duplicate name"):
                archive.writestr("configuration/0/a", b"other")
        if variant == "file_directory":
            archive.writestr("configuration/0/a/b", b"other")
    if variant == "bad_crc":
        path.write_bytes(path.read_bytes().replace(b"unique-payload", b"broken-payload"))
    if variant == "truncated":
        path.write_bytes(path.read_bytes()[:10])
    with pytest.raises((ValueError, zipfile.BadZipFile)):
        agent._validate_archive(str(path))


@pytest.mark.asyncio
async def test_unknown_plan_never_defaults_to_full_restore(harness):
    _, agent, _, _ = harness
    result = await agent.create_backup(components=["configuration"])
    agent._get_backup_info = AsyncMock(return_value=vars(result))
    agent._restore_component = AsyncMock()
    assert (await agent.restore_from_backup(result.backup_id, recovery_plan="typo")).status == "failed"
    agent._restore_component.assert_not_awaited()


@pytest.mark.asyncio
async def test_raw_database_bytes_never_misreported_as_sql_dump(harness):
    _, agent, fake, _ = harness
    agent.critical_components["configuration"]["backup_method"] = "sql_dump"
    assert (await agent.create_backup(components=["configuration"])).status == "failed"
    assert not fake.objects


@pytest.mark.parametrize("method", ["skip", "sql_restore"])
@pytest.mark.asyncio
async def test_unsupported_restore_never_claims_files_recovered(harness, method):
    _, agent, _, source = harness
    result = await agent.create_backup(components=["configuration"])
    agent._get_backup_info = AsyncMock(return_value=vars(result))
    agent._update_system_state.reset_mock()
    agent.critical_components["configuration"]["restore_method"] = method
    recovered = await agent.restore_from_backup(result.backup_id, components=["configuration"])
    assert recovered.status == "failed"
    assert recovered.recovered_components == []
    assert (source / "config.txt").read_text() == "original"
    agent._update_system_state.assert_not_awaited()
