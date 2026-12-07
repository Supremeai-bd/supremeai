"""Control-Plane DB handle — zero-code migration seam (blueprint v2 §2).

বাংলা: সব control-plane টেবিল (system_config, feature_flags, tools_registry, …) এই
একটা seam দিয়ে পড়া/লেখা হয়। আজ এগুলো primary Supabase-এ থাকে ("shared" mode);
২য় account-এ সরানোর দিন শুধু দুটো env সেট করলেই হবে — কোডে কোনো পরিবর্তন নেই:

    CONTROL_PLANE_SUPABASE_URL=https://<cp-project>.supabase.co
    CONTROL_PLANE_SUPABASE_KEY=<cp service_role key>

একই env নাম TS MCP control plane-ও পড়ে
(infrastructure/mcp-control-plane/src/dynamic/control-plane-db.ts) — দুই runtime একই DB দেখে।

Fail-closed rule: ``CONTROL_PLANE_SUPABASE_URL`` সেট কিন্তু ``CONTROL_PLANE_SUPABASE_KEY``
নেই → primary service-role key কখনো অন্য project-এ পাঠানো হয় না; handle চাইলে
``ConfigBackendUnavailable`` ওঠে। Key কখনো log/repr হয় না।
"""

from __future__ import annotations

import hashlib
import logging
import os
import sys as _sys
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

# Dual-namespace self-alias: `core.<mod>` and `<mod>` must be one module object.
_sys.modules.setdefault("database.control_plane_client", _sys.modules[__name__])
_sys.modules.setdefault("core.database.control_plane_client", _sys.modules[__name__])
_parent_pkg = _sys.modules.get("database") or _sys.modules.get("core.database")
if _parent_pkg is not None:
    _sys.modules.setdefault("database", _parent_pkg)
    _sys.modules.setdefault("core.database", _parent_pkg)


CONTROL_PLANE_URL_ENV = "CONTROL_PLANE_SUPABASE_URL"
CONTROL_PLANE_KEY_ENV = "CONTROL_PLANE_SUPABASE_KEY"

# Tables that belong to the Control-Plane DB (migrate together to the 2nd account).
CONTROL_PLANE_TABLES: frozenset[str] = frozenset(
    {
        "system_config",
        "system_configs",  # compat view over system_config (20261205 migration)
        "config_audit",
        "feature_flags",
        "tools_registry",
        "tool_access_policy",
        "tool_capabilities",
        "policy_rules",
        "config_registry",
    }
)

Mode = Literal["shared", "dedicated", "misconfigured"]

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ControlPlaneTarget:
    """Resolved Control-Plane location. ``key`` is excluded from repr/eq."""

    mode: Mode
    url: str | None
    reason: str
    key: str | None = field(default=None, repr=False, compare=False)

    @property
    def cache_id(self) -> str:
        digest = hashlib.sha256((self.key or "").encode()).hexdigest()[:12]
        return f"{self.url}|{digest}"


def _clean(value: str | None) -> str:
    return (value or "").strip()


def resolve_control_plane_target(
    env: Mapping[str, str] | None = None,
    *,
    primary_url: str | None = None,
) -> ControlPlaneTarget:
    """Decide where control-plane tables live — pure, no network, no logging."""
    env = os.environ if env is None else env
    url = _clean(env.get(CONTROL_PLANE_URL_ENV))
    key = _clean(env.get(CONTROL_PLANE_KEY_ENV))

    if not url and not key:
        return ControlPlaneTarget("shared", None, "CONTROL_PLANE_* unset — using primary Supabase")
    if url and not key:
        return ControlPlaneTarget(
            "misconfigured",
            url,
            f"{CONTROL_PLANE_URL_ENV} is set but {CONTROL_PLANE_KEY_ENV} is missing — refusing to "
            "send the primary service-role key to a different project",
        )
    target_url = url or _clean(primary_url)
    if not target_url.startswith(("https://", "http://")):
        return ControlPlaneTarget(
            "misconfigured",
            target_url or None,
            f"{CONTROL_PLANE_KEY_ENV} is set but no valid http(s) Control-Plane URL is available",
        )
    reason = (
        "dedicated Control-Plane project"
        if url
        else f"dedicated {CONTROL_PLANE_KEY_ENV} on the primary Supabase URL"
    )
    return ControlPlaneTarget("dedicated", target_url, reason, key=key)


_client_lock = threading.Lock()
_client_cache: dict[str, Any] = {}


def _dedicated_client(target: ControlPlaneTarget) -> Any:
    with _client_lock:
        client = _client_cache.get(target.cache_id)
        if client is None:
            from supabase import create_client

            client = create_client(target.url, target.key)
            _client_cache[target.cache_id] = client
        return client


def reset_control_plane_client_cache() -> None:
    """Tests / env rotation: drop cached dedicated clients."""
    with _client_lock:
        _client_cache.clear()


def _unavailable(message: str) -> Exception:
    from core.services.config_errors import ConfigBackendUnavailable

    return ConfigBackendUnavailable(message)


def control_plane_handle(db: Any = None, *, env: Mapping[str, str] | None = None) -> Any:
    """Return the Supabase client that owns control-plane tables.

    * dedicated → cached client for ``CONTROL_PLANE_SUPABASE_URL`` (service_role).
    * shared    → ``db.service_client`` (RLS-on tables have no anon/authenticated
      policy), else ``db.client``.
    * misconfigured / no client → ``ConfigBackendUnavailable`` (honest 503, never a
      silent write to the wrong project).
    """
    target = resolve_control_plane_target(env, primary_url=getattr(db, "url", None))
    if target.mode == "misconfigured":
        raise _unavailable(target.reason)
    if target.mode == "dedicated":
        try:
            return _dedicated_client(target)
        except Exception as exc:  # pragma: no cover - network/SDK specific
            raise _unavailable(
                f"Control-Plane Supabase client init failed: {type(exc).__name__}"
            ) from exc
    if db is None:
        from database.supabase_client import db as primary_db

        db = primary_db
    client = getattr(db, "service_client", None) or getattr(db, "client", None)
    if client is None:
        raise _unavailable("Supabase client unavailable — control-plane operation cannot run")
    return client


def describe_control_plane(env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Secret-free status for health/admin endpoints."""
    target = resolve_control_plane_target(env)
    return {"mode": target.mode, "url": target.url, "reason": target.reason}


# ─────────────────────────────────────────────────────────── sync config reader
# বাংলা: sync caller-দের (system_modes, plans_ssot, ai_models_catalog, public_config)
# জন্য `system_config`-এর একটা ছোট snapshot — প্রতি TTL-এ একবার এক query (টেবিলটা
# ছোট), প্রতিটা মান registry দিয়ে validate হয়। DB না থাকলে খালি snapshot-ও TTL পর্যন্ত
# cache হয়, যাতে offline worker প্রতি request-এ DB-তে ধাক্কা না দেয়। Write হলে
# ConfigService.invalidate → config_cache_subscriber → এই snapshot সাথে সাথে বাদ।
SNAPSHOT_TTL_SECONDS = 30.0
_MISSING: Any = object()
_snapshot_lock = threading.Lock()
_snapshot: dict[str, Any] | None = None
_snapshot_at = 0.0


def _load_snapshot() -> dict[str, Any]:
    client = control_plane_handle()
    res = client.table("system_config").select("key,value").eq("is_active", True).execute()
    rows = getattr(res, "data", None) or []
    return {str(r["key"]): r.get("value") for r in rows if isinstance(r, dict) and "key" in r}


def control_plane_snapshot(*, refresh: bool = False) -> dict[str, Any]:
    """Raw ``{key: value}`` of active ``system_config`` rows (TTL-cached, never raises)."""
    global _snapshot, _snapshot_at
    now = time.monotonic()
    with _snapshot_lock:
        if not refresh and _snapshot is not None and now - _snapshot_at < SNAPSHOT_TTL_SECONDS:
            return dict(_snapshot)
    try:
        data = _load_snapshot()
    except Exception as exc:  # backend down / misconfigured → code defaults win
        logger.debug("control-plane snapshot unavailable: %s", type(exc).__name__)
        data = {}
    with _snapshot_lock:
        _snapshot, _snapshot_at = data, time.monotonic()
    return dict(data)


def invalidate_control_plane_config(key: str | None = None) -> None:
    """Drop the snapshot (any key change → next read reloads)."""
    global _snapshot
    with _snapshot_lock:
        _snapshot = None


def get_control_plane_config(key: str, default: Any = _MISSING) -> Any:
    """Validated control-plane value: DB row → ``default`` (if given) → registry default.

    Unknown keys (not in core/services/config_registry.py) and values that fail
    registry validation never reach callers — fail-closed to the fallback.
    """
    from core.services.config_registry import get_definition

    definition = get_definition(key)
    fallback = default if default is not _MISSING else getattr(definition, "default", None)
    if definition is None:
        logger.warning("control-plane key %r is not declared in config_registry", key)
        return fallback
    snapshot = control_plane_snapshot()
    if key not in snapshot:
        return fallback
    try:
        return definition.validate(snapshot[key])
    except ValueError as exc:
        logger.warning("control-plane value for %r rejected by registry: %s", key, exc)
        return fallback


def effective_config(*, public_only: bool = False) -> dict[str, Any]:
    """Registry safe defaults overlaid with validated DB values (public surfaces)."""
    from core.services.config_registry import REGISTRY, safe_defaults

    merged = safe_defaults(public_only=public_only)
    snapshot = control_plane_snapshot()
    for key in merged:
        if key in snapshot:
            try:
                merged[key] = REGISTRY[key].validate(snapshot[key])
            except ValueError as exc:
                logger.warning("control-plane value for %r rejected by registry: %s", key, exc)
    return merged


def _register_invalidation() -> None:
    try:
        from core.services.config_cache_subscriber import register_invalidation_callback

        register_invalidation_callback(invalidate_control_plane_config)
    except Exception as exc:  # pragma: no cover - import-order safety
        logger.debug("config cache subscriber unavailable: %s", exc)


_register_invalidation()
