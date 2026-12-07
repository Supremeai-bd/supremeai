"""StateGraph checkpoint backends (issue #1796 ধাপ ১ — durable long-task readiness).

দুটি backend, একই contract (sync `save_graph_state` / `load_graph_state` —
`CompiledGraph._save_checkpoint` ও `CompiledGraph.resume` যেভাবে ডাকে):

- :class:`InMemoryGraphCheckpointer` — আগের আচরণ (#1789): per-process, শুধু
  সর্বশেষ `max_runs` রান, restart হলে হারায়। Default (zero behavior change)।
- :class:`SupabaseGraphCheckpointer` — durable: `public.graph_checkpoints`
  table-এ per-run শেষ snapshot (migration:
  `core/database/migrations/20261207_graph_checkpoints.sql`)। Postgres
  unavailable হলে fail-open: সতর্কবার্তা লগ + রান চলতে থাকে — checkpoint
  ব্যর্থতা কখনো execution ভাঙবে না (in-memory semantics-এর সাথে সামঞ্জস্য)।

Selection: :func:`build_graph_checkpointer` —
`SUPREMEAI_GRAPH_CHECKPOINT_BACKEND=memory|supabase|auto` (default `auto`:
Postgres configured হলে supabase, নইলে memory)।
Backend নির্বাচন runtime env-প্যাটার্ন (`SUPREMEAI_SANDBOX_PROVIDER`-এর মতো)।

বাংলা নোট: এই module ভারী dependency import করে না — `pooled_pg` প্রতিটি
method-এর ভেতরে lazily import হয়, তাই `import core.runs.graph_checkpointer`
শুধু এই module-এর জন্য দামি কিছুই টানে না।
"""

from __future__ import annotations

import os
from collections import deque
from typing import Any

from core.monitoring.logging_config import logger

#: বাংলা: in-memory backend-এ সর্বোচ্চ কত রানের checkpoint থাকবে (512MB compliance)。
_DEFAULT_MEMORY_RUNS = 100

_UPSERT_SQL = (
    "INSERT INTO public.graph_checkpoints (run_id, node, state, step_index) "
    "VALUES (%s, %s, %s::jsonb, %s) "
    "ON CONFLICT (run_id) DO UPDATE SET node = EXCLUDED.node, "
    "state = EXCLUDED.state, step_index = EXCLUDED.step_index, updated_at = now()"
)


class InMemoryGraphCheckpointer:
    """Bounded in-memory checkpoint store (original #1789 behavior)।

    বাংলা: প্রতি node-transition-এ state snapshot রাখে; মেমরি-সীমা মানতে
    শুধু সর্বশেষ `max_runs` রানের checkpoint থাকে (পুরোনোগুলো evict)।
    """

    def __init__(self, max_runs: int = _DEFAULT_MEMORY_RUNS) -> None:
        self._store: dict[str, dict[str, Any]] = {}
        self._order: deque[str] = deque()
        self._max_runs = max_runs

    def save_graph_state(
        self, run_id: str, node: str, state: dict[str, Any], step_index: int = 0
    ) -> None:
        self._store[run_id] = {
            "node": node,
            "state": dict(state),
            "step_index": step_index,
        }
        self._order.append(run_id)
        while len(self._order) > self._max_runs:
            old = self._order.popleft()
            self._store.pop(old, None)

    def load_graph_state(self, run_id: str) -> dict[str, Any] | None:
        record = self._store.get(run_id)
        return dict(record["state"]) if record else None


class SupabaseGraphCheckpointer:
    """Durable checkpointer — Postgres/Supabase-backed (pooled_pg, sync API)।

    বাংলা: `pooled_pg` একটি sync wrapper (psycopg2 pool) — `CompiledGraph`
    যেভাবে sync ডাকে সেভাবেই বসে যায়, ইঞ্জিন বদলানোর দরকার নেই। একটি
    upsert/query প্রতি node-transition — লেটেন্সি-বাজেট ছোট; আর fail-open
    চুক্তি অনুযায়ী DB না থাকলেও রান চলবে (শুধু resume পাওয়া যাবে না)।
    """

    def save_graph_state(
        self, run_id: str, node: str, state: dict[str, Any], step_index: int = 0
    ) -> None:
        try:
            from core.persistence import pooled_pg

            if not pooled_pg.is_configured():
                logger.warning(
                    "[GraphCheckpointer] Postgres not configured — checkpoint for run %s dropped (fail-open)",
                    run_id,
                )
                return
            payload = _serialize_state(state)
            pooled_pg.execute(_UPSERT_SQL, (run_id, node, payload, int(step_index)))
        except Exception as exc:  # fail-open — checkpoint ব্যর্থতা রান ভাঙবে না
            logger.warning(
                "[GraphCheckpointer] save failed for run %s (fail-open): %s", run_id, exc
            )

    def load_graph_state(self, run_id: str) -> dict[str, Any] | None:
        try:
            from core.persistence import pooled_pg

            if not pooled_pg.is_configured():
                logger.warning(
                    "[GraphCheckpointer] Postgres not configured — no checkpoint for run %s",
                    run_id,
                )
                return None
            rows = pooled_pg.query_dicts(
                "SELECT state FROM public.graph_checkpoints WHERE run_id = %s", (run_id,)
            )
            if not rows:
                return None
            raw = rows[0].get("state")
            # বাংলা: psycopg2 jsonb স্বয়ংক্রিয়ভাবে dict করে দেয়; না করলে পার্স।
            if isinstance(raw, dict):
                return raw
            if isinstance(raw, str):
                import json

                parsed = json.loads(raw)
                return parsed if isinstance(parsed, dict) else None
            return None
        except Exception as exc:  # fail-open
            logger.warning(
                "[GraphCheckpointer] load failed for run %s (fail-open): %s", run_id, exc
            )
            return None


def _serialize_state(state: dict[str, Any]) -> str:
    """State → JSON string; JSON-unserializable মান str() fallback (state dict-এ
    `raw` ফলাফল থাকতে পারে — যেখানে provider নন-প্রিমিটিভ মান দিতে পারে)।"""
    import json

    try:
        return json.dumps(state, ensure_ascii=False)
    except (TypeError, ValueError):
        return json.dumps(state, ensure_ascii=False, default=str)


def build_graph_checkpointer() -> Any:
    """`SUPREMEAI_GRAPH_CHECKPOINT_BACKEND` অনুযায়ী checkpointer নির্বাচন।

    বাংলা: স্পষ্ট env (`memory`|`supabase`) সবসময় সম্মান করা হয়। Env
    অনুপস্থিত হলে **auto**: Postgres কনফিগার থাকলে durable supabase
    backend (production-এ operator-এর আলাদা flag ছাড়াই টেকসই checkpoint),
    না থাকলে memory — কখনো নীরব ভুল নয়, প্রতিটি fallback-এ warning log।
    """
    backend = (os.getenv("SUPREMEAI_GRAPH_CHECKPOINT_BACKEND") or "auto").strip().lower()
    if backend == "auto":
        try:
            from core.persistence import pooled_pg

            if pooled_pg.is_configured():
                logger.info(
                    "[GraphCheckpointer] auto backend: Postgres configured — "
                    "using durable Supabase checkpoints"
                )
                return SupabaseGraphCheckpointer()
        except Exception as exc:
            logger.warning("[GraphCheckpointer] auto backend check failed (%s) — memory", exc)
        return InMemoryGraphCheckpointer()
    if backend == "supabase":
        try:
            from core.persistence import pooled_pg

            if pooled_pg.is_configured():
                return SupabaseGraphCheckpointer()
            logger.warning(
                "[GraphCheckpointer] SUPREMEAI_GRAPH_CHECKPOINT_BACKEND=supabase but Postgres "
                "is not configured — falling back to in-memory checkpoints (honest fallback)"
            )
        except Exception as exc:
            logger.warning(
                "[GraphCheckpointer] supabase backend unavailable (%s) — in-memory fallback", exc
            )
    return InMemoryGraphCheckpointer()
