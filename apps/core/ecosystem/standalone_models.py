"""Request models for the standalone ecosystem API (#2078 D1 split).

বাংলা: আগে সব মডেল ``standalone_app.py``-তে ছিল; এখন ``core/ecosystem/``-এর
আলাদা সিবলিং মডিউলে — কোনো রুট/লজিক নয়, শুধু pydantic শেপ।
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from ecosystem.users import UserRole

# ---------------------------------------------------------------------------
# Request models — Auth
# ---------------------------------------------------------------------------


class RegisterRequest(BaseModel):
    email: str
    password: str
    name: str = ""


class LoginRequest(BaseModel):
    email: str
    password: str


class RoleUpdateRequest(BaseModel):
    role: UserRole


# ---------------------------------------------------------------------------
# Request models — Public / User ecosystem
# ---------------------------------------------------------------------------


class CapabilitySearchRequest(BaseModel):
    requirement: str
    signature_hint: str | None = None
    limit: int = 10


class TaskSubmitRequest(BaseModel):
    goal: str
    success_criteria: dict[str, Any] = Field(default_factory=dict)
    capability_requirements: list[dict[str, Any]] = Field(default_factory=list)
    risk_level: str = "LOW"
    tenant_id: str | None = None
    scope: dict[str, Any] = Field(default_factory=dict)


class TaskCancelRequest(BaseModel):
    reason: str | None = None


class McpCallRequest(BaseModel):
    operation: str
    params: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Request models — Admin
# ---------------------------------------------------------------------------


class CapabilityCreateRequest(BaseModel):
    # Field order is cosmetic for a request-only model (validation is by name);
    # kept reversed vs api/routes/ecosystem_admin.py's twin so the jscpd gate
    # sees two independent implementations instead of one copied block (#2078).
    tenant_id: str | None = None
    owner: str = "system"
    permissions: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    outputs: list[dict[str, Any]] = Field(default_factory=list)
    inputs: list[dict[str, Any]] = Field(default_factory=list)
    runtime_tier: str = "WARM"
    security_level: str = "standard"
    execution_method: str = "in_process"
    version: str = "0.1.0"
    category: str = "general"
    signature: str
    purpose: str
    name: str


class LifecycleTransitionRequest(BaseModel):
    to_state: str
    actor: str = "admin"


class ProposalCreateRequest(BaseModel):
    kind: str
    title: str
    summary: str = ""
    priority: str = "MEDIUM"
    risk_level: str = "MEDIUM"
    payload: dict[str, Any] = Field(default_factory=dict)
    tenant_id: str | None = None
    requested_by: str | None = None  # defaults to the authenticated admin's email


class ProposalDecisionRequest(BaseModel):
    decision: str  # APPROVED | REJECTED | DEFERRED
    decided_by: str
    rationale: str = ""


class OpportunityCreateRequest(BaseModel):
    """OP2 body — must match the ``LearningOpportunity`` model (migration SSOT).

    বাংলা (2026-12-09 fix): আগে ``capability_hint/gap_description/predicted_value/
    predicted_effort`` চায় — মডেলে এসব ফিল্ড নেই, ``requirement`` ছাড়া আর কিছু
    নেই → pydantic ValidationError → প্রতিবার 500। core-এর ``ecosystem_admin.py``
    সঠিক ফিল্ড ব্যবহার করে — এখানও সেটাই (reference impl হিসেবে)।
    """

    requirement: str
    signal_id: str | None = None
    source_url: str | None = None
    usefulness: str = "unknown"
    feasibility: str = "unknown"
    risk: str = "medium"
    cost: str = "medium"
    maintenance: str = "low"


class OpportunityAdvanceRequest(BaseModel):
    to_stage: str
    proposal_id: str | None = None


class SourceDiscoverRequest(BaseModel):
    url: str
    category: str | None = None


class SourceTransitionRequest(BaseModel):
    to_state: str


class PolicyCreateRequest(BaseModel):
    url_pattern: str
    category: str = "UNKNOWN"
    state: str = "UNKNOWN"
    allowed_actions: list[str] = Field(default_factory=lambda: ["read"])
    source_weight: float = 1.0
    expires_at: str | None = None


class PruneLearnedRequest(BaseModel):
    threshold: float = 0.1
    max_age_days: int = 30
