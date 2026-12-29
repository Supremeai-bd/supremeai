"""Capability Policy Seam + sandbox tiers + one-time approval + plan gate + hot-reload routing।

DeepSeek Harness-এর Capability Seam (Definition/Provider/Consumer) প্যাটার্নের Python রূপ।
SupremeAI-এর বাস্তব জায়গা:
  - Python পাশে:  apps/core/policy/action_policy.py, apps/core/agents/runtime/agent_tool_policy.py
  - MCP Tower-এ:  infra/mcp-control-plane-এর policy layer (supremeai-public#1218)
                  ⚠️ dist/ হলো compiled output — আসল source খুঁজে সেখানে কাজ করতে হবে।

নকশা: agent loop শুধু "Definition + Seam" জানে; provider (আসল সিদ্ধান্ত) বদলানো যায়
loop-কে না ছুঁয়ে। Preview হলো read-only — execution ছাড়াই "কেন deny হবে" জানা যায়
(এখন Tower-এ policy_preview পর্যন্ত viewer scope-এ forbidden — সেটাই UX সমস্যা)।
"""

from __future__ import annotations

# --- SupremeAI feature-flag pattern (agent_tool_policy-এর মতো: surface-এ flag চেক, default OFF) ---
import os as _os

FEATURE_FLAG = "SUPREMEAI_CAPABILITY_SEAM_ENABLED"


def _feature_enabled() -> bool:
    return _os.environ.get(FEATURE_FLAG, "").lower() in ("1", "true", "yes")

import hashlib
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Optional, Protocol


# ---------------------------------------------------------------- definitions
class SandboxTier(StrEnum):
    READ_ONLY = "read-only"
    WORKSPACE_WRITE = "workspace-write"
    DANGER_FULL_ACCESS = "danger-full-access"


_TIER_ORDER = {SandboxTier.READ_ONLY: 0, SandboxTier.WORKSPACE_WRITE: 1, SandboxTier.DANGER_FULL_ACCESS: 2}


@dataclass(frozen=True)
class CapabilityDefinition:
    name: str
    required_scope: str = ""
    risk_level: str = "R0"  # R0..R3
    sandbox_tier: SandboxTier = SandboxTier.READ_ONLY
    destructive: bool = False
    admin_only: bool = False


@dataclass
class CapabilityPolicyDecision:
    allowed: bool
    reason: str
    preview_only: bool = False
    requires_one_time_approval: bool = False
    risk_level: str = "R0"


class PolicyProvider(Protocol):
    def decide(self, definition: CapabilityDefinition, subject_scopes: frozenset[str]) -> CapabilityPolicyDecision:
        ...


class StaticPolicyProvider:
    """Scope-ভিত্তিক সহজ provider — আসল Tower provider বদলে এখানে বসবে।"""

    def __init__(self, deny: set[str] | None = None, one_time_for_risk: tuple[str, ...] = ("R2", "R3")):
        self.deny = deny or set()
        self.one_time_for_risk = tuple(one_time_for_risk)

    def decide(self, definition: CapabilityDefinition, subject_scopes: frozenset[str]) -> CapabilityPolicyDecision:
        if definition.name in self.deny:
            return CapabilityPolicyDecision(False, f"'{definition.name}' dynamic policy দিয়ে deny করা (admin restriction)।", risk_level=definition.risk_level)
        if definition.admin_only and "admin" not in subject_scopes:
            return CapabilityPolicyDecision(False, "Admin scope required।", risk_level=definition.risk_level)
        if definition.required_scope and definition.required_scope not in subject_scopes and "*" not in subject_scopes:
            return CapabilityPolicyDecision(False, f"Scope '{definition.required_scope}' প্রয়োজন, subject-এর কাছে নেই।", risk_level=definition.risk_level)
        if definition.risk_level in self.one_time_for_risk or definition.destructive:
            return CapabilityPolicyDecision(True, "অনুমোদিত, তবে একবারের approval token লাগবে।", requires_one_time_approval=True, risk_level=definition.risk_level)
        return CapabilityPolicyDecision(True, "অনুমোদিত।", risk_level=definition.risk_level)


# ---------------------------------------------------------------- one-time token
class OneTimeApprovalToken:
    """স্থায়ী permission নয় — নির্দিষ্ট একটি অ্যাকশনের জন্য একবারের অনুমতি।"""

    def __init__(self, secret_seed: str = "local-dev-seed"):
        self._seed = secret_seed
        self._issued: dict[str, dict] = {}

    def issue(self, capability: str, subject: str, ttl_s: float = 120.0) -> str:
        raw = f"{self._seed}|{capability}|{subject}|{time.time_ns()}"
        token = hashlib.sha256(raw.encode()).hexdigest()[:24]
        self._issued[token] = {"capability": capability, "subject": subject, "expires": time.monotonic() + ttl_s, "used": False}
        return token

    def redeem(self, token: str, capability: str, subject: str) -> bool:
        rec = self._issued.get(token)
        if not rec or rec["used"]:
            return False
        if time.monotonic() > rec["expires"]:
            return False
        if rec["capability"] != capability or rec["subject"] != subject:
            return False  # ভুল subject/capability দিয়ে redeem হয় না, এবং token নষ্টও হয় না
        rec["used"] = True
        return True


# ---------------------------------------------------------------- the seam
class CapabilitySeam:
    """Definition registry + provider-এর ওপর একমাত্র দরজা (consumer শুধু এটাই জানে)।"""

    def __init__(self, provider: PolicyProvider, token_service: OneTimeApprovalToken | None = None):
        self.provider = provider
        self.tokens = token_service or OneTimeApprovalToken()
        self._definitions: dict[str, CapabilityDefinition] = {}

    def register(self, definition: CapabilityDefinition) -> None:
        self._definitions[definition.name] = definition

    def preview(self, capability: str, subject_scopes: frozenset[str]) -> CapabilityPolicyDecision:
        """Execution ছাড়া সিদ্ধান্ত দেখা — viewer scope-এর জন্যও নিরাপদ।"""
        d = self.provider.decide(self._definitions[capability], subject_scopes)
        d.preview_only = True
        return d

    def authorize(
        self,
        capability: str,
        subject: str,
        subject_scopes: frozenset[str],
        granted_tier: SandboxTier = SandboxTier.READ_ONLY,
        approval_token: str | None = None,
    ) -> CapabilityPolicyDecision:
        definition = self._definitions[capability]
        decision = self.provider.decide(definition, subject_scopes)
        if not decision.allowed:
            return decision
        if _TIER_ORDER[granted_tier] < _TIER_ORDER[definition.sandbox_tier]:
            if approval_token and self.tokens.redeem(approval_token, capability, subject):
                return CapabilityPolicyDecision(True, "one-time approval দিয়ে sandbox tier escalation অনুমোদিত।", risk_level=definition.risk_level)
            return CapabilityPolicyDecision(
                False,
                f"Sandbox tier '{definition.sandbox_tier}' প্রয়োজন, granted '{granted_tier}'। one-time approval নিন।",
                requires_one_time_approval=True,
                risk_level=definition.risk_level,
            )
        if decision.requires_one_time_approval:
            if approval_token and self.tokens.redeem(approval_token, capability, subject):
                return CapabilityPolicyDecision(True, "one-time approval token গৃহীত।", risk_level=definition.risk_level)
            return CapabilityPolicyDecision(False, "এই capability-র জন্য one-time approval token প্রয়োজন।", requires_one_time_approval=True, risk_level=definition.risk_level)
        return decision


# ---------------------------------------------------------------- plan -> approve gate
@dataclass
class PlanProposal:
    plan_id: str
    summary: str
    capability: str
    state: str = "pending"  # pending | approved | rejected | executed


class PlanApprovalGate:
    """DAG planner-এর আউটপুটের ওপর chat-facing অনুমোদন স্তর (Cline Plan vs Act-এর আদলে)।"""

    def __init__(self):
        self._plans: dict[str, PlanProposal] = {}

    def propose(self, plan_id: str, summary: str, capability: str) -> PlanProposal:
        p = PlanProposal(plan_id=plan_id, summary=summary, capability=capability)
        self._plans[plan_id] = p
        return p

    def approve(self, plan_id: str) -> PlanProposal:
        p = self._plans[plan_id]
        if p.state != "pending":
            raise ValueError(f"plan '{plan_id}' অনুমোদনযোগ্য নয় (state={p.state})")
        p.state = "approved"
        return p

    def reject(self, plan_id: str) -> PlanProposal:
        p = self._plans[plan_id]
        p.state = "rejected"
        return p

    def mark_executed(self, plan_id: str) -> PlanProposal:
        p = self._plans[plan_id]
        if p.state != "approved":
            raise PermissionError(f"approve ছাড়া execute নয় (state={p.state})")
        p.state = "executed"
        return p


# ---------------------------------------------------------------- per-request hot-reload routing config
@dataclass
class RoutingConfig:
    version: int
    task_model_map: dict[str, str]
    fallback_chain: list[str] = field(default_factory=list)


class RoutingConfigStore:
    """পরের request থেকেই নতুন config কার্যকর — সার্ভার restart লাগে না।"""

    def __init__(self, initial: RoutingConfig):
        self._current = initial

    def update(self, task_model_map: dict[str, str], fallback_chain: list[str] | None = None) -> RoutingConfig:
        self._current = RoutingConfig(
            version=self._current.version + 1,
            task_model_map=dict(task_model_map),
            fallback_chain=list(fallback_chain or self._current.fallback_chain),
        )
        return self._current

    def for_request(self, task: str) -> RoutingConfig:
        """প্রতি request-এ সর্বশেষ config পড়া হয় (hot-reload-এর মূল জায়গা)।"""
        return self._current
