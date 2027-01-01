"""Tiny Brain pydantic schemas (audit 2026-12-28 split from main.py).

বাংলা মন্তব্য: এই ক্লাসগুলো আগে main.py-তেই ছিল; import surface অপরিবর্তিত —
main.py এগুলো re-import করে, তাই brain_main.<Schema> এবং golden_* মডিউলের
`from main import ...` আগের মতোই কাজ করে। Dual-path import: monorepo package
context-এ relative, isolated Docker image-এ flat top-level module।
"""

from __future__ import annotations

import re
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

try:  # monorepo package context (core.services.brain / services.brain alias)
    from .brain_capability_contract import CapabilityDiscovery, CapabilitySnapshotRequest
    from .brain_dynamic_planner import DynamicPlan, PreviousCapabilityAttempt, ReplanBudget
    from .brain_semantic_planner import SemanticIntentHint
except ImportError:  # isolated Docker image: flat modules in /app
    from brain_capability_contract import CapabilityDiscovery, CapabilitySnapshotRequest
    from brain_dynamic_planner import DynamicPlan, PreviousCapabilityAttempt, ReplanBudget
    from brain_semantic_planner import SemanticIntentHint

class AcceptanceCriterion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    criterion_id: str = Field(..., min_length=1, max_length=32, pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$")
    statement: str = Field(..., min_length=1, max_length=280)


class GoalContextItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["caller_fact", "assumption", "unknown"]
    text: str = Field(..., min_length=1, max_length=280)


class GoalContract(BaseModel):
    schema_version: Literal[1] = 1
    goal_ref: str
    acceptance_criteria: list[AcceptanceCriterion] = Field(default_factory=list, max_length=8)
    criteria_source: Literal["caller_supplied", "not_supplied"]
    context_items: list[GoalContextItem] = Field(default_factory=list, max_length=12)
    context_trust: Literal["untrusted_caller_input"] = "untrusted_caller_input"
    # F3 (Refs #2534 → #2514 F3/G3 → #4): clarification state lives at the
    # contract level (structural inputs only — never derived from prompt
    # text) so route consumers can audit it without re-parsing the goal.
    uncertainty_status: Literal["not_assessed", "needs_clarification", "clarified"] = (
        "not_assessed"
    )


class RouteRequest(CapabilitySnapshotRequest):
    task: str = Field(..., min_length=1, max_length=12_000, description="Task text; never logged by the planner")
    # Caller complexity is a floor, not authority to downgrade detected risk/work.
    complexity: Literal["low", "medium", "high"] | None = Field(None, description="Optional caller hint")
    preferred_provider: str | None = Field(None, max_length=32, description="Provider preference passed to the Gateway")
    context_length: int | None = Field(None, ge=0, le=1_000_000, description="Estimated token length")
    clarification: str | None = Field(None, max_length=2_000, description="User-provided clarification for an ambiguous continuation")
    acceptance_criteria: list[AcceptanceCriterion] = Field(default_factory=list, max_length=8)
    goal_context: list[GoalContextItem] = Field(default_factory=list, max_length=12)
    previous_attempts: list[PreviousCapabilityAttempt] = Field(default_factory=list, max_length=3)
    prior_adaptation_count: int = Field(0, ge=0, le=2)
    remaining_budget: ReplanBudget | None = None
    # Advisory semantic decision from the trusted Gateway/frontend analyzer.
    # The brain validates and raises safety boundaries from it, but never lets
    # it lower catalog-risk boundaries or authorize execution.
    semantic_intent: SemanticIntentHint | None = None
    planner_mode: Literal["legacy_keyword", "semantic_experience", "shadow"] = Field(
        "legacy_keyword",
        description="legacy_keyword (default), semantic_experience, or shadow comparison mode",
    )

    @field_validator("task")
    @classmethod
    def reject_blank_task(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("task must contain non-whitespace text")
        return value

    @model_validator(mode="after")
    def validate_goal_contract(self) -> RouteRequest:
        ids = [criterion.criterion_id for criterion in self.acceptance_criteria]
        if len(ids) != len(set(ids)):
            raise ValueError("acceptance criterion IDs must be unique")
        return self


class RouteBudget(BaseModel):
    max_steps: int = Field(..., ge=1, le=5)
    max_tool_calls: int = Field(..., ge=0, le=3)
    max_context_tokens: int = Field(..., ge=1_024, le=16_000)
    deadline_ms: int = Field(..., ge=1_000, le=30_000)


class StrategyExperience(BaseModel):
    key: str = Field(..., pattern=r"^[A-Za-z0-9][A-Za-z0-9:_-]{0,63}$")
    steps: list[str] = Field(default_factory=list, max_length=8)

    @field_validator("steps")
    @classmethod
    def validate_strategy_steps(cls, value: list[str]) -> list[str]:
        if any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9:_-]{0,63}", step) for step in value):
            raise ValueError("strategy steps must be bounded identifiers")
        return value


class RoutePlan(BaseModel):
    schema_version: int
    classifier: str
    classification_score: float = Field(..., ge=0, le=1, description="Rule-match score, not calibrated probability")
    language: Literal["bn", "bn-Latn", "en"]
    intent: str
    needs_web: bool
    freshness: Literal["none", "recent", "real_time"]
    complexity: Literal["simple", "medium", "complex"]
    security_boundary: Literal["none", "sensitive", "destructive"]
    requires_confirmation: bool
    provider_preference: str
    required_capabilities: list[str]
    strategy: StrategyExperience
    strategy_selection: dict[str, Any]
    goal_contract: GoalContract
    budget: RouteBudget
    learning_guidance: dict[str, Any] = Field(
        default_factory=lambda: {"status": "tenant_context_required", "recommended_strategy": None, "avoid_strategies": []},
        description="Tenant-scoped verified prior experience; advisory only, never execution authority",
    )
    dynamic_plan: DynamicPlan = Field(
        description="One bounded next-step proposal; execution remains Gateway/MCP-only"
    )


class VerificationEvidence(BaseModel):
    kind: Literal["test", "metric", "user_acceptance", "external_observation"]
    reference: str = Field(..., min_length=1, max_length=64)
    sha256: str = Field(..., pattern=r"^[a-fA-F0-9]{64}$")


class CriterionVerification(BaseModel):
    model_config = ConfigDict(extra="forbid")

    criterion_id: str = Field(..., min_length=1, max_length=32, pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$")
    status: Literal["satisfied", "partially_satisfied", "not_satisfied", "unverified"]
    evidence: list[VerificationEvidence] = Field(default_factory=list, max_length=8)


class OutcomeEvaluationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision_id: UUID
    tenant_id: str = Field(..., min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9:_-]{0,63}$")
    acceptance_criteria: list[AcceptanceCriterion] = Field(..., min_length=1, max_length=8)
    results: list[CriterionVerification] = Field(..., min_length=1, max_length=8)
    verified_by: str = Field(..., pattern=r"^[A-Za-z0-9][A-Za-z0-9:_-]{0,63}$")
    blocker_code: Literal[
        "permission_denied", "capability_unavailable", "missing_input", "budget_exhausted",
        "user_cancelled", "external_dependency_failed",
    ] | None = None

    @model_validator(mode="after")
    def require_exact_criterion_coverage(self) -> OutcomeEvaluationRequest:
        criterion_ids = [item.criterion_id for item in self.acceptance_criteria]
        result_ids = [item.criterion_id for item in self.results]
        if len(criterion_ids) != len(set(criterion_ids)) or len(result_ids) != len(set(result_ids)):
            raise ValueError("criterion IDs must be unique")
        if set(criterion_ids) != set(result_ids):
            raise ValueError("verification results must cover exactly the supplied acceptance criteria")
        return self


class EvaluatedCriterion(BaseModel):
    criterion_id: str
    status: Literal["satisfied", "partially_satisfied", "not_satisfied", "unverified"]
    evidence_digests: list[str] = Field(default_factory=list, max_length=8)


class OutcomeEvaluationResponse(BaseModel):
    decision_id: str
    status: Literal["fulfilled", "partially_fulfilled", "blocked", "unverified"]
    verifier_trusted: bool
    verified_by: str
    blocker_code: str | None = None
    criteria: list[EvaluatedCriterion] = Field(default_factory=list, max_length=8)
    note: str = (
        "This is a deterministic aggregation of allowlisted verifier assertions and evidence digests, "
        "not an independent inspection of external evidence."
    )


class ExperienceRecordRequest(BaseModel):
    decision_id: UUID
    tenant_id: str = Field(..., min_length=1, max_length=64)
    goal: str = Field(..., min_length=1, max_length=12_000, description="Used transiently; raw text is not persisted")
    strategy: StrategyExperience
    outcome: Literal["success", "failure", "partial"]
    consent_to_learn: bool = False
    verified: bool = False
    verified_by: str = Field("unverified", pattern=r"^[A-Za-z0-9][A-Za-z0-9:_-]{0,63}$")
    verification_evidence: list[VerificationEvidence] = Field(default_factory=list, max_length=8)

    @field_validator("goal")
    @classmethod
    def reject_blank_goal(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("goal must contain non-whitespace text")
        return value

    @model_validator(mode="after")
    def require_evidence_for_verified_result(self) -> ExperienceRecordRequest:
        if self.verified and (self.outcome not in {"success", "failure"} or not self.verification_evidence):
            raise ValueError("verified success/failure requires verification evidence")
        return self


class PlannerComparison(BaseModel):
    mode: Literal["shadow"] = "shadow"
    agree: bool
    differences: list[str] = Field(default_factory=list, max_length=12)
    legacy: dict[str, Any]
    semantic: dict[str, Any]


class RouteDecision(BaseModel):
    decision_id: str
    # The Gateway, not this 512MB planner, resolves a live provider/model.
    recommended_model: str = "auto"
    tier: Literal["fast", "balanced", "reasoning", "human_review"]
    estimated_latency_ms: int | None = None  # unknown until measured against a live route
    delegation_url: str | None = None  # never expose a provider URL/key path from the planner
    delegation_target: str = "supremeai_gateway"
    plan: RoutePlan
    capability_discovery: CapabilityDiscovery = Field(default_factory=lambda: CapabilityDiscovery(status="tenant_context_required"))
    cached: bool = False
    # #2598 permanent-todo 1 (path ক): code→image advisory — isolated image-এ
    # core package নেই, তাই flat parity-copy থেকে advisory; dispatch platform-এ।
    visual_route: dict[str, Any] | None = None
    planner_comparison: PlannerComparison | None = None


class CognitiveEvalRequest(BaseModel):
    prompt: str
    options: list[str]


class CognitiveEvalResponse(BaseModel):
    selected_option: str
    confidence: float
    reasoning: str


class SecurityAssessmentRequest(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=4_000)
    task_type: Literal["guidance", "test_request", "result_report"] = "guidance"
    target_environment: Literal["unknown", "production", "staging", "local_test"] = "unknown"
    target_host: str | None = Field(None, max_length=253)
    authorization_confirmed: bool = False
    assessment_status: Literal["unknown", "complete", "partial", "failed", "not_assessed"] = "unknown"
    confirmed_findings: int = Field(0, ge=0, le=10_000)


class SecurityAssessmentDecision(BaseModel):
    intent: str
    decision: str
    target_environment: str
    authorization_required: bool
    human_approval_required: bool
    execution_allowed: bool
    dispatch_mode: str
    assessment_status: str | None = None
    confirmed_findings: int | None = None
    conclusion: str


class PRRiskRequest(BaseModel):
    pr_number: int = Field(..., description="Pull request number")
    files: list[str] = Field(default_factory=list, description="Changed file paths")
    diff_stats: dict[str, int] = Field(default_factory=dict, description="additions/deletions")
    ci_test_status: str = Field("100%_PASS", description="CI test status")


class PRRiskDecision(BaseModel):
    verdict: str = Field(..., description="AUTO_MERGE or HUMAN_REVIEW")
    risk_level: str = Field(..., description="LOW or HIGH")
    confidence: float = Field(..., description="0..1 confidence")
    reasoning: str = Field(..., description="Short reasoning")


class TeachEvidenceItem(BaseModel):
    """Teaching packet-এর প্রমাণ-আইটেম — experience evidence-চুক্তির হুবহু আকৃতি (#3306)।"""

    kind: Literal["test", "metric", "user_acceptance", "external_observation"]
    reference: str = Field(..., min_length=1, max_length=64)
    sha256: str = Field(..., pattern=r"^[a-fA-F0-9]{64}$")


class TeachPacketRequest(BaseModel):
    """Verified Agent-to-Brain Continuous Teaching packet (#3306).

    বাংলা: যেকোনো AI agent এটা পাঠাতে পারে (brain token) — intake সবসময়
    Quarantine; promotion শুধুই ৪-গেট পার হলে (teaching_verifier.py)।
    `consent_to_learn` বাধ্যতামূলক — consent ছাড়া কিছুই শেখানো যায় না।
    """

    teacher_agent: str = Field(..., min_length=1, max_length=64)
    category: str = Field(..., min_length=1, max_length=32)
    goal: str = Field(..., min_length=1, max_length=800)
    strategy_key: str = Field(..., min_length=1, max_length=64)
    strategy_steps: list[str] = Field(..., min_length=1, max_length=8)
    notes: str = Field("", max_length=400)
    evidence: list[TeachEvidenceItem] = Field(default_factory=list, max_length=8)
    consent_to_learn: bool = False
