"""
System Modes & Environment Presets — Dynamic Control-Plane SSOT.

# বাংলা মন্তব্য: সিস্টেমের অপারেশনাল মোড (normal/degraded/maintenance/lockdown)
# `system_config` টেবিলের `system_modes.active` কী থেকে নেওয়া হয়; না পেলে
# environment preset ও শেষে নিরাপদ default ('normal') ব্যবহার হয়।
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


def get_active_system_mode() -> SystemMode:
    """Resolve active system mode: system_config key -> env preset -> default."""
    env_override = os.getenv("SYSTEM_MODE", "").strip().lower()
    if env_override in VALID_SYSTEM_MODES:
        return env_override  # type: ignore[return-value]

    try:
        from core.database.control_plane_client import get_control_plane_config

        val = get_control_plane_config("system_modes.active")
        if isinstance(val, str) and val.strip().lower() in VALID_SYSTEM_MODES:
            return val.strip().lower()  # type: ignore[return-value]
    except Exception as exc:
        logger.debug("system_modes control-plane lookup failed: %s", exc)

    env_name = os.getenv("ENVIRONMENT", os.getenv("APP_ENV", "production")).strip().lower()
    return _ENV_MODE_PRESETS.get(env_name, DEFAULT_SYSTEM_MODE)


def is_write_allowed() -> bool:
    """Return False when system is in maintenance or lockdown mode."""
    return get_active_system_mode() in ("normal", "degraded")


def is_lockdown() -> bool:
    """Return True when system is in emergency lockdown mode."""
    return get_active_system_mode() == "lockdown"
