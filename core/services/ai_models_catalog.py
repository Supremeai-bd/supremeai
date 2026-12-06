"""
AI Models Catalog — Canonical Model Registry SSOT.

# বাংলা মন্তব্য: বিভিন্ন ফাইলে ছড়িয়ে থাকা hardcoded model ID বাদ দিয়ে
# `ai_models.catalog` (Control-Plane DB) থেকে মডেল কনফিগ লোড করা হয়।
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

_DEFAULT_MODELS: dict[str, dict[str, Any]] = {
    "default_chat": {"id": "gemini-2.5-flash", "provider": "google", "tier": "free"},
    "default_reasoning": {"id": "gemini-2.5-pro", "provider": "google", "tier": "pro"},
    "default_fast": {"id": "gemini-2.5-flash-lite", "provider": "google", "tier": "free"},
}


def get_model_spec(alias: str) -> dict[str, Any]:
    """Return canonical model spec for an alias (DB -> default fallback)."""
    key = (alias or "default_chat").strip()
    try:
        from core.services.control_plane_client import get_control_plane_config

        catalog = get_control_plane_config("ai_models.catalog")
        if isinstance(catalog, dict) and key in catalog and isinstance(catalog[key], dict):
            return dict(catalog[key])
    except Exception as exc:
        logger.debug("ai_models.catalog control-plane lookup failed: %s", exc)
    return dict(_DEFAULT_MODELS.get(key, _DEFAULT_MODELS["default_chat"]))


def get_model_id(alias: str) -> str:
    """Return the canonical model ID string for the given alias."""
    return str(get_model_spec(alias).get("id", "gemini-2.5-flash"))
