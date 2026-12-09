"""``SupabaseDB`` repository methods: task history, skill proposals, feedback, evolution logs, usage metrics, DB skills/guardrails/provider configs.

Split verbatim out of ``supabase_client.py`` (line-budget hotspot); behaviour unchanged.
``SupabaseDB`` inherits this mixin. The retry decorator is applied HERE because
``_apply_retries_to_public_methods`` only walks a class's own ``vars()`` — without it
these methods would silently lose the retry/degrade wrapper they had in ``SupabaseDB``.
"""

from typing import Any

from core.monitoring.logging_config import logger

from .supabase_retry import _apply_retries_to_public_methods


@_apply_retries_to_public_methods
class LearningStoreMixin:
    """Mixin — relies on ``SupabaseDB`` for ``client``/``service_client``."""

    client: Any
    service_client: Any

    # --- Evolution / Self-Evolution Persistence ---
    def insert_task_history(
        self,
        task: str,
        approach: str,
        result: str,
        success: bool,
        created_at: str,
    ) -> Any | None:
        if not self.client:
            return None
        entry = {
            "task": task,
            "approach": approach,
            "result": result,
            "success": success,
            "created_at": created_at,
        }
        res_data = self._execute_response_with_retry(
            lambda: self.client.table("task_history").insert(entry).execute(),
            fallback=None,
        )
        return res_data[0] if isinstance(res_data, list) and res_data else None

    def get_repeated_failures(self, min_occurrences: int = 3) -> list[dict[str, Any]]:
        if not self.client:
            return []
        rows = self._execute_response_with_retry(
            lambda: self.client.table("task_history").select("*").eq("success", False).execute(),
            fallback=[],
        )
        rows = rows or []
        groups: dict[tuple[str, str], dict[str, Any]] = {}
        for row in rows:
            key = (row.get("task"), row.get("approach"))
            if key not in groups:
                groups[key] = {
                    "task": row.get("task"),
                    "approach": row.get("approach"),
                    "failures": 0,
                    "last_failed": row.get("created_at"),
                }
            groups[key]["failures"] += 1
            groups[key]["last_failed"] = max(groups[key]["last_failed"], row.get("created_at"))
        return [value for value in groups.values() if value["failures"] >= min_occurrences]

    def insert_skill_proposal(
        self,
        skill_name: str,
        source_pattern: str,
        generated_code: str,
        status: str,
        created_at: str,
    ) -> Any | None:
        if not self.client:
            return None
        try:
            entry = {
                "skill_name": skill_name,
                "source_pattern": source_pattern,
                "generated_code": generated_code,
                "status": status,
                "created_at": created_at,
            }
            res = self.client.table("skill_proposals").insert(entry).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            logger.exception(f"Supabase operation error: {e}")
            return None

    def insert_feedback(
        self,
        session_id: str,
        query: str,
        retrieved_chunks: str,
        user_rating: float,
        created_at: str,
    ) -> Any | None:
        if not self.client:
            return None
        try:
            entry = {
                "session_id": session_id,
                "query": query,
                "retrieved_chunks": retrieved_chunks,
                "user_rating": user_rating,
                "created_at": created_at,
            }
            res = self.service_client.table("feedback_loop").insert(entry).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            logger.exception(f"Supabase operation error: {e}")
            return None

    def append_evolution_log(self, entry: dict[str, Any]) -> Any | None:
        # বাংলা মন্তব্য: evolution_logs একটা RLS-protected audit টেবিল, ইচ্ছাকৃতভাবে
        # কোনো authenticated/anon INSERT policy নেই। তাই service_client (service_role
        # key, RLS bypass) ব্যবহার হচ্ছে — শুধু ব্যাকএন্ড সিস্টেম-লেভেল রাইট, ইউজার-ফেসিং নয়।
        client = self.service_client
        if not client:
            return None
        # বাংলা মন্তব্���: যদি এন্ট্রিতে 'event' কী না থাকে, তবে পুরো এন্ট্রিকে 'event' ফিল্ডে র‍্যাপ করা হচ্ছে
        if "event" not in entry:
            entry = {"event": entry}
        # created_at যদি না থাকে তবে স্বয়ংক্রিয়ভাবে কারেন্ট টাইম এড করা হচ্ছে
        if "created_at" not in entry:
            from datetime import UTC, datetime

            entry["created_at"] = datetime.now(UTC).isoformat()
        try:
            res = client.table("evolution_logs").insert(entry).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            logger.exception(f"Supabase operation error: {e}")
            return None

    def get_evolution_logs(self, limit: int = 200) -> list[dict[str, Any]]:
        # বাংলা মন্তব্য: এই টেবিলে কোনো SELECT policy নেই (RLS ON + 0 policies),
        # তাই পড়ার সময়ও service_client ব্যবহার করা হচ্ছে।
        client = self.service_client
        if not client:
            return []
        try:
            res = (
                client.table("evolution_logs")
                .select("*")
                .order("created_at", desc=True)
                .limit(limit)
                .execute()
            )
            return res.data or []  # type: ignore
        except Exception as e:
            logger.exception(f"Supabase operation error: {e}")
            return []

    # --- Usage Metrics ---
    def upsert_usage_metric(self, data: dict) -> Any | None:
        # Usage aggregation is a backend-only write path. The public client is
        # subject to tenant RLS and does not carry app.current_tenant_id;
        # using it makes every scheduled aggregation fail with 42501. Prefer
        # the already-initialized service-role client, while retaining the
        # public client as a local/degraded fallback.
        client = self.service_client or self.client
        if not client:
            return None
        try:
            res = client.table("usage_metrics").upsert(data).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            logger.exception(f"Supabase operation error: {e}")
            return None

    # --- Skills Registry DB integration ---
    def upsert_db_skill(self, data: dict) -> Any | None:
        if not self.client:
            return None
        try:
            res = self.client.table("skills").upsert(data).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            logger.exception(f"Supabase operation error: {e}")
            return None

    def get_db_skill(self, name: str) -> Any | None:
        if not self.client:
            return None
        try:
            res = self.client.table("skills").select("*").eq("name", name).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            logger.exception(f"Supabase operation error: {e}")
            return None

    def get_all_db_skills(self) -> list[dict]:
        if not self.client:
            return []
        try:
            res = self.client.table("skills").select("*").execute()
            return res.data or []  # type: ignore
        except Exception as e:
            logger.exception(f"Supabase operation error: {e}")
            return []

    # --- Guardrails DB integration ---
    def upsert_db_guardrail(self, data: dict) -> Any | None:
        if not self.client:
            return None
        try:
            res = self.client.table("guardrails").upsert(data).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            logger.exception(f"Supabase operation error: {e}")
            return None

    def get_db_guardrails(self) -> list[dict]:
        if not self.client:
            return []
        try:
            res = (
                self.client.table("guardrails")
                .select("*")
                .eq("is_active", True)
                .order("priority", desc=False)
                .execute()
            )
            return res.data or []  # type: ignore
        except Exception as e:
            logger.exception(f"Supabase operation error: {e}")
            return []

    # --- Provider Configs DB integration ---
    def upsert_db_provider_config(self, data: dict) -> Any | None:
        if not self.client:
            return None
        try:
            res = self.client.table("provider_configs").upsert(data).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            logger.exception(f"Supabase operation error: {e}")
            return None

    def get_db_provider_configs(self) -> list[dict]:
        if not self.client:
            return []
        try:
            res = (
                self.client.table("provider_configs")
                .select("*")
                .eq("is_active", True)
                .order("priority", desc=False)
                .execute()
            )
            return res.data or []  # type: ignore
        except Exception as e:
            logger.exception(f"Supabase operation error: {e}")
            return []
