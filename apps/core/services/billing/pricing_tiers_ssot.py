"""Pricing Tiers SSOT loader (Phase 2 consolidation).

Single source of truth for Plan/Tier pricing. Previously two consumers
(``billing_plans.py`` and ``quota_enforcer.py``) resolved
``pricing_tiers.json`` with *different* path logic — one pointed at the
real ``core/config/pricing_tiers.json``, the other at a non-existent
``backend/config/pricing_tiers.json`` (silent drift → empty tiers).

This module is the ONE loader both consume. ``PRICING_TIERS_PATH`` env var
overrides; default resolves to the real SSOT file.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

_DEFAULT_PATH = Path(__file__).resolve().parents[2] / "config" / "pricing_tiers.json"


def pricing_tiers_path() -> Path:
    """Resolve the SSOT path: env override → real core/config file."""
    env = os.environ.get("PRICING_TIERS_PATH")
    if env:
        return Path(env)
    return _DEFAULT_PATH


def load_pricing_tiers(path: Path | None = None) -> dict[str, Any]:
    """Load + validate pricing_tiers.json. Returns {} only if truly absent.

    বাংলা মন্তব্য (Rule 16 — Single Shared Capability, #3074): ঐচ্ছিক ``path``
    শুধু ops CLI override-এর জন্য (quota_enforcer --pricing-path) — এটা path
    *resolution*-এর SSOT-কে বদলায় না: সাধারণ consumer-রা কোনো আর্গুমেন্ট দেবে না,
    PRICING_TIERS_PATH env override একমাত্র pricing_tiers_path()ই resolve করে।
    """
    resolved = path or pricing_tiers_path()
    if not resolved.exists():
        return {}
    with open(resolved, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or "tiers" not in data:
        raise ValueError(f"Invalid pricing_tiers.json at {resolved}: missing 'tiers'")
    return data


def tier_allowance(tier: str, tiers: dict[str, Any]) -> dict[str, Any]:
    """Return a tier's config (fail-closed: unknown tier → empty allowance)."""
    return dict(tiers.get(tier, {}))
