"""Shared degrade-gracefully wrappers for ``SupabaseDB`` PostgREST calls.

বাংলা মন্তব্য: supabase_client.py ভাঙার পর একই try/except ব্লক (৮+ লাইন) বহু mixin-এ
হুবহু ছড়িয়ে ছিল — duplicate-regression guard সেটাকে নতুন clone ধরে। তাই এক জায়গায়
আনা হলো, আচরণ অপরিবর্তিত:
  * client না থাকলে → None / [] / False (কোনো কল নয়)
  * কল ফেল করলে → আগের মতোই একই লগ-বার্তা, তারপর None / [] / False — কখনো raise নয়।
``run`` একটি zero-arg callable; ``.table("...")`` চেইনটা caller-এর ফাইলেই inline থাকে,
যাতে test_rls_policy_coverage-এর static ``service_client.table(...)`` চেক অক্ষুণ্ণ থাকে।
"""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from core.monitoring.logging_config import logger


def first_row(client: Any, run: Callable[[], Any]) -> Any | None:
    """Return the first row of ``run()``'s response, or None when unconfigured/failed."""
    if not client:
        return None
    try:
        res = run()
        return res.data[0] if res.data else None
    except Exception as e:
        logger.exception(f"Supabase operation error: {e}")
        return None


def all_rows(client: Any, run: Callable[[], Any]) -> list[dict]:
    """Return every row of ``run()``'s response, or [] when unconfigured/failed."""
    if not client:
        return []
    try:
        res = run()
        return res.data or []  # type: ignore
    except Exception as e:
        logger.exception(f"Supabase operation error: {e}")
        return []


def service_write(client: Any, label: str, run: Callable[[], Any]) -> bool:
    """Run a service-role write; True on success, False (WARNING logged) otherwise."""
    if not client:
        return False
    try:
        run()
        return True
    except Exception as e:
        logger.warning(f"{label} failed: {e}")
        return False


def service_insert(client: Any, label: str, table: str, row: Any, stamp: str) -> bool:
    """Insert ``row`` (copied, ``stamp`` defaulted to now-UTC) via the service client."""
    if not client:
        return False
    payload = dict(row or {})
    payload.setdefault(stamp, datetime.now(UTC).isoformat())
    return service_write(client, label, lambda: client.table(table).insert(payload).execute())


def service_upsert(client: Any, label: str, table: str, row: Any, on_conflict: str) -> bool:
    """Upsert a copy of ``row`` on the given UNIQUE key via the service client."""
    return service_write(
        client,
        label,
        lambda: client.table(table).upsert(dict(row), on_conflict=on_conflict).execute(),
    )


def active_rows_by_priority(client: Any, table: str) -> list[dict]:
    """``is_active`` rows of ``table`` ordered by ascending ``priority`` ([] on failure)."""
    return all_rows(
        client,
        lambda: client.table(table)
        .select("*")
        .eq("is_active", True)
        .order("priority", desc=False)
        .execute(),
    )
