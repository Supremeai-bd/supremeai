"""
System Modes & Environment Presets — Dynamic Control-Plane SSOT.

# বাংলা মন্তব্য: সিস্টেমের অপারেশনাল মোড (normal/degraded/maintenance/lockdown)।
# Resolution order (blueprint v2 §5 — key → preset → default):
#   1. `SYSTEM_MODE` env — emergency kill-switch (DB নাগালের বাইরে থাকলেও কাজ করে)
#   2. `system_config` key `system_modes.active` (admin PUT /config, registry-validated)
#   3. legacy `system.maintenance_mode = true` → "maintenance" (পুরনো admin toggle অক্ষত)
#   4. environment preset (ENVIRONMENT / APP_ENV)
#   5. "normal"
# DB lookup core.database.control_plane_client-এর TTL snapshot দিয়ে — প্রতি request-এ
# query নয়, আর DB না থাকলে নীরবে preset/default।
"""

from __future__ import annotations

import logging
import os
from typing import Literal

logger = logging.getLogger(__name__)

SystemMode = Literal["normal", "degraded", "maintenance", "lockdown"]
VALID_SYSTEM_MODES: tuple[SystemMode, ...] = ("normal", "degraded", "maintenance", "lockdown")
DEFAULT_SYSTEM_MODE: SystemMode = "normal"

# Preset defaults keyed by ENVIRONMENT / APP_ENV
_ENV_MODE_PRESETS: dict[str, SystemMode] = {
    "production": "normal",
    "staging": "normal",
    "development": "normal",
    "lockdown": "lockdown",
    "maintenance": "maintenance",
}


def _control_plane_value(key: str) -> object:
    try:
        from core.database.control_plane_client import get_control_plane_config

        return get_control_plane_config(key, None)
    except Exception as exc:
        logger.debug("system_modes control-plane lookup failed: %s", exc)
        return None


def get_active_system_mode() -> SystemMode:
    """Resolve active system mode: env kill-switch → DB key → legacy flag → preset → default."""
    env_override = os.getenv("SYSTEM_MODE", "").strip().lower()
    if env_override in VALID_SYSTEM_MODES:
        return env_override  # type: ignore[return-value]

    val = _control_plane_value("system_modes.active")
    if isinstance(val, str) and val in VALID_SYSTEM_MODES:
        return val  # type: ignore[return-value]

    if _control_plane_value("system.maintenance_mode") is True:
        return "maintenance"

    env_name = os.getenv("ENVIRONMENT", os.getenv("APP_ENV", "production")).strip().lower()
    return _ENV_MODE_PRESETS.get(env_name, DEFAULT_SYSTEM_MODE)


def is_maintenance_like(mode: str | None = None) -> bool:
    """True for maintenance/lockdown — public surfaces report MAINTENANCE_MODE."""
    return (mode or get_active_system_mode()) in ("maintenance", "lockdown")


def is_write_allowed() -> bool:
    """Return False when system is in maintenance or lockdown mode."""
    return not is_maintenance_like()


def is_lockdown() -> bool:
    """Return True when system is in emergency lockdown mode."""
    return get_active_system_mode() == "lockdown"
