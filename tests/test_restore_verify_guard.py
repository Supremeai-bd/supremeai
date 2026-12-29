"""Restore-verify safety guard (২০২৬-১২-২৯ audit P0/P1) — production DSN refuse।

``ops/backup/restore_verify.py``-এর সবচেয়ে গুরুত্বপূর্ণ আচরণ: target
ephemeral প্রমাণ না হলে decrypt-এর আগেই refuse করা। এই টেস্টগুলো কোনো
Postgres ছাড়াই চলে — শুধু guard logic যাচাই করে।
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location(
    "restore_verify", _REPO / "ops" / "backup" / "restore_verify.py"
)
rv = importlib.util.module_from_spec(_SPEC)
sys.modules["restore_verify"] = rv
_SPEC.loader.exec_module(rv)


PROD_DSN = (
    "postgresql://postgres.abcdef:secret@aws-0-ap-south-1.pooler.supabase.com:6543/postgres"
)


@pytest.mark.parametrize(
    "dsn,expected",
    [
        (PROD_DSN, False),
        ("postgresql://postgres:postgres@db.supabase.co:5432/postgres", False),
        ("postgresql://restore:pw@localhost:5432/restore_verify", True),
        ("postgresql://restore:pw@127.0.0.1:5432/restore_verify", True),
        ("postgresql://restore:pw@[::1]:5432/restore_verify", True),
        ("postgresql://restore:pw@postgres:5432/restore_verify", True),
        ("postgresql://user:pw@somehost.example.com:5432/my_restore_drill", True),
        ("postgresql://user:pw@somehost.example.com:5432/appdb", False),
        ("", False),
        ("not-a-dsn", False),
    ],
)
def test_is_ephemeral_target(dsn, expected):
    assert rv.is_ephemeral_target(dsn) is expected


def test_parse_target_never_exposes_password():
    host, dbname = rv.parse_target(PROD_DSN)
    assert host == "aws-0-ap-south-1.pooler.supabase.com"
    assert dbname == "postgres"


def test_main_refuses_production_dsn_before_decrypt(monkeypatch, tmp_path):
    monkeypatch.setenv("RESTORE_VERIFY_DSN", PROD_DSN)
    monkeypatch.setenv("RESTORE_VERIFY_CONFIRM_EPHEMERAL", "1")
    monkeypatch.setenv("BACKUP_ENCRYPTION_KEY", "dummy")
    monkeypatch.setattr(
        sys, "argv", ["restore_verify.py", "--dump", str(tmp_path / "x.enc")]
    )
    assert rv.main() == 2


def test_main_refuses_without_ephemeral_confirmation(monkeypatch, tmp_path):
    monkeypatch.setenv(
        "RESTORE_VERIFY_DSN", "postgresql://restore:pw@localhost:5432/restore_verify"
    )
    monkeypatch.delenv("RESTORE_VERIFY_CONFIRM_EPHEMERAL", raising=False)
    monkeypatch.setenv("BACKUP_ENCRYPTION_KEY", "dummy")
    monkeypatch.setattr(
        sys, "argv", ["restore_verify.py", "--dump", str(tmp_path / "x.enc")]
    )
    assert rv.main() == 2


def test_main_refuses_without_backup_key(monkeypatch, tmp_path):
    monkeypatch.setenv(
        "RESTORE_VERIFY_DSN", "postgresql://restore:pw@localhost:5432/restore_verify"
    )
    monkeypatch.setenv("RESTORE_VERIFY_CONFIRM_EPHEMERAL", "1")
    monkeypatch.delenv("BACKUP_ENCRYPTION_KEY", raising=False)
    dump = tmp_path / "x.enc"
    dump.write_bytes(b"dummy")
    monkeypatch.setattr(sys, "argv", ["restore_verify.py", "--dump", str(dump)])
    assert rv.main() == 2


def test_decrypt_cmd_matches_backup_encryption():
    """Decrypt প্যারামিটার db-backup-এর encrypt-এর সাথে হুবহু মিলতে হবে।"""
    cmd = rv.decrypt_cmd(Path("a.enc"), Path("a.dump"))
    assert cmd[:3] == ["openssl", "enc", "-d"]
    assert "-aes-256-cbc" in cmd
    assert str(rv.PBKDF2_ITER) in cmd
    assert "env:BACKUP_ENCRYPTION_KEY" in cmd
