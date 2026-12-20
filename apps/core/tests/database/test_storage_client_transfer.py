"""বাংলা: real StorageClient provider-adapter contract; network/credentials নয়।"""
import importlib
from unittest.mock import MagicMock

import pytest


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("SUPABASE_KEY", raising=False)
    mod = importlib.import_module("core.database.storage_client")
    instance = mod.StorageClient(provider="unconfigured")
    instance._test_logger = MagicMock()
    monkeypatch.setattr(mod, "logger", instance._test_logger)
    return instance


@pytest.mark.parametrize("provider", ["s3", "supabase"])
def test_download_provider_roundtrip(client, tmp_path, provider):
    client.provider = provider
    client.bucket_name = "private-backups"
    path = tmp_path / "download"
    if provider == "s3":
        client.s3_client = MagicMock()
        client.s3_client.download_file.side_effect = lambda b, k, p: path.write_bytes(b"backup")
    else:
        client.supabase_client = MagicMock()
        client.supabase_client.storage.from_.return_value.download.return_value = b"backup"
    result = client.download_file("dr/backup.zip", str(path))
    assert result["status"] == "success"
    assert path.read_bytes() == b"backup"
    if provider == "s3":
        client.s3_client.download_file.assert_called_once_with("private-backups", "dr/backup.zip", str(path))
    else:
        client.supabase_client.storage.from_.assert_called_once_with("private-backups")
        client.supabase_client.storage.from_.return_value.download.assert_called_once_with("dr/backup.zip")


@pytest.mark.parametrize("provider", ["s3", "supabase", "unconfigured"])
def test_provider_failure_not_silent_success_or_secret_leak(client, tmp_path, provider):
    client.provider = provider
    client.s3_client = MagicMock()
    client.supabase_client = MagicMock()
    client.s3_client.download_file.side_effect = RuntimeError("secret-token-must-not-leak")
    client.supabase_client.storage.from_.return_value.download.side_effect = RuntimeError("secret-token-must-not-leak")
    result = client.download_file("dr/backup.zip", str(tmp_path / "download"))
    assert result["status"] == "error"
    if provider != "unconfigured":
        client._test_logger.error.assert_called_once()
    assert "secret-token-must-not-leak" not in str(result) + str(client._test_logger.mock_calls)


@pytest.mark.parametrize("provider", ["s3", "supabase"])
def test_upload_provider_preserves_bucket_contract(client, tmp_path, provider):
    client.provider = provider
    client.bucket_name = "private-backups"
    path = tmp_path / "archive.zip"
    path.write_bytes(b"backup")
    client.s3_client = MagicMock()
    client.supabase_client = MagicMock()
    assert client.upload_file(str(path), "dr/a.zip")["status"] == "success"
    if provider == "s3":
        client.s3_client.upload_file.assert_called_once_with(str(path), "private-backups", "dr/a.zip")
    else:
        client.supabase_client.storage.from_.assert_called_once_with("private-backups")
        assert client.supabase_client.storage.from_.return_value.upload.call_args.args[0] == "dr/a.zip"


@pytest.mark.parametrize("provider", ["s3", "supabase"])
def test_upload_failure_does_not_expose_provider_secret(client, tmp_path, provider):
    client.provider = provider
    path = tmp_path / "archive.zip"
    path.write_bytes(b"backup")
    client.s3_client = MagicMock()
    client.supabase_client = MagicMock()
    client.s3_client.upload_file.side_effect = RuntimeError("secret-token-must-not-leak")
    client.supabase_client.storage.from_.return_value.upload.side_effect = RuntimeError("secret-token-must-not-leak")
    result = client.upload_file(str(path), "dr/a.zip")
    assert result["status"] == "error"
    if provider != "unconfigured":
        client._test_logger.error.assert_called_once()
    assert "secret-token-must-not-leak" not in str(result) + str(client._test_logger.mock_calls)
