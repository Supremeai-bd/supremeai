"""Reusable idempotent-DDL helpers for Alembic migrations.

কেন (audit 2026-12-07): `detect_new_duplicates.py --check` (exact-clone gate) দেখাল
নতুন migration গুলো index/constraint যোগ করার সময় হুবহু একই `op.execute(
"CREATE INDEX IF NOT EXISTS …")` ব্লক বারবার লিখছে — review-এ একই লজিক দুই জায়গায়,
drift-এর ঝুঁকি। এই ছোট helper-গুলো সেই পুনরাবৃত্তি এক জায়গায় আনে (`--check` আবার সবুজ)।
"""

from __future__ import annotations

import re

from alembic import op

# Postgres identifier — table/index/constraint নাম কখনো raw SQL-এ ইন্টারপোলেট করার
# আগে যাচাই, যাতে migration-এ identifier injection সম্ভব না হয়।
_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _validate(*identifiers: str) -> None:
    for name in identifiers:
        if not _IDENTIFIER_RE.match(name):
            raise ValueError(f"unsafe SQL identifier in migration: {name!r}")


def create_index_if_missing(index_name: str, table_name: str, columns: str) -> None:
    """`CREATE INDEX IF NOT EXISTS` — idempotent (re-run নিরাপদ)।

    `columns` ইচ্ছাকৃতভাবে raw: expression index/`DESC` সাপোর্ট করার জন্য —
    কলার নিজের দায়িত্বে literal SQL দেয়, identifier নয়।
    """
    _validate(index_name, table_name)
    op.execute(f"CREATE INDEX IF NOT EXISTS {index_name} ON public.{table_name} ({columns})")


def drop_index_if_present(index_name: str) -> None:
    """`DROP INDEX IF EXISTS` — downgrade-এ টেবিল-অনুপস্থিতিতেও ব্যর্থ হয় না।"""
    _validate(index_name)
    op.execute(f"DROP INDEX IF EXISTS {index_name}")
