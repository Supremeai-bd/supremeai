"""``SupabaseDB`` repository methods: encrypted browser credentials and Render account state / preflight events.

Split verbatim out of ``supabase_client.py`` (line-budget hotspot); behaviour unchanged.
``SupabaseDB`` inherits this mixin. The retry decorator is applied HERE because
``_apply_retries_to_public_methods`` only walks a class's own ``vars()`` — without it
these methods would silently lose the retry/degrade wrapper they had in ``SupabaseDB``.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from core.monitoring.logging_config import logger

from .supabase_query_helpers import first_row
from .supabase_retry import _apply_retries_to_public_methods


@_apply_retries_to_public_methods
class OpsStoreMixin:
    """Mixin — relies on ``SupabaseDB`` for ``client``/``service_client``."""

    client: Any
    service_client: Any

    # ── Encrypted Browser Credentials (Owner-Scoped) ─────────────────────────
    def save_browser_credential(self, row: dict[str, Any]) -> dict[str, Any] | None:
        client = self.service_client
        if not client:
            return None
        data = dict(row or {})
        now = datetime.now(UTC).isoformat()
        data.setdefault("created_at", now)
        data.setdefault("updated_at", now)
        data.setdefault("is_revoked", False)
        try:
            res = client.table("browser_credentials").insert(data).execute()
            if res.data:
                return res.data[0]
            return None
        except Exception as e:
            logger.error(f"save_browser_credential failed: {e}")
            return None

    def list_browser_credentials(
        self, owner_id: str, include_revoked: bool = False
    ) -> list[dict[str, Any]]:
        client = self.service_client
        if not client:
            return []
        try:
            query = client.table("browser_credentials").select("*").eq("owner_id", owner_id)
            if not include_revoked:
                query = query.eq("is_revoked", False)
            res = query.order("created_at", desc=True).execute()
            return res.data or []
        except Exception as e:
            logger.error(f"list_browser_credentials failed: {e}")
            return []

    def get_browser_credential(
        self, credential_id: str, owner_id: str | None = None
    ) -> dict[str, Any] | None:
        client = self.service_client
        if not client:
            return None
        try:
            query = client.table("browser_credentials").select("*").eq("id", credential_id)
            if owner_id:
                query = query.eq("owner_id", owner_id)
            res = query.execute()
            if res.data:
                return res.data[0]
            return None
        except Exception as e:
            logger.error(f"get_browser_credential failed: {e}")
            return None

    def revoke_browser_credential(self, credential_id: str, owner_id: str) -> bool:
        client = self.service_client
        if not client:
            return False
        now = datetime.now(UTC).isoformat()
        try:
            query = (
                client.table("browser_credentials")
                .update({"is_revoked": True, "revoked_at": now, "updated_at": now})
                .eq("id", credential_id)
                .eq("owner_id", owner_id)
            )
            res = query.execute()
            return bool(res.data)
        except Exception as e:
            logger.error(f"revoke_browser_credential failed: {e}")
            return False

    def delete_browser_credential(self, credential_id: str, owner_id: str) -> bool:
        client = self.service_client
        if not client:
            return False
        try:
            query = (
                client.table("browser_credentials")
                .delete()
                .eq("id", credential_id)
                .eq("owner_id", owner_id)
            )
            res = query.execute()
            return bool(res.data)
        except Exception as e:
            logger.error(f"delete_browser_credential failed: {e}")
            return False

    def get_render_account_states(self, role: str | None = None) -> list[dict[str, Any]]:
        """Fetch Render account states from Supabase."""
        client = self.service_client or self.client
        if not client:
            return []
        try:
            query = client.table("render_account_states").select("*")
            if role:
                query = query.eq("role", role)
            res = query.execute()
            return res.data or []
        except Exception as e:
            logger.warning(f"get_render_account_states failed: {e}")
            return []

    def upsert_render_account_state(self, state_dict: dict[str, Any]) -> dict[str, Any] | None:
        """Upsert a Render account state row."""
        client = self.service_client or self.client
        if not client:
            return None
        try:
            state_dict["updated_at"] = datetime.now(UTC).isoformat()
            res = (
                client.table("render_account_states")
                .upsert(state_dict, on_conflict="account_key")
                .execute()
            )
            return res.data[0] if res.data else None
        except Exception as e:
            logger.warning(f"upsert_render_account_state failed: {e}")
            return None

    def record_render_preflight_event(self, event_dict: dict[str, Any]) -> dict[str, Any] | None:
        """Record an audit event for Render preflight / cooldown / override."""
        client = self.service_client or self.client
        if not client:
            return None
        try:
            event_dict.setdefault("id", str(uuid.uuid4()))
            event_dict.setdefault("observed_at", datetime.now(UTC).isoformat())
            res = client.table("render_preflight_events").insert(event_dict).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            logger.warning(f"record_render_preflight_event failed: {e}")
            return None

    def get_render_preflight_events(
        self, account_key: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        """Fetch recent preflight audit events."""
        client = self.service_client or self.client
        if not client:
            return []
        try:
            query = (
                client.table("render_preflight_events")
                .select("*")
                .order("observed_at", desc=True)
                .limit(limit)
            )
            if account_key:
                query = query.eq("account_key", account_key)
            res = query.execute()
            return res.data or []
        except Exception as e:
            logger.warning(f"get_render_preflight_events failed: {e}")
            return []

    # --- GitHub Repos ---
    def add_github_repo(
        self, repo_name: str, owner: str, description: str = "", language: str = ""
    ):
        self.client.table("github_repos").upsert(
            {
                "repo_name": repo_name,
                "owner": owner,
                "description": description,
                "language": language,
            }
        ).execute()

    # --- AI Model Behavior ---
    def get_model_behavior(self, model_name: str) -> Any | None:
        if not self.client:
            return None
        try:
            res = (
                self.client.table("ai_model_behavior")
                .select("*")
                .eq("model_name", model_name)
                .single()
                .execute()
            )
            if res.data:
                return res.data
            return None
        except Exception as e:
            logger.exception(f"Supabase operation error: {e}")
            logger.debug(f"Could not fetch AI model behavior for '{model_name}': {e}")
            return None

    def upsert_model_behavior(self, data: dict) -> Any | None:
        return first_row(
            self.client, lambda: self.client.table("ai_model_behavior").upsert(data).execute()
        )

    # --- User Preferences ---
    def get_user_preferences(self, user_id: str) -> Any | None:
        if not self.client:
            return None
        try:
            res = self.client.table("user_preferences").select("*").eq("user_id", user_id).execute()
            if res.data:
                return res.data[0]
            return None
        except Exception as e:
            logger.exception(f"Supabase operation error: {e}")
            return None

    def upsert_user_preferences(self, data: dict) -> Any | None:
        return first_row(
            self.client, lambda: self.client.table("user_preferences").upsert(data).execute()
        )
