#!/usr/bin/env python3
"""Forensic schema TTL cleanup (Issue #1193 / #1047, cross-repo synced).

বাংলা মন্তব্য: ঘটনা-তদন্তের সময় `forensics_YYYYMMDD` স্কিমা তৈরি হয় (উদাহরণ:
`forensics_20261124.onion_incident_archive` — ৪৭টি উৎস-টেবিল থেকে একটি করে
সারির স্ন্যাপশট, browser_credentials/user_keys/sso_sessions/wallets সহ)।
তদন্ত শেষেও সেগুলো কখনো মোছা হতো না — কোনো TTL নীতি ছিল না, যা একটি কমপ্লায়েন্স
ঝুঁকি (অনির্দিষ্টকাল PII/credential স্ন্যাপশট সংরক্ষণ)।

RPC-first প্যাটার্ন (core/ai_memory/retention.py অনুসরণ করে): canonical
বাস্তবায়ন হলো `fn_drop_expired_forensic_schemas` SQL ফাংশন
(core/database/supabase/forensic_schema_retention.sql) — SECURITY DEFINER,
service_role-মালিকানাধীন, শুধু মেটাডেটা (স্কিমার নাম/টেবিল-সংখ্যা/বয়স) ফেরত
দেয়, কখনো row payload নয়।

Usage:
    python3 scripts/ops/forensic_schema_retention.py [--ttl-days N] [--dry-run]

Env:
    SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY — required unless --dry-run.
    FORENSIC_SCHEMA_RETENTION_DAYS — default TTL (overridden by --ttl-days).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

DEFAULT_RETENTION_DAYS = 30
RPC_NAME = "fn_drop_expired_forensic_schemas"


def get_retention_days(explicit: int | None) -> int:
    """Resolve the TTL: --ttl-days > env > default. Fail closed on garbage."""
    if explicit is not None:
        days = explicit
    else:
        raw = os.getenv("FORENSIC_SCHEMA_RETENTION_DAYS")
        if raw is None or raw == "":
            return DEFAULT_RETENTION_DAYS
        try:
            days = int(raw)
        except ValueError as exc:
            raise ValueError(
                f"FORENSIC_SCHEMA_RETENTION_DAYS must be an integer (got {raw!r})"
            ) from exc
    if days < 1:
        raise ValueError(f"retention days must be >= 1 (got {days})")
    return days


def run_cleanup(days: int, *, url: str, key: str, timeout: int = 15) -> list[dict]:
    """Call the RPC; return the list of {dropped_schema, table_count, schema_age_days}.

    Raises on any transport/HTTP failure — a cleanup that could not run must
    not be silently treated as "nothing to clean" (same honesty rule as
    core/ai_memory/retention.py).
    """
    endpoint = f"{url.rstrip('/')}/rest/v1/rpc/{RPC_NAME}"
    req = urllib.request.Request(
        endpoint,
        data=json.dumps({"p_days": days}).encode("utf-8"),
        headers={
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310 - urlopen with env/config-owned https URL from repo SSOT (fixed scheme)
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as err:
        detail = err.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"forensic schema retention RPC failed: HTTP {err.code}: {detail}") from err
    result = json.loads(body) if body else []
    if not isinstance(result, list):
        raise RuntimeError(f"unexpected RPC response shape: {result!r}")
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ttl-days", type=int, default=None, help="Override retention TTL in days")
    ap.add_argument("--dry-run", action="store_true", help="Report what would run; make no RPC call")
    args = ap.parse_args()

    try:
        days = get_retention_days(args.ttl_days)
    except ValueError as exc:
        print(f"::error::{exc}", file=sys.stderr)
        return 1

    if args.dry_run:
        print(f"[dry-run] would call {RPC_NAME}(p_days={days}) — no RPC made")
        return 0

    url = os.getenv("SUPABASE_URL")
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    if not url or not key:
        print("::error::SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY not configured", file=sys.stderr)
        return 1

    try:
        dropped = run_cleanup(days, url=url, key=key)
    except (RuntimeError, OSError) as exc:
        print(f"::error::{exc}", file=sys.stderr)
        return 1

    if not dropped:
        print(f"forensic schema retention: nothing older than {days}d — nothing dropped")
        return 0

    for row in dropped:
        print(
            f"🧹 dropped {row['dropped_schema']} "
            f"(tables={row['table_count']}, age_days={row['schema_age_days']})"
        )
    print(f"forensic schema retention: dropped {len(dropped)} expired schema(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
