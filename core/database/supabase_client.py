import os
from typing import Any

# psycopg2 মডিউল না থাকলে যেন ডিরেক্ট ক্লায়েন্ট ইনিশিয়ালাইজেশন ক্র্যাশ না করে, সে জন্য সেফ ইমপোর্ট করা হলো।
try:
    import psycopg2
except ImportError:
    psycopg2 = None
from core.monitoring.logging_config import logger

try:
    from supabase import Client, ClientOptions, create_client
except ImportError:
    Client = Any  # type: ignore[misc,assignment]
    ClientOptions = None  # type: ignore[assignment,misc]
    create_client = None

# বাংলা (dual-import guard — #1754 defect 1): `db` client singleton-এর
# identity — দুটি instance মানে দুটি client/connection state। উভয় নামে
# একই module alias (auth.py-এর `database.supabase_client` import সহ)।
import sys as _sys

from core.config import settings
from core.secret_utils import unwrap_secret

_sys.modules.setdefault("database.supabase_client", _sys.modules[__name__])
_sys.modules.setdefault("core.database.supabase_client", _sys.modules[__name__])
_parent_pkg = _sys.modules.get("database") or _sys.modules.get("core.database")
if _parent_pkg is not None:
    _sys.modules.setdefault("database", _parent_pkg)
    _sys.modules.setdefault("core.database", _parent_pkg)

from .supabase_ddl_agents import STATEMENTS as _DDL_AGENTS
from .supabase_ddl_learning import STATEMENTS as _DDL_LEARNING
from .supabase_ddl_platform import STATEMENTS as _DDL_PLATFORM
from .supabase_learning_store import LearningStoreMixin
from .supabase_metrics_store import MetricsStoreMixin
from .supabase_ops_store import OpsStoreMixin
from .supabase_query_helpers import first_row

# বাংলা: retry wrapper আলাদা মডিউলে (supabase_retry.py); পুরোনো নামগুলো এখান থেকেও পাওয়া যায়।
from .supabase_retry import (  # noqa: F401  (re-exported)
    _CONTROL_PLANE_WRITERS,
    _apply_retries_to_public_methods,
    _supabase_retry_decorator,
)


@_apply_retries_to_public_methods
class SupabaseDB(LearningStoreMixin, MetricsStoreMixin, OpsStoreMixin):
    """
    Supabase client wrapper for SupremeAI 2.0.
    Manages github_repos, system_config, and feature_flags.
    """

    def __init__(self):
        self.url = settings.supabase_url or self._derive_supabase_url(
            os.environ.get("SUPABASE_DATABASE_URL")
            or os.environ.get("SUPABASE_DATABASE_URL_POOLER")
        )
        self.key = unwrap_secret(settings.supabase_key)
        self.client: Client | None = None

        if self.url and self.key and self.url.startswith(("http://", "https://")):
            try:
                self.client = create_client(self.url, self.key)
                logger.info("Initialized Supabase Client")
            except Exception as e:
                # বাংলা মন্তব্য: আগে এখানে ভুয়া হোস্ট https://mock.supabase.co-তে client বানানো হতো
                # (audit B-02 fix, 2026-09-17) — সব DB অপারেশন নীরবে নেটওয়ার্ক-fail → None হতো।
                # এখন সৎ degraded মোড: client=None, প্রতিটি মেথড আগেই এটা হ্যান্ডেল করে।
                logger.error(
                    f"Supabase Client initialization failed: {e}. Running DEGRADED "
                    "(client=None) — DB operations will honestly return no data instead of "
                    "silently hitting a fake host."
                )
                self.client = None
        else:
            logger.warning(
                "SUPABASE_URL or SUPABASE_KEY invalid/missing. Running in offline/degraded "
                "mode (client=None) — DB operations will return None honestly."
            )

        # বাংলা মন্তব্য: RLS-protected backend-only/audit টেবিল (যেমন evolution_logs)-এ
        # লিখতে হলে service_role key প্রয়োজন, যা RLS bypass করে। এই client কখনো
        # ইউজার Authorization ফরওয়ার্ড করবে না — শুধু ব্যাকএন্ড সিস্টেম রাইটের জন্য ব্যবহৃত হবে।
        self.service_key = unwrap_secret(settings.supabase_service_key)
        self.service_client: Client | None = None
        if self.url and self.service_key and self.url.startswith(("http://", "https://")):
            try:
                self.service_client = create_client(self.url, self.service_key)
                logger.info("Initialized Supabase Service-Role Client (RLS bypass, backend-only)")
            except Exception as e:
                logger.warning(
                    f"Supabase Service Client initialization failed: {e}. Falling back to primary client."
                )
                self.service_client = self.client
        else:
            # সার্ভিস কী আলাদাভাবে সেট না থাকলে (ফলব্যাক কেসে supabase_service_key ==
            # supabase_key হয়ে যায়), তাই এখানে primary client-কেই ফলব্যাক ধরা হলো।
            self.service_client = self.client

    def create_auth_client(self) -> Client | None:
        """Create an isolated, non-persisting Supabase client for one auth request.

        Never use the shared data client for sign-in/sign-up: GoTrue emits auth
        state changes that replace the shared PostgREST Authorization header.
        A fresh client plus disabled token persistence prevents concurrent users
        from changing one another's service client state.
        """
        if not self.url or not self.key or create_client is None or ClientOptions is None:
            return None
        try:
            options = ClientOptions(
                auto_refresh_token=False,
                persist_session=False,
            )
            return create_client(self.url, self.key, options=options)
        except Exception as exc:
            logger.warning("Isolated Supabase auth client unavailable (%s)", type(exc).__name__)
            return None

    @staticmethod
    def close_auth_client(client: Client | None) -> None:
        """Close the per-request GoTrue HTTP client without masking auth results."""
        if client is None:
            return
        close = getattr(getattr(client, "auth", None), "close", None)
        if callable(close):
            try:
                close()
            except Exception as exc:
                logger.debug("Isolated Supabase auth client close failed (%s)", type(exc).__name__)

    @staticmethod
    def _derive_supabase_url(database_url: str | None) -> str | None:
        if not database_url:
            return None
        try:
            from urllib.parse import urlparse

            parsed = urlparse(database_url)
            hostname = parsed.hostname or ""
            if hostname.endswith(".supabase.co"):
                if hostname.startswith("db."):
                    return f"https://{hostname[3:]}"
                return f"https://{hostname}"
        except Exception as exc:
            # বাংলা মন্তব্য: exception এবং debug দুটো আলাদা কল না করে একটি warning-এ consolidate করা হলো
            logger.warning(f"Failed to derive Supabase URL from DATABASE_URL: {exc}")
        return None

    @classmethod
    def get_bootstrap_statements(cls) -> list[str]:
        # বাংলা: DDL তিনটি ডেটা-মডিউলে (supabase_ddl_*.py) — মূল ক্রম অপরিবর্তিত।
        return [*_DDL_PLATFORM, *_DDL_AGENTS, *_DDL_LEARNING]

    def bootstrap_schema(self):
        """PATCH v4 (2026-08-30): Route DDL through the WRITER URL only.

        Previous behaviour tried `SUPABASE_DATABASE_URL_POOLER` first — that
        endpoint is read-only in our production Supabase tenant, so every
        `CREATE TABLE IF NOT EXISTS` raised `ReadOnlySqlTransaction` and
        cascaded to CRITICAL silent-pattern escalation. The fallback to
        `SUPABASE_DATABASE_URL` (direct) was never reached because the
        except-branch continued to the next URL only after logging a warning.

        New behaviour:
          1. Try `SUPABASE_DATABASE_URL_WRITER` (canonical writer).
          2. Fall back to `SUPABASE_DATABASE_URL` (direct, typically writable).
          3. NEVER try `SUPABASE_DATABASE_URL_POOLER` for DDL — it is read-only
             in production.
          4. If neither writer URL is configured, log a single error and
             return (do NOT silently run DDL against the pooler).
        """
        # PATCH v4: writer-first ordering; pooler deliberately excluded.
        writer_url = os.getenv("SUPABASE_DATABASE_URL_WRITER") or os.getenv("SUPABASE_DATABASE_URL")
        pooler_url = os.getenv("SUPABASE_DATABASE_URL_POOLER")
        if not writer_url and not pooler_url:
            logger.error(
                "SUPABASE_DATABASE_URL_WRITER (or SUPABASE_DATABASE_URL) is required "
                "for schema bootstrap. Pooler URL is read-only in production and is "
                "no longer used for DDL."
            )
            return
        if not writer_url and pooler_url:
            logger.error(
                "Only SUPABASE_DATABASE_URL_POOLER is configured, but it is read-only "
                "for DDL. Set SUPABASE_DATABASE_URL_WRITER (or SUPABASE_DATABASE_URL "
                "direct connection) to enable schema bootstrap."
            )
            return

        statements = self.get_bootstrap_statements()

        tried_urls = []
        # PATCH v4: writer only. Pooler removed from DDL candidates.
        for candidate_url in (writer_url,):
            if not candidate_url:
                continue
            tried_urls.append(candidate_url)
            try:
                if candidate_url.startswith("sqlite"):
                    logger.info("Skipping psycopg2 bootstrap for SQLite: %s", candidate_url)
                    continue
                # বাংলা মন্তব্য: connect_timeout=10 দেওয়া হলো যাতে Render/Supabase SSL handshake
                # অনির্দিষ্টকালের জন্য ব্লক না করে। 10s পরে exception raise হবে।
                conn = psycopg2.connect(candidate_url, connect_timeout=10)
                try:
                    cur = conn.cursor()
                    for statement in statements:
                        cur.execute(statement)
                    conn.commit()
                finally:
                    cur.close()
                    conn.close()
                logger.info(
                    "Supabase schema bootstrap completed using %s.",
                    "SUPABASE_DATABASE_URL_WRITER"
                    if candidate_url == writer_url
                    else "SUPABASE_DATABASE_URL",
                )
                return
            except Exception as e:
                # PATCH v4: ReadOnlySqlTransaction is now structurally impossible
                # (writer-only), but we still downgrade DDL failures to WARNING
                # to avoid the silent-pattern CRITICAL escalation seen in v3.
                msg = str(e)
                if "read-only" in msg.lower() or "ReadOnlySqlTransaction" in msg:
                    logger.warning(
                        "Supabase schema bootstrap failed (read-only endpoint): %s. "
                        "Set SUPABASE_DATABASE_URL_WRITER to a writable endpoint. "
                        "Continuing without schema bootstrap — out-of-band migrations required.",
                        e,
                    )
                else:
                    logger.exception(f"Supabase operation error: {e}")
                    logger.warning(
                        "Supabase schema bootstrap failed for %s: %s",
                        "SUPABASE_DATABASE_URL_WRITER"
                        if candidate_url == writer_url
                        else "SUPABASE_DATABASE_URL",
                        e,
                    )

        logger.error(
            "Supabase schema bootstrap failed for all candidates: %s",
            ", ".join([u for u in tried_urls if u]),
        )

    def _is_schema_cache_error(self, error: Exception) -> bool:
        message = str(error) if error is not None else ""
        return (
            "Could not find the table" in message
            or "PGRST205" in message
            or "schema cache" in message.lower()
        )

    def _execute_response_with_retry(self, operation, fallback=None):
        try:
            response = operation()
            return getattr(response, "data", response)
        except Exception as e:
            if self._is_schema_cache_error(e):
                logger.warning(
                    "Supabase operation failed due missing table schema cache; bootstrapping schema and retrying: %s",
                    e,
                )
                self.bootstrap_schema()
                try:
                    response = operation()
                    return getattr(response, "data", response)
                except Exception as retry_error:
                    logger.exception(f"Supabase operation error: {retry_error}")
                    logger.error(
                        "Supabase retry after schema bootstrap failed: %s",
                        retry_error,
                    )
                    return fallback
            logger.debug(f"Supabase operation failed: {e}")
            return fallback

    # --- System Config ---
    def get_config(self, key: str) -> Any | None:
        client = self._control_plane_reader()
        if client is None:
            return None
        res = client.table("system_config").select("value").eq("key", key).execute()
        if res.data:
            return res.data[0].get("value")
        return None

    def _control_plane_writer(self):
        """Client that owns control-plane tables (database/control_plane_client.py):
        dedicated CONTROL_PLANE_SUPABASE_URL when configured, else service_role
        (RLS-on control-plane tables have no anon/authenticated policy), else the
        primary client. Honest ``ConfigBackendUnavailable`` when none exists."""
        from database.control_plane_client import control_plane_handle

        return control_plane_handle(self)

    def _control_plane_reader(self):
        """Same routing as the writer; reads degrade to ``None`` instead of raising."""
        from core.services.config_errors import ConfigBackendUnavailable

        try:
            return self._control_plane_writer()
        except ConfigBackendUnavailable as exc:
            logger.warning(f"[control-plane] read skipped: {exc}")
            return None

    @staticmethod
    def _raise_control_plane_error(rpc_name: str, exc: Exception):
        from core.services.config_errors import (
            ConfigBackendUnavailable,
            ConfigVersionConflict,
            ConfigWriteError,
        )

        code = str(getattr(exc, "code", "") or "")
        message = str(getattr(exc, "message", "") or exc)
        if code == "40001" or "version conflict" in message:
            raise ConfigVersionConflict(message) from exc
        if code in {"PGRST202", "42883"}:
            raise ConfigBackendUnavailable(
                f"RPC public.{rpc_name} missing — apply core/database/migrations/"
                "20261204_control_plane_config_phase0.sql then 20261205_control_plane_kv_unify.sql"
            ) from exc
        raise ConfigWriteError(f"{rpc_name} failed: {message}") from exc

    def set_config(
        self,
        key: str,
        value: Any,
        category: str | None = None,
        *,
        actor: str = "system",
        expected_version: int | None = None,
        description: str | None = None,
    ) -> dict:
        """Persist one config value atomically via ``public.config_set``.

        বাংলা: Phase 0 — আগে সরাসরি upsert হতো (version bump নেই, audit নেই, আর
        category সবসময় "general"-এ overwrite হতো)। এখন একটা RPC call-এ row lock →
        optimistic version check → upsert + version+1 → config_audit row, সব atomic।
        Validation (registry) caller-এর দায়িত্ব — ConfigService.set_config দেখুন।
        """
        client = self._control_plane_writer()
        params = {
            "p_key": key,
            "p_value": value,
            "p_category": category,
            "p_actor": actor,
            "p_expected_version": expected_version,
            "p_description": description,
        }
        try:
            res = client.rpc("config_set", params).execute()
        except Exception as exc:
            self._raise_control_plane_error("config_set", exc)
        return res.data if isinstance(res.data, dict) else {"key": key, "raw": res.data}

    def set_feature_flag(
        self,
        name: str,
        *,
        enabled: bool | None = None,
        rollout: int | None = None,
        allowed_users: list[str] | None = None,
        description: str | None = None,
        actor: str = "system",
    ) -> dict:
        """Upsert a flag atomically via ``public.config_flag_set`` (+ audit row)."""
        client = self._control_plane_writer()
        params = {
            "p_name": name,
            "p_enabled": enabled,
            "p_rollout": rollout,
            "p_allowed_users": allowed_users,
            "p_description": description,
            "p_actor": actor,
        }
        try:
            res = client.rpc("config_flag_set", params).execute()
        except Exception as exc:
            self._raise_control_plane_error("config_flag_set", exc)
        return res.data if isinstance(res.data, dict) else {"feature_name": name}

    # --- Feature Flags ---
    def is_feature_enabled(self, feature_name: str, user_id: str | None = None) -> bool:
        client = self._control_plane_reader()
        if client is None:
            return False
        res = client.table("feature_flags").select("*").eq("feature_name", feature_name).execute()
        if not res.data:
            return False

        flag = res.data[0]
        if not flag.get("enabled", False):
            return False

        allowed_users = flag.get("allowed_users")
        # বাংলা মন্তব্য: allowed_users থাকলে সেটাই এখনpack/real gate —
        # আগের কোড ভুলবশত সব ক্ষেত্রেই True রিটার্ন করতো (Patch 16 fix)
        if allowed_users:
            return bool(user_id and user_id in allowed_users)

        rollout_pct = flag.get("rollout_percentage")
        if rollout_pct is not None and rollout_pct < 100 and user_id:
            # বাংলা মন্তব্য: deterministic percentage rollout
            import hashlib

            bucket = int(hashlib.sha256(f"{feature_name}:{user_id}".encode()).hexdigest(), 16) % 100
            return bucket < rollout_pct

        return True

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
            # It's okay if a model is not found, so we can log this at a debug level.
            logger.debug(f"Could not fetch AI model behavior for '{model_name}': {e}")
            return None

    def upsert_model_behavior(self, data: dict) -> Any | None:
        # Use upsert with on_conflict on 'model_name' if the table is set up for it.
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

    def get_configs_by_category(self, category: str) -> list[dict]:
        client = self._control_plane_reader()
        if client is None:
            return []
        try:
            res = client.table("system_config").select("*").eq("category", category).execute()
            return res.data or []  # type: ignore
        except Exception as e:
            logger.exception(f"Supabase operation error: {e}")
            return []

    # বাংলা মন্তব্য: 'a' দিয়ে শুরু হওয়া মেথডগুলোকে থ্রেডপুলে রান করানোর জন্য ডায়নামিক এসিঙ্ক প্রক্সি মেথড।
    # এটি ইভেন্ট লুপকে ব্লক হওয়া থেকে বাঁচাবে।
    def __getattr__(self, name: str) -> Any:
        # বাংলা মন্তব্য: অসীম রিকার্সন এড়াতে প্রাইভেট বা নির্দিষ্ট ফিল্ড সরাসরি বাইপাস
        if name in ("client", "url", "key", "service_client", "service_key") or name.startswith(
            "_"
        ):
            raise AttributeError(f"'{self.__class__.__name__}' object has no attribute '{name}'")

        if name.startswith("a") and hasattr(self, name[1:]):
            sync_attr = getattr(self, name[1:])
            if callable(sync_attr):
                import asyncio
                from functools import partial

                async def async_wrapper(*args, **kwargs):
                    loop = asyncio.get_running_loop()
                    func = partial(sync_attr, *args, **kwargs)
                    return await loop.run_in_executor(None, func)

                return async_wrapper
        raise AttributeError(f"'{self.__class__.__name__}' object has no attribute '{name}'")


_db_singleton: SupabaseDB | None = None


def get_db() -> SupabaseDB:
    """Return the process-wide lazy SupabaseDB singleton (#2719)."""
    global _db_singleton
    if _db_singleton is None:
        _db_singleton = SupabaseDB()
    return _db_singleton


def reset_db_singleton() -> None:
    """Clear the process-wide SupabaseDB singleton (test hook)."""
    global _db_singleton
    _db_singleton = None


db = SupabaseDB()
