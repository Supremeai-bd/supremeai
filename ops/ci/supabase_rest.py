#!/usr/bin/env python3
"""Shared Supabase PostgREST upsert for knowledge ingestion and Rule 13 verifier.

Single implementation of the hygiene-guarded insert-or-merge REST call so the
ingestion pipeline and the decision-record verifier cannot drift apart.
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.parse
import urllib.request

try:
    import _repo_bootstrap  # noqa: F401 — স্ট্যান্ডঅ্যালোন-রান bootstrap (single-path helper, live: ops-maintenance auto-PR জব 2026-12-01)
except ModuleNotFoundError:  # pragma: no cover — package-context (ops.ci.*) import:
    # বাংলা: প্রোডাকশন রানটাইম (core.api.routes.admin_agent_rules) এই মডিউলটাকে
    # ops.ci.* প্যাকেজ-context থেকে ইমপোর্ট করে — তখন ops/ci sys.path-এ নেই,
    # bootstrap অপ্রয়োজনীয়। হার্ড ইমপোর্ট রাখলে router-নিবন্ধন নীরবে বাদ পড়ত।
    pass

from ops.ci.ai_knowledge_exchange import is_clean_knowledge_payload
from ops.ci.ai_memory_write_guard import (
    AI_MEMORY_TABLE,
    assert_ai_memory_write_allowed,
    is_memory_write_target,
)


def rest_upsert(
    url: str,
    key: str,
    table: str,
    row: dict,
    on_conflict: str,
    action: str = "upsert",
    timeout: int = 12,
) -> bool:
    """Insert-or-merge one row after the hygiene guard; True on 2xx."""
    # বাংলা মন্তব্য: সিক্রেট, `.onion` বা প্রম্পট-ইনজেকশন পেলোড থাকলে ডাটাবেসে ইনসার্ট ব্লক করা হয়।
    if not is_clean_knowledge_payload(json.dumps(row, ensure_ascii=False)):
        print(f"::warning::Blocked unsafe payload for Supabase table {table}", file=sys.stderr)
        return False
    # বাংলা মন্তব্য: #1561 — verified AI memory-তে লেখা কেবল অনুমোদিত পাইপলাইনের হাতে; অজানা caller fail-closed ব্লক।
    if table == AI_MEMORY_TABLE:
        try:
            assert_ai_memory_write_allowed()
        except PermissionError as err:
            print(f"::warning::Blocked unapproved write into {table}: {err}", file=sys.stderr)
            return False
    endpoint = f"{url.rstrip('/')}/rest/v1/{urllib.parse.quote(table)}?on_conflict={on_conflict}"
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(row).encode("utf-8"),
        headers={
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Prefer": "resolution=merge-duplicates,return=representation",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310 - urlopen with env/config-owned https URL from repo SSOT (fixed scheme)
            return resp.status in (200, 201)
    except urllib.error.HTTPError as err:
        body = err.read().decode("utf-8", errors="replace")
        print(f"::warning::Supabase {action} into {table} failed ({err.code}): {body[:300]}", file=sys.stderr)
        return False
    except Exception as err:
        print(f"::warning::Supabase connection error: {err}", file=sys.stderr)
        return False

def rest_json(
    url: str,
    key: str,
    method: str,
    path: str,
    payload: dict | None = None,
    timeout: int = 10,
) -> list | dict:
    """Generic PostgREST JSON call (GET/POST/PATCH) returning parsed JSON.

    Raises urllib.error.HTTPError / OSError on failure - callers map errors
    to their own context (HTTPException for routes, warnings for CI jobs).
    """
    # বাংলা মন্তব্য: #1561 — verified AI memory-তে POST/PATCH/PUT কেবল অনুমোদিত লেখকের জন্য; GET (read) মুক্ত।
    if is_memory_write_target(path, method):
        assert_ai_memory_write_allowed()
    req = urllib.request.Request(
        f"{url.rstrip('/')}/rest/v1/{path}",
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Prefer": "return=representation",
        },
        method=method,
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310 - urlopen with env/config-owned https URL from repo SSOT (fixed scheme)
        body = resp.read().decode("utf-8", errors="replace")
        return json.loads(body) if body.strip() else []
