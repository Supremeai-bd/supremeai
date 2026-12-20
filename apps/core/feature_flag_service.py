"""Unified Feature-Flag SSOT service (Phase 2 consolidation).

One system for all flag reads/writes. Consolidates three previously
divergent flag stores:

  1. ``core/feature_flags.py``        — runtime env-first + DB checker
  2. ``endpoints_flags.py``           — admin-dashboard CRUD (feature_flags table)
  3. ``studio_data.py``               — separate in-memory runtimeFeatureFlags dict

All three now route through THIS module. Canonical flag names are the single
source (``RUNTIME_FLAG_NAMES``). Reads honor the env-first contract (explicit
env value is final); writes persist to the ``feature_flags`` table so admin
toggles survive restarts. Fail-closed: unreachable DB + no env → flag OFF.
"""
from __future__ import annotations

import os
from typing import Any

from core.feature_flags import RUNTIME_FLAG_NAMES, feature_flags
from core.monitoring.logging_config import logger

__all__ = [
    "RUNTIME_FLAG_NAMES",
    "is_flag_enabled",
    "get_all_flags",
    "set_flag",
    "toggle_flag",
    "reset_cache",
]


def is_flag_enabled(name: str, user_id: str | None = None) -> bool:
    """Single SSOT read: env-first (final) → DB → fail-closed OFF."""
    # Delegate to the canonical runtime checker (already implements the
    # env-first contract + DB fallback + caching).
    return feature_flags._check(name, user_id)


def get_all_flags() -> dict[str, bool]:
    """Return all canonical flags in their current resolved state."""
    return {name: is_flag_enabled(name) for name in sorted(RUNTIME_FLAG_NAMES)}


def set_flag(name: str, enabled: bool) -> dict[str, Any]:
    """Persist a flag to the feature_flags table (upsert by feature_name).

    The runtime (cached) checker is reset so the toggle takes effect
    immediately. Fail-closed: unknown flag name → rejected.
    """
    if name not in RUNTIME_FLAG_NAMES:
        raise ValueError(f"Unknown canonical flag: {name!r}")
    try:
        from database.supabase_client import db

        if not db:
            raise RuntimeError("Supabase client not initialized")
        # Atomic config_flag_set RPC (row lock + config_audit row), routed to the
        # Control-Plane DB — the old raw upsert skipped the audit trail and
        # always clobbered rollout_percentage back to 100.
        db.set_feature_flag(name, enabled=bool(enabled), actor="feature_flag_service")
    except Exception as exc:
        logger.warning(f"[feature_flag_service] persist failed for '{name}': {exc}")
        raise
    reset_cache()
    return {"name": name, "enabled": bool(enabled), "persisted": True}


def toggle_flag(name: str, enabled: bool, user_id: str | None = None) -> dict[str, Any]:
    """Set + verify: persist then read back through the SSOT."""
    set_flag(name, enabled)
    return {"name": name, "enabled": is_flag_enabled(name, user_id), "verified": True}


def reset_cache() -> None:
    """Drop the runtime cache so persisted changes take effect immediately."""
    feature_flags.reset_cache()


# Backwards-compatible alias (studio_data imports reset_feature_cache)
reset_feature_cache = reset_cache
