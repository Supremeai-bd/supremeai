#!/usr/bin/env python3
"""
Verify pgvector extension and vector tables on the target PostgreSQL / Supabase instance.

বাংলা মন্তব্য (auto-adaptive): আগে টেবিল-তালিকা হার্ডকোড ছিল
["ai_memory", "knowledge_base", "knowledge_chunks"] — নতুন embedding টেবিল
যোগ বা rename হলে তালিকা নিঃশব্দে পিছিয়ে পড়ত। এখন information_schema থেকে
সব vector-ধারী কলাম live আবিষ্কৃত হয় (lib.auto_adaptive.pg_vector_columns) —
তালিকা আর কখনো পুরনো হয় না।

Usage:
    python scripts/db/verify_pgvector.py [--dsn DATABASE_URL]

Environment:
    SUPREMEAI_EXPECTED_VECTOR_TABLES  কমা-বিভক্ত টেবিল নাম — strict মোড;
                                      যেগুলো অবশ্যই থাকতে হবে (না থাকলে FAIL)।
                                      না দিলে সম্পূর্ণ ডাইনামিক (discovery-only)।
"""

from __future__ import annotations

import argparse
import importlib
import importlib.util
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # scripts/
from lib.auto_adaptive import env_list, pg_vector_columns


def _load_postgres_driver():
    """Load the first supported PostgreSQL driver that is installed."""
    for module_name in ("psycopg2", "psycopg"):
        if importlib.util.find_spec(module_name) is not None:
            return importlib.import_module(module_name)
    sys.exit("Missing dependency: psycopg2-binary or psycopg required.")


_postgres = _load_postgres_driver()


def get_connection(dsn: str):
    return _postgres.connect(dsn, connect_timeout=5)


def verify_pgvector(dsn: str) -> bool:
    print("[INFO] Connecting to database to verify pgvector...")
    try:
        conn = get_connection(dsn)
    except Exception as e:
        print(f"[ERROR] Failed to connect to database: {e}")
        return False

    all_ok = True
    with conn.cursor() as cur:
        # 1. Check vector extension
        cur.execute("SELECT extname, extversion FROM pg_extension WHERE extname = 'vector';")
        ext = cur.fetchone()
        if ext:
            print(f"[OK] pgvector extension is installed: version {ext[1]}")
        else:
            print("[FAIL] pgvector extension is NOT installed in pg_extension!")
            all_ok = False

        # 2. Vector টেবিল — live discovery (হার্ডকোড তালিকা নয়)
        vector_cols = pg_vector_columns(cur)
        seen_tables: set[str] = set()
        if vector_cols:
            print(f"[OK] Discovered {len(vector_cols)} vector column(s) via information_schema:")
            for col in vector_cols:
                print(f"     -> {col['table']}.{col['column']} ({col['type']})")
                seen_tables.add(col["table"])
        else:
            # বাংলা: পুরনো চুক্তি বজায় — migration এখনো না চললে optional INFO, FAIL নয়।
            print("[INFO] No vector-typed columns discovered yet (migrations may not have run).")

        # 2b. Strict মোড — operator pin করলে সেই টেবিলগুলো অবশ্যই থাকতে হবে
        expected_tables = env_list("SUPREMEAI_EXPECTED_VECTOR_TABLES")
        for table in expected_tables:
            if table in seen_tables:
                print(f"[OK] Expected table '{table}' present.")
            else:
                print(f"[FAIL] Expected table '{table}' has no vector column (SUPREMEAI_EXPECTED_VECTOR_TABLES)!")
                all_ok = False

        # 3. Check HNSW / IVFFLAT indexes
        cur.execute(
            """
            SELECT indexname, indexdef
            FROM pg_indexes
            WHERE indexdef ILIKE '%hnsw%' OR indexdef ILIKE '%ivfflat%';
            """
        )
        indexes = cur.fetchall()
        if indexes:
            print(f"[OK] Found {len(indexes)} vector index(es):")
            for idx in indexes:
                print(f"     -> {idx[0]}")
        else:
            print("[INFO] No HNSW or IVFFLAT vector indexes found.")

    conn.close()
    return all_ok


def main():
    parser = argparse.ArgumentParser(description="Verify pgvector on Postgres/Supabase")
    parser.add_argument("--dsn", default=None, help="Postgres connection DSN")
    args = parser.parse_args()

    dsn = args.dsn
    if not dsn:
        try:
            sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "backend")))
            from apps.core.config import settings

            dsn = (
                getattr(settings, "supabase_database_url_writer", None)
                or getattr(settings, "supabase_database_url", None)
            )
        except Exception:
            dsn = os.getenv("SUPABASE_DATABASE_URL_WRITER")

    if not dsn:
        print("[WARN] No database URL available. Skipping live check (exit 0).")
        sys.exit(0)

    ok = verify_pgvector(dsn)
    if not ok:
        sys.exit(1)
    print("[SUCCESS] pgvector verification completed successfully.")


if __name__ == "__main__":
    main()
