#!/usr/bin/env python3
"""Automated restore verification — nightly encrypted dump restore drill.

বাংলা (২০২৬-১২-২৯ audit P0/P1 ফিক্স): আগে restore ছিল শুধু runbook-এর
manual openssl+pg_restore ধাপ, আর drill log অনুযায়ী জীবনে একটা drill-ও
হয়নি। এই script সেই drill-টাকে automation বানায়: সর্বশেষ encrypted
nightly dump decrypt করে **ephemeral** Postgres-এ restore করে, আসলেই
টেবিল এসেছে কিনা মেপে evidence JSON লেখে। Nightly workflow
(``ops-maintenance.yml``-এর ``db-restore-verify`` job) এটা প্রতিদিন চালায়।

Safety guard (সবচেয়ে গুরুত্বপূর্ণ অংশ): target DSN অবশ্যই ephemeral হতে
হবে — host ``localhost``/``127.0.0.1``/``::1``/``postgres`` (CI service
নাম) অথবা database নামে ``restore`` থাকতে হবে, **এবং**
``RESTORE_VERIFY_CONFIRM_EPHEMERAL=1`` থাকতে হবে। Guard fail করলে script
decrypt-এর আগেই exit 2 দেয় — production DB-তে ভুল করে restore করার
ঝুঁকি কাঠামোগতভাবে বন্ধ।

Pass-এর সংজ্ঞা (সৎ): pg_restore exit code 0 **অথবা** (Supabase dump-এর
role/ownership জাতীয় পরিচিত error থাকলেও) restored টেবিল সংখ্যা
``--min-tables`` (default 10) ছাড়িয়ে গেলে pass — কিন্তু evidence-এ
``restore_exit_code`` আর ``warnings`` দুটোই লেখা থাকে, লুকানো হয় না।
টেবিল সংখ্যা min-এর নিচে নামলে fail (exit 1)।

Env: ``BACKUP_ENCRYPTION_KEY`` (Infisical থেকে, db-backup-এর একই key),
``RESTORE_VERIFY_DSN``। Plain (decrypted) dump শুধু temp dir-এ থাকে,
কখনো artifact-এ যায় না; evidence JSON-এ কোনো secret/DSN থাকে না।
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PBKDF2_ITER = 200_000
EPHEMERAL_HOSTS = {"localhost", "127.0.0.1", "::1", "postgres"}
# Supabase dump restore-এর সময় এই role গুলো ephemeral instance-এ থাকে না;
# থাকলে pg_restore role-not-exist error দেয়। Best-effort stub বানিয়ে রাখা হয়।
STUB_ROLES = (
    "authenticator",
    "supabase_admin",
    "supabase_auth_admin",
    "supabase_storage_admin",
    "supabase_realtime_admin",
    "service_role",
    "anon",
    "authenticated",
)


class RestoreVerifyError(RuntimeError):
    pass


def parse_target(dsn: str) -> tuple[str, str]:
    """DSN থেকে (host, dbname) — guard ও evidence-এর জন্য (password কখনো নয়)।"""
    parsed = urlparse(dsn)
    host = (parsed.hostname or "").lower()
    dbname = (parsed.path or "").lstrip("/")
    return host, dbname


def is_ephemeral_target(dsn: str) -> bool:
    """Target সত্যিই ephemeral কি না — safety guard-এর প্রাণ।"""
    if not dsn or not dsn.strip():
        return False
    host, dbname = parse_target(dsn)
    if host in EPHEMERAL_HOSTS:
        return True
    return "restore" in dbname.lower()


def confirm_ephemeral(env: dict[str, str]) -> bool:
    return (env.get("RESTORE_VERIFY_CONFIRM_EPHEMERAL") or "").strip() == "1"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def decrypt_cmd(src: Path, dst: Path) -> list[str]:
    return [
        "openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-iter", str(PBKDF2_ITER),
        "-salt", "-pass", "env:BACKUP_ENCRYPTION_KEY", "-in", str(src), "-out", str(dst),
    ]


def stub_roles(dsn: str) -> None:
    """Ephemeral instance-এ Supabase role stub বানায় (best-effort, fail হলে চলবে)।"""
    for role in STUB_ROLES:
        # Role নামগুলো কোডের static tuple থেকে আসে — injection surface নেই।
        subprocess.run(  # nosec B603 B607 - static psql command, role from allowlist
            ["psql", dsn, "-v", "ON_ERROR_STOP=0", "-c", f"CREATE ROLE {role}"],
            check=False, capture_output=True, text=True, timeout=60,
        )


def restored_tables(dsn: str) -> list[str]:
    res = subprocess.run(  # nosec B603 B607 - static psql command
        [
            "psql", dsn, "-tA", "-c",
            (
                "SELECT schemaname || '.' || tablename FROM pg_tables "
                "WHERE schemaname IN ('public','auth') ORDER BY 1"
            ),
        ],
        check=False, capture_output=True, text=True, timeout=120,
    )
    if res.returncode != 0:
        raise RestoreVerifyError(f"psql table listing failed: {res.stderr.strip()[-400:]}")
    return [line.strip() for line in res.stdout.splitlines() if line.strip()]


def run_verify(dump: Path, dsn: str, min_tables: int) -> dict:
    started = datetime.now(UTC)
    host, dbname = parse_target(dsn)
    warnings: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        plain = Path(tmp) / "restore.plain.dump"
        dec = subprocess.run(  # nosec B603 B607 - static openssl command (backup script-এর একই প্যাটার্ন)
            decrypt_cmd(dump, plain), check=False, capture_output=True, text=True, timeout=600,
        )
        if dec.returncode != 0:
            raise RestoreVerifyError(
                "decrypt failed (wrong key or corrupt dump): " + dec.stderr.strip()[-300:]
            )
        dump_tables = None
        listing = subprocess.run(  # nosec B603 B607
            ["pg_restore", "--list", str(plain)], check=False, capture_output=True, text=True, timeout=300,
        )
        if listing.returncode == 0:
            dump_tables = sum(
                1 for line in listing.stdout.splitlines() if " TABLE DATA " in line
            )
        else:
            warnings.append("pg_restore --list failed on decrypted dump")
        stub_roles(dsn)
        restore = subprocess.run(  # nosec B603 B607 - static pg_restore command
            [
                "pg_restore", "--clean", "--if-exists", "--no-owner",
                "--no-privileges", f"--dbname={dsn}", str(plain),
            ],
            check=False, capture_output=True, text=True, timeout=1800,
        )
        restore_exit = restore.returncode
        if restore_exit != 0:
            warnings.append(
                "pg_restore non-zero exit (সাধারণত Supabase role/ownership error): "
                + (restore.stderr or restore.stdout).strip()[-300:]
            )
        tables = restored_tables(dsn)
    finished = datetime.now(UTC)
    passed = len(tables) >= min_tables
    return {
        "kind": "supremeai-restore-verify",
        "version": 1,
        "verified_at": finished.isoformat(),
        "duration_s": round((finished - started).total_seconds(), 1),
        "dump_file": dump.name,
        "dump_sha256": sha256_file(dump),
        "dump_table_data_entries": dump_tables,
        "target_host": host,
        "target_db": dbname,
        "restore_exit_code": restore_exit,
        "restored_table_count": len(tables),
        "restored_tables": tables,
        "min_tables_required": min_tables,
        "warnings": warnings,
        "verdict": "PASS" if passed else "FAIL",
        "commit": os.environ.get("GITHUB_SHA", "local"),
        "run_id": os.environ.get("GITHUB_RUN_ID", ""),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Automated restore verification (ephemeral target only)")
    parser.add_argument("--dump", required=True, help="Encrypted dump file (.enc) from nightly db-backup artifact")
    parser.add_argument("--out", default="restore-evidence", help="Evidence output dir")
    parser.add_argument("--min-tables", type=int, default=10)
    args = parser.parse_args()

    dump = Path(args.dump)
    dsn = os.environ.get("RESTORE_VERIFY_DSN", "")
    # Safety guard আগে — decrypt-এর আগেও নয়, target প্রমাণ হলে তবেই এগোবো।
    if not is_ephemeral_target(dsn):
        host, dbname = parse_target(dsn)
        print(
            f"REFUSING: target host={host!r} db={dbname!r} ephemeral নয় — "
            "production DB-তে restore verify চালানো হবে না।",
            file=sys.stderr,
        )
        return 2
    if not confirm_ephemeral(os.environ):
        print(
            "REFUSING: RESTORE_VERIFY_CONFIRM_EPHEMERAL=1 সেট করা নেই।",
            file=sys.stderr,
        )
        return 2
    if not (os.environ.get("BACKUP_ENCRYPTION_KEY") or "").strip():
        print("REFUSING: BACKUP_ENCRYPTION_KEY missing — decrypt করা যাবে না।", file=sys.stderr)
        return 2
    if not dump.is_file():
        print(f"REFUSING: dump file পাওয়া যায়নি: {dump}", file=sys.stderr)
        return 2

    try:
        evidence = run_verify(dump, dsn, args.min_tables)
    except RestoreVerifyError as exc:
        print(f"RESTORE VERIFY FAILED: {exc}", file=sys.stderr)
        return 1

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "evidence.json").write_text(
        json.dumps(evidence, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(
        f"::notice title=db-restore-verify::{evidence['verdict']} "
        f"tables={evidence['restored_table_count']}/{evidence['min_tables_required']} "
        f"restore_exit={evidence['restore_exit_code']} "
        f"sha256={evidence['dump_sha256'][:12]}"
    )
    return 0 if evidence["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
