#!/usr/bin/env python
"""
auto_migrate.py
===============
Automatic database migration runner for SupremeAI 2.0.

Runs Alembic migrations to bring the database schema up to date.
Can be used at startup or as part of a CI/CD pipeline.

বাংলা (রিভিউ-ফিক্স): backend→core রিয়োর্গে ``backend/`` ডিরেক্টরি মুছে গেছে —
আগের কোড অন্ধে chdir করে FileNotFoundError-এ মরত (স্ক্রিপ্টটি বাস্তবে চলাই
অসম্ভব ছিল)। এখন প্রজেক্ট রুট/প্রদত্ত ডিরেক্টরি থেকে ``alembic.ini`` খোঁজে:
না পেলে স্পষ্ট বার্তায় fail-loud, পেলে সেই ডিরেক্টরি থেকে ``alembic upgrade head``।
"""

import os
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import sys
from pathlib import Path

_MIGRATION_ROOT = Path(os.getenv("SUPREMEAI_MIGRATION_ROOT", Path(__file__).resolve().parent.parent.parent))


def _find_migration_root() -> Path | None:
    """alembic.ini কোথায়? রুট → scripts/db → env দেওয়া রুট, এই ক্রমে খোঁজে।"""
    candidates = [_MIGRATION_ROOT, _MIGRATION_ROOT / "scripts" / "db", Path.cwd()]
    for candidate in candidates:
        if (candidate / "alembic.ini").is_file():
            return candidate
    return None


def run_migrations() -> None:
    """Run Alembic migrations to upgrade the database to the latest head."""
    migration_root = _find_migration_root()
    if migration_root is None:
        # বাংলা: chdir-crash নয় — সৎ fail-loud। Supabase DDL ফ্লো-তে স্কিমা এখন
        # core/database/supabase_ddl_agents.py সামলায়; alembic না থাকলে এই স্ক্রিপ্ট
        # চালানোর দরকারই নেই।
        print("Error: alembic.ini not found (searched project root, scripts/db, cwd).")
        print("SupremeAI schema now ships via Supabase migrations — this runner is")
        print("only for repos that still carry an Alembic setup (set SUPREMEAI_MIGRATION_ROOT).")
        sys.exit(1)

    os.chdir(migration_root)

    # Run the migration command
    try:
        print("Running database migrations...")
        result = subprocess.run(  # nosec B603 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
            ["alembic", "upgrade", "head"],
            check=True,
            capture_output=True,
            text=True
        )
        print("Migration output:")
        print(result.stdout)
        if result.stderr:
            print("Warnings/Errors:")
            print(result.stderr)
        print("✅ Database migrations completed successfully")
    except subprocess.CalledProcessError as e:
        print(f"❌ Migration failed with exit code {e.returncode}")
        print(f"Stdout: {e.stdout}")
        print(f"Stderr: {e.stderr}")
        raise RuntimeError(f"Database migration failed with exit code {e.returncode}") from e
    except FileNotFoundError as fnf:
        print("❌ Error: 'alembic' command not found. Is Alembic installed?")
        raise RuntimeError("Alembic command not found in environment") from fnf

if __name__ == "__main__":
    run_migrations()
