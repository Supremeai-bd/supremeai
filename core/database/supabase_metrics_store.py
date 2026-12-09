"""``SupabaseDB`` repository methods: Sprint 2 persistent learning store: learning/feedback events, provider/skill metrics, fitness snapshots, improvement proposals/runs.

Split verbatim out of ``supabase_client.py`` (line-budget hotspot); behaviour unchanged.
``SupabaseDB`` inherits this mixin. The retry decorator is applied HERE because
``_apply_retries_to_public_methods`` only walks a class's own ``vars()`` — without it
these methods would silently lose the retry/degrade wrapper they had in ``SupabaseDB``.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from core.monitoring.logging_config import logger

from .supabase_retry import _apply_retries_to_public_methods


@_apply_retries_to_public_methods
class MetricsStoreMixin:
    """Mixin — relies on ``SupabaseDB`` for ``client``/``service_client``."""

    client: Any
    service_client: Any

    # =========================================================================
    # Sprint 2 — Persistent Learning Store repository (PostgREST only, NEVER
    # SQLAlchemy). All writes go through service_client (service_role, RLS
    # bypass) exactly like evolution_logs. Every method degrades gracefully:
    # on failure it logs a WARNING and returns None/False/[] — never raises
    # into the caller. PRIVACY: rows contain hashes/categories/metrics only.
    # =========================================================================

    def append_learning_event(self, event: dict[str, Any]) -> bool:
        """Insert a single learning_events row. Returns True on success."""
        client = self.service_client
        if not client:
            return False
        row = dict(event or {})
        row.setdefault("ts", datetime.now(UTC).isoformat())
        try:
            client.table("learning_events").insert(row).execute()
            return True
        except Exception as e:
            logger.warning(f"append_learning_event failed: {e}")
            return False

    def append_learning_events(self, events: list[dict[str, Any]]) -> int:
        """Batch-insert learning_events rows in chunks of 100.

        Returns the number of rows successfully appended; a failed chunk is
        logged as WARNING and skipped (never raises into the caller).
        """
        client = self.service_client
        if not client:
            return 0
        rows = [dict(e) for e in (events or []) if isinstance(e, dict)]
        if not rows:
            return 0
        inserted = 0
        chunk_size = 100
        for start in range(0, len(rows), chunk_size):
            chunk = rows[start : start + chunk_size]
            try:
                response = (
                    client.table("learning_events")
                    .upsert(chunk, on_conflict="event_id", ignore_duplicates=True)
                    .execute()
                )
                # PostgREST may omit ignored duplicates from the response. Count
                # only rows actually returned so the caller retries anything not
                # durably accepted instead of dropping it.
                accepted = getattr(response, "data", None)
                inserted += len(accepted) if isinstance(accepted, list) else len(chunk)
            except Exception as e:
                logger.warning(f"append_learning_events chunk ({len(chunk)} rows) failed: {e}")
        return inserted

    def get_learning_events(
        self,
        limit: int = 100,
        hours: int | None = None,
        provider: str | None = None,
        task_type: str | None = None,
        error_hash: str | None = None,
    ) -> list[dict[str, Any]]:
        """Read learning_events (service_client; RLS bypass) newest-first."""
        client = self.service_client
        if not client:
            return []
        try:
            query = client.table("learning_events").select("*")
            if hours is not None:
                cutoff = (datetime.now(UTC) - timedelta(hours=hours)).isoformat()
                query = query.gte("ts", cutoff)
            if provider:
                query = query.eq("provider", provider)
            if task_type:
                query = query.eq("task_type", task_type)
            if error_hash:
                query = query.eq("error_hash", error_hash)
            res = query.order("ts", desc=True).limit(limit).execute()
            return res.data or []  # type: ignore
        except Exception as e:
            logger.warning(f"get_learning_events failed: {e}")
            return []

    def append_feedback_event(self, feedback: dict[str, Any]) -> bool:
        """Insert a single feedback_events row (categorical feedback only)."""
        client = self.service_client
        if not client:
            return False
        row = dict(feedback or {})
        row.setdefault("ts", datetime.now(UTC).isoformat())
        try:
            client.table("feedback_events").insert(row).execute()
            return True
        except Exception as e:
            logger.warning(f"append_feedback_event failed: {e}")
            return False

    def get_feedback_events(
        self, limit: int = 100, hours: int | None = None
    ) -> list[dict[str, Any]]:
        client = self.service_client
        if not client:
            return []
        try:
            query = client.table("feedback_events").select("*")
            if hours is not None:
                cutoff = (datetime.now(UTC) - timedelta(hours=hours)).isoformat()
                query = query.gte("ts", cutoff)
            res = query.order("ts", desc=True).limit(limit).execute()
            return res.data or []  # type: ignore
        except Exception as e:
            logger.warning(f"get_feedback_events failed: {e}")
            return []

    def upsert_provider_metric(self, row: dict[str, Any]) -> bool:
        """Upsert into provider_metrics on UNIQUE (window_start, provider, model)."""
        client = self.service_client
        if not client:
            return False
        try:
            client.table("provider_metrics").upsert(
                dict(row), on_conflict="window_start,provider,model"
            ).execute()
            return True
        except Exception as e:
            logger.warning(f"upsert_provider_metric failed: {e}")
            return False

    def get_provider_metrics(self, hours: int = 24) -> list[dict[str, Any]]:
        client = self.service_client
        if not client:
            return []
        try:
            cutoff = (datetime.now(UTC) - timedelta(hours=hours)).isoformat()
            res = (
                client.table("provider_metrics")
                .select("*")
                .gte("window_start", cutoff)
                .order("window_start", desc=True)
                .execute()
            )
            return res.data or []  # type: ignore
        except Exception as e:
            logger.warning(f"get_provider_metrics failed: {e}")
            return []

    def upsert_skill_metric(self, row: dict[str, Any]) -> bool:
        """Upsert into skill_metrics on UNIQUE (window_start, skill_id)."""
        client = self.service_client
        if not client:
            return False
        try:
            client.table("skill_metrics").upsert(
                dict(row), on_conflict="window_start,skill_id"
            ).execute()
            return True
        except Exception as e:
            logger.warning(f"upsert_skill_metric failed: {e}")
            return False

    def append_fitness_snapshot(self, row: dict[str, Any]) -> bool:
        client = self.service_client
        if not client:
            return False
        snapshot = dict(row or {})
        snapshot.setdefault("ts", datetime.now(UTC).isoformat())
        try:
            client.table("fitness_snapshots").insert(snapshot).execute()
            return True
        except Exception as e:
            logger.warning(f"append_fitness_snapshot failed: {e}")
            return False

    def get_fitness_snapshots(
        self, subject_type: str, subject_id: str, limit: int = 50
    ) -> list[dict[str, Any]]:
        client = self.service_client
        if not client:
            return []
        try:
            res = (
                client.table("fitness_snapshots")
                .select("*")
                .eq("subject_type", subject_type)
                .eq("subject_id", subject_id)
                .order("ts", desc=True)
                .limit(limit)
                .execute()
            )
            return res.data or []  # type: ignore
        except Exception as e:
            logger.warning(f"get_fitness_snapshots failed: {e}")
            return []

    def insert_improvement_proposal(self, row: dict[str, Any]) -> str | None:
        """Insert an improvement_proposals row; returns the new id as str."""
        client = self.service_client
        if not client:
            return None
        proposal = dict(row or {})
        proposal.setdefault("created_at", datetime.now(UTC).isoformat())
        proposal.setdefault("updated_at", proposal["created_at"])
        try:
            res = client.table("improvement_proposals").insert(proposal).execute()
            if res.data:
                return str(res.data[0].get("id"))
            return None
        except Exception as e:
            logger.warning(f"insert_improvement_proposal failed: {e}")
            return None

    def update_improvement_proposal_status(
        self,
        proposal_id: int | str,
        status: str,
        reviewed_by: str | None = None,
    ) -> bool:
        client = self.service_client
        if not client:
            return False
        update: dict[str, Any] = {
            "status": status,
            "updated_at": datetime.now(UTC).isoformat(),
        }
        if reviewed_by is not None:
            update["reviewed_by"] = reviewed_by
        try:
            client.table("improvement_proposals").update(update).eq("id", proposal_id).execute()
            return True
        except Exception as e:
            logger.warning(f"update_improvement_proposal_status failed: {e}")
            return False

    def insert_improvement_run(self, row: dict[str, Any]) -> bool:
        client = self.service_client
        if not client:
            return False
        run = dict(row or {})
        run.setdefault("created_at", datetime.now(UTC).isoformat())
        try:
            client.table("improvement_runs").insert(run).execute()
            return True
        except Exception as e:
            logger.warning(f"insert_improvement_run failed: {e}")
            return False

    def get_improvement_proposals(
        self, status: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        client = self.service_client
        if not client:
            return []
        try:
            query = client.table("improvement_proposals").select("*")
            if status:
                query = query.eq("status", status)
            res = query.order("created_at", desc=True).limit(limit).execute()
            return res.data or []  # type: ignore
        except Exception as e:
            logger.warning(f"get_improvement_proposals failed: {e}")
            return []
