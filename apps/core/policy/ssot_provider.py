"""SSOT-backed policy provider (Tower control-plane-এর সাথে সামঞ্জস্যপূর্ণ fail-closed নীতি)।

StaticPolicyProvider-এর production বদল: সিদ্ধান্ত আসে SSOT config store থেকে
(একই ধারণা Tower-এর system_configs / tool_policy grants)।
  - config পেলে: effect=allow/deny, required_scope, risk_level সেখান থেকে
  - config না পেলে: baseline নিয়ম (admin_only / required_scope) — Static-এর মতো
  - store-এ পৌঁছানো না গেলে: **fail-closed deny** (control_plane_health-এর denyMode
    নীতির ঠিক উল্টো নয় — SSOT অচল হলে অনিশ্চিত অনুমতি দেওয়ার চেয়ে অস্বীকার নিরাপদ)

client_get_config inject করা হয়: বাস্তবে এটি Tower-এর system_config_get /
control-plane DB client হবে। Cache in-memory, TTL সহ (write-through invalidate
বাস্তব store-এ থাকবে; এখানে protocol হিসেবে invalidate() দেওয়া)।
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Optional

from core.policy.capability_seam import CapabilityDefinition, CapabilityPolicyDecision

logger = logging.getLogger(__name__)


class SSOTPolicyProvider:
    def __init__(self, client_get_config: Callable[[str], dict | None],
                 ttl_s: float = 60.0, fail_closed: bool = True):
        self._client = client_get_config
        self._ttl = ttl_s
        self._fail_closed = fail_closed
        self._cache: dict[str, tuple[float, dict | None]] = {}

    def _config(self, key: str) -> dict | None:
        now = time.monotonic()
        cached = self._cache.get(key)
        if cached and cached[0] > now:
            return cached[1]
        cfg = self._client(key)  # exception হলে caller (decide) fail-closed সামলায়
        self._cache[key] = (now + self._ttl, cfg)
        return cfg

    def invalidate(self, key: str | None = None) -> None:
        if key is None:
            self._cache.clear()
        else:
            self._cache.pop(key, None)

    def decide(self, definition: CapabilityDefinition, subject_scopes: frozenset[str]) -> CapabilityPolicyDecision:
        try:
            cfg = self._config(f"tool_policy:{definition.name}")
        except Exception as e:
            logger.warning("SSOT policy অচল (%s) — %s", e, "fail-closed deny" if self._fail_closed else "baseline")
            if self._fail_closed:
                return CapabilityPolicyDecision(False, "SSOT unavailable — fail-closed deny।", risk_level=definition.risk_level)
            cfg = None
        if cfg is not None:
            effect = str(cfg.get("effect", "")).lower()
            if effect == "deny":
                return CapabilityPolicyDecision(False, "SSOT dynamic policy: deny।", risk_level=str(cfg.get("risk_level", definition.risk_level)))
            if effect == "allow":
                need = cfg.get("required_scope") or definition.required_scope
                if need and need not in subject_scopes and "*" not in subject_scopes:
                    return CapabilityPolicyDecision(False, f"Scope '{need}' প্রয়োজন (SSOT)।", risk_level=definition.risk_level)
                return CapabilityPolicyDecision(True, "SSOT dynamic policy: allow।", risk_level=str(cfg.get("risk_level", definition.risk_level)))
        # baseline (no dynamic rule)
        if definition.admin_only and "admin" not in subject_scopes:
            return CapabilityPolicyDecision(False, "Admin scope required।", risk_level=definition.risk_level)
        if definition.required_scope and definition.required_scope not in subject_scopes and "*" not in subject_scopes:
            return CapabilityPolicyDecision(False, f"Scope '{definition.required_scope}' প্রয়োজন।", risk_level=definition.risk_level)
        return CapabilityPolicyDecision(True, "Baseline অনুমোদিত (SSOT-তে dynamic rule নেই)।", risk_level=definition.risk_level)
