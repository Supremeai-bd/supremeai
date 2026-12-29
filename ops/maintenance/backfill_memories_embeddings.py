#!/usr/bin/env python3
"""Backfill ``public.memories.embedding`` (384-d) for rows saved before the
edge save-path embedding existed.

The edge MCP save path now writes embeddings when Cloudflare Workers AI is
configured. Existing rows still have NULL embeddings, so hybrid search only
uses FTS + recency until this backfill runs. It is idempotent: it selects only
rows with ``embedding IS NULL`` and skips empty content.

Usage:
    # Dry-run (default): show the plan, write nothing
    python ops/maintenance/backfill_memories_embeddings.py

    # Apply
    python ops/maintenance/backfill_memories_embeddings.py --apply

    # Smoke-test a small slice before a full run
    python ops/maintenance/backfill_memories_embeddings.py --apply --limit 25

Requirements:
    - SUPABASE_URL + SUPABASE_SERVICE_ROLE_KEY (service role bypasses RLS)
    - The canonical embedding provider chain from core
      (local sentence-transformers → Cloudflare Workers AI → LiteLLM → hash
      fallback). The hash fallback is deterministic but lexical; rerun after
      configuring a semantic provider so rows can be upgraded.

Safety:
    - Default is dry-run. Writes only happen with ``--apply``.
    - Batched, idempotent, and rate-limited with --sleep between batches.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

# Make ``apps.core`` importable when run from the repo root.
_REPO_ROOT = Path(__file__).resolve().parents[2]
for _path in (str(_REPO_ROOT), str(_REPO_ROOT / "apps")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

try:
    from dotenv import load_dotenv

    load_dotenv(_REPO_ROOT / ".env", override=False)
    load_dotenv(_REPO_ROOT / ".env.local", override=False)
except ImportError:
    pass

import logging

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%SZ",
)
log = logging.getLogger("backfill_memories_embeddings")

BATCH_SIZE_DEFAULT = 50
SLEEP_DEFAULT = 0.5


def get_supabase_client():
    """Return a service-role Supabase client (bypasses RLS)."""
    try:
        from apps.core.config import settings

        url = getattr(settings, "supabase_url", "") or os.environ.get(
            "SUPABASE_URL", ""
        )
    except Exception:
        url = os.environ.get("SUPABASE_URL", "")
    key = (
        os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
        or os.environ.get("SUPABASE_KEY")
        or ""
    )
    if not url or not key:
        log.error(
            "SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required. "
            "Set them in your environment or .env file."
        )
        raise SystemExit(2)
    try:
        from supabase import create_client

        return create_client(url, key)
    except ImportError:
        log.error("pip install supabase is required.")
        raise SystemExit(2)


def fetch_rows(client, offset: int, batch: int) -> list[dict]:
    """Fetch one page of memories whose embedding is still NULL."""
    result = (
        client.table("memories")
        .select("id, content")
        .is_("embedding", "null")
        .order("created_at")
        .range(offset, offset + batch - 1)
        .execute()
    )
    return result.data or []


def embed_content(text: str) -> list[float]:
    """Return a canonical 384-d vector (semantic provider or hash fallback)."""
    from apps.core.knowledge.embeddings import embed_for_pgvector

    return embed_for_pgvector(text, pg_dim=384)


def process_batch(
    client,
    rows: list[dict],
    *,
    dry_run: bool,
) -> tuple[int, int, int]:
    """Embed/update one page. Returns (processed, skipped, failed)."""
    processed = skipped = failed = 0
    if dry_run:
        # বাংলা মন্তব্য: dry-run কখনো embedding provider-কে ফেস করে না
        # (কোটা/বিল ছাড়া শুধু প্ল্যান দেখায়)।
        for row in rows:
            if row.get("id") and (row.get("content") or "").strip():
                processed += 1
            else:
                skipped += 1
        return processed, skipped, 0

    for row in rows:
        row_id = row.get("id")
        text = (row.get("content") or "").strip()
        if not row_id or not text:
            skipped += 1
            continue
        try:
            vector = embed_content(text)
        except Exception as exc:
            # বাংলা মন্তব্য: এক row-এর embedding ব্যর্থ হলে পুরো batch থেমে যাবে না।
            log.error("Row %s: embedding failed: %s", row_id, exc)
            failed += 1
            continue
        if not dry_run:
            try:
                client.table("memories").update({"embedding": vector}).eq(
                    "id", row_id
                ).execute()
            except Exception as exc:
                # বাংলা মন্তব্য: write-এর ভুলে row failed হিসেবে গণনা হবে, বাকি rows চলবে।
                log.error("Row %s: update failed: %s", row_id, exc)
                failed += 1
                continue
        processed += 1
    return processed, skipped, failed


def run(
    client,
    *,
    limit: int = 0,
    batch_size: int = BATCH_SIZE_DEFAULT,
    sleep_s: float = SLEEP_DEFAULT,
    dry_run: bool = True,
) -> dict[str, int]:
    processed = skipped = failed = 0
    offset = 0
    while True:
        rows = fetch_rows(client, offset, batch_size)
        if not rows:
            break
        remaining = limit - processed if limit else None
        if remaining is not None:
            rows = rows[: max(0, remaining)]
        if not rows:
            break
        page_processed, page_skipped, page_failed = process_batch(
            client, rows, dry_run=dry_run
        )
        processed += page_processed
        skipped += page_skipped
        failed += page_failed
        offset += len(rows)
        log.info(
            "offset=%d processed=%d skipped=%d failed=%d",
            offset,
            page_processed,
            page_skipped,
            page_failed,
        )
        if len(rows) < batch_size:
            break
        if limit and processed >= limit:
            break
        time.sleep(sleep_s)
    return {
        "processed": processed,
        "skipped": skipped,
        "failed": failed,
        "dry_run": 1 if dry_run else 0,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Backfill public.memories.embedding (idempotent, dry-run default)."
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write embeddings (default: dry-run, no writes).",
    )
    parser.add_argument(
        "--limit", type=int, default=0, help="Max rows to process (0 = all)."
    )
    parser.add_argument(
        "--batch", type=int, default=BATCH_SIZE_DEFAULT, help="Rows per batch."
    )
    parser.add_argument(
        "--sleep",
        type=float,
        default=SLEEP_DEFAULT,
        help="Seconds to sleep between batches.",
    )
    args = parser.parse_args()

    dry_run = not args.apply
    log.info(
        "=== memories embedding backfill (%s) ===", "DRY RUN" if dry_run else "APPLY"
    )
    if args.limit:
        log.info("Limit: %d rows", args.limit)

    client = get_supabase_client()
    summary = run(
        client,
        limit=args.limit,
        batch_size=max(1, args.batch),
        sleep_s=max(0.0, args.sleep),
        dry_run=dry_run,
    )
    log.info(
        "=== Done === processed=%d skipped=%d failed=%d dry_run=%s",
        summary["processed"],
        summary["skipped"],
        summary["failed"],
        summary["dry_run"],
    )


if __name__ == "__main__":
    main()
