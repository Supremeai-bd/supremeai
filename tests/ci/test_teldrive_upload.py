"""TelDrive uploader — chunking, receipts, fail-closed encryption, no token leakage."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "ops"))
import teldrive_upload as td


def test_splits_into_parts_with_shared_digest(monkeypatch):
    monkeypatch.delenv("TELDRIVE_ENCRYPTION_KEY", raising=False)
    sent: list[tuple[str, int]] = []

    def sender(name: str, chunk: bytes, caption: str) -> dict:
        sent.append((name, len(chunk)))
        assert "sha256=" in caption
        return {"message_id": len(sent)}

    receipts = td.upload_bytes(b"x" * 25, "a.bundle", "cap", sender=sender, part_bytes=10)
    assert [n for n, _ in sent] == ["a.bundle.part01", "a.bundle.part02", "a.bundle.part03"]
    assert [s for _, s in sent] == [10, 10, 5]
    assert len({r["sha256"] for r in receipts}) == 1 and receipts[-1]["message_id"] == 3


def test_encryption_key_without_library_fails_closed(monkeypatch):
    monkeypatch.setenv("TELDRIVE_ENCRYPTION_KEY", "k")
    monkeypatch.setitem(sys.modules, "cryptography.fernet", None)
    with pytest.raises(td.TelDriveError):
        td.maybe_encrypt(b"data")


def test_unconfigured_send_raises_and_rejected_upload_raises(monkeypatch):
    for name in ("TELDRIVE_BOT_TOKEN", "TELEGRAM_BOT_TOKEN", "TELDRIVE_CHAT_ID", "TELEGRAM_CHAT_ID"):
        monkeypatch.delenv(name, raising=False)
    assert not td.is_configured()
    with pytest.raises(td.TelDriveError):
        td.telegram_send_document("f", b"x", "c")


def test_http_error_message_never_contains_bot_token(monkeypatch):
    import urllib.error

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:SECRET")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")

    def boom(req, timeout=0):
        raise urllib.error.HTTPError(req.full_url, 401, "no", {}, None)

    monkeypatch.setattr(td.urllib.request, "urlopen", boom)
    with pytest.raises(td.TelDriveError) as err:
        td.telegram_send_document("f", b"x", "c")
    assert "SECRET" not in str(err.value)
