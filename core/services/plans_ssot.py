"""
Plans SSOT — Canonical Pricing & Rate-Limit Loader.

# বাংলা মন্তব্য: ছড়িয়ে থাকা rate limit (20/60/200/999 rpm) ও pricing তথ্য
# একটি `plans` টেবিল থেকে লোড করা হয়; DB অনুপলব্ধ হলে `core/config/pricing_tiers.json`
# অথবা নিরাপদ default থেকে fallback নেওয়া হয়।
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_DEFAULT_PLANS: dict[str, dict[str, Any]] = {
    "free": {"id": "free", "price_usd": 0, "rpm": 20},
    "starter": {"id": "starter", "price_usd": 9, "rpm": 60},
    "pro": {"id": "pro", "price_usd": 29, "rpm": 200},
    "enterprise": {"id": "enterprise", "price_usd": 299, "rpm": 999},
}

_PRICING_JSON = Path(__file__).resolve().parents[1] / "config" / "pricing_tiers.json"


def _load_json_fallback() -> dict[str, dict[str, Any]]:
    if not _PRICING_JSON.exists():
        return dict(_DEFAULT_PLANS)
    try:
        raw = json.loads(_PRICING_JSON.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            merged = dict(_DEFAULT_PLANS)
            for k, v in raw.items():
                if isinstance(v, dict):
                    merged[str(k).lower()] = {**merged.get(str(k).lower(), {}), **v, "id": str(k).lower()}
            return merged
    except Exception as exc:
        logger.debug("plans_ssot fallback: %s", exc)
    return dict(_DEFAULT_PLANS)


def get_plan(plan_id: str) -> dict[str, Any]:
    """Return canonical plan metadata (price_usd, rpm, etc.) with DB -> JSON -> default fallback."""
    key = (plan_id or "free").strip().lower()
    try:
        from core.database.control_plane_client import get_control_plane_config

        db_plans = get_control_plane_config("plans.catalog")
        if isinstance(db_plans, dict) and key in db_plans and isinstance(db_plans[key], dict):
            return dict(db_plans[key])
    except Exception as exc:
        logger.debug("plans_ssot fallback: %s", exc)

    plans = _load_json_fallback()
    return dict(plans.get(key, _DEFAULT_PLANS["free"]))


def get_plan_rpm(plan_id: str) -> int:
    """Return requests-per-minute limit for the given plan."""
    plan = get_plan(plan_id)
    try:
        return int(plan.get("rpm", 20))
    except (TypeError, ValueError):
        return 20
