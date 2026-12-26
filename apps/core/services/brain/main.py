"""SupremeAI Tiny Brain Backend — a lightweight, bounded planning service.

বাংলা: 512MB-উপযোগী deterministic Layer-A planner; এটি নিজে model inference,
provider selection, বা tool execution করে না। Live model নির্বাচন ও কাজের execution
শুধু trusted Gateway/MCP policy boundary-তে হবে।
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any, Literal
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security.api_key import APIKeyHeader
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

if __package__ == "core.services.brain":
    from core.services.brain.brain_capability_contract import (
        CapabilityDiscovery,
        CapabilitySnapshotRequest,
        build_capability_discovery,
    )
    from core.services.brain.brain_dynamic_planner import (
        DynamicPlan,
        PreviousCapabilityAttempt,
        ReplanBudget,
        build_dynamic_plan,
    )
    from core.services.brain.brain_semantic_planner import (
        SemanticIntentHint,
        build_semantic_discovery,
        build_semantic_plan,
    )
    from core.services.brain.experience_store import (
        ExperienceStoreUnavailable,
        get_experience_store,
    )
    from core.services.brain.router import build_route_plan
    from core.services.brain.visual_advisory import build_visual_advisory
else:  # The isolated Docker image runs ``uvicorn main:app`` from /app.
    from brain_capability_contract import (
        CapabilityDiscovery,
        CapabilitySnapshotRequest,
        build_capability_discovery,
    )
    from brain_dynamic_planner import (
        DynamicPlan,
        PreviousCapabilityAttempt,
        ReplanBudget,
        build_dynamic_plan,
    )
    from brain_semantic_planner import (
        SemanticIntentHint,
        build_semantic_discovery,
        build_semantic_plan,
    )
    from experience_store import ExperienceStoreUnavailable, get_experience_store
    from router import build_route_plan
    from visual_advisory import build_visual_advisory

if __package__:
    from .security_policy import evaluate_security_assessment
else:  # Docker runs this file as top-level `main` from the isolated image.
    from security_policy import evaluate_security_assessment

# Configure logging
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
)
logger = logging.getLogger("supremeai.tiny_brain")

# Auth header definition
API_KEY_NAME = "x-brain-token"
api_key_header = APIKeyHeader(name=API_KEY_NAME, auto_error=False)
experience_write_header = APIKeyHeader(name="x-brain-experience-write-token", auto_error=False)

BRAIN_AUTH_TOKEN = os.getenv("BRAIN_AUTH_TOKEN", "")

# Bounded worker-local cache for deterministic route decisions.
DECISION_CACHE: dict[tuple[str, str | None, str | None, int | None], dict[str, Any]] = {}
CACHE_MAX_ENTRIES = 500


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info(">>> Booting SupremeAI 512MB Micro-AI Brain Backend...")
    yield
    logger.info(">>> Shutting down SupremeAI Tiny AI Brain Backend...")


app = FastAPI(
    title="SupremeAI Tiny Brain Service",
    description="Lightweight 512MB deterministic task planner; model execution remains in the Gateway.",
    version="1.0.0",
    lifespan=lifespan,
)

# CORS — explicit trusted origins only (no wildcard with credentials)
#
# The default used to be one comma-joined string literal, which had two problems
# the other CORS defaults did not: no env var could ADD an origin (the literal
# replaced the list rather than seeding it), and the canonical Studio origin
# from config/service_registry.yaml was absent while retired hosts were present.
# The floor comes from core.middleware.cors_policy when available; if deployed
# in an isolated container context where `core` is not packaged, a defensive fallback is used.
try:
    from core.middleware.cors_policy import (  # noqa: E402
        DEFAULT_USER_ALLOWED_ORIGINS as _BRAIN_ORIGIN_FLOOR,
    )
except (ImportError, ModuleNotFoundError):
    # বাংলা মন্তব্য: আইসোলেটেড ব্রেন ডকার কন্টেইনারে `core` প্যাকেজ অনুপস্থিত থাকলে নিরাপদ ফলব্যাক অরিজিন
    _BRAIN_ORIGIN_FLOOR = (
        "https://supremeai-studio.pages.dev",
        "https://studio.supremeai.lat",
    )

_DEV_ORIGINS = ("http://localhost:5173", "http://127.0.0.1:5173")

# বাংলা (#2199): নিচের রেজোলিউশনটা এখন একটা নামকরা ফাংশন (`resolve_brain_origins`) —
# আগে টেস্ট `exec(src[start:end])` দিয়ে মডিউলের টুকরো চালাত, যেটা semgrep-এর
# `supremeai-no-raw-eval` রুল ভাঙে (Tier-1 লাল)। সোর্স এক্সিকিউট না করে ফাংশনটা
# ইমপোর্ট করে কল করা হয় — একই লজিক, কোনো exec নেই।


def resolve_brain_origins(env_value: str | None = None) -> list[str]:
    """CORS allow_origins: env ADDs origins, the shared floor can never be evicted."""
    raw = os.getenv("CORS_ORIGINS", "") if env_value is None else env_value
    env_origins = [o.strip() for o in raw.split(",") if o.strip() and o.strip() != "*"]
    return list(dict.fromkeys([*env_origins, *_BRAIN_ORIGIN_FLOOR, *_DEV_ORIGINS]))


ALLOWED_ORIGINS = resolve_brain_origins()
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    # Credentialed CORS must not reflect arbitrary request headers. These are
    # the only headers used by this service's browser-facing API contract.
    allow_headers=["Accept", "Authorization", "Content-Type", API_KEY_NAME],
)

# বাংলা মন্তব্য (#2455/#2451): isolated Brain image-এ shared core/Gateway package নেই।
# তাই API-safe report-only baseline এখানেই; test Gateway baseline-এর সাথে parity ধরে।
BRAIN_SECURITY_HEADERS: dict[str, str] = {
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy-Report-Only": (
        "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    ),
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "interest-cohort=()",
}


@app.middleware("http")
async def brain_security_headers(request: Request, call_next):
    """বাংলা: CORS preflight-সহ Brain-এর প্রতিটি HTTP response-এ baseline stamp করে।"""
    response = await call_next(request)
    for name, value in BRAIN_SECURITY_HEADERS.items():
        response.headers[name] = value
    return response


def _is_production_runtime() -> bool:
    return (
        os.getenv("ENV", "").strip().lower() in {"production", "prod", "staging"}
        or os.getenv("RENDER", "").strip().lower() == "true"
    )


def verify_brain_token(token: str | None = Depends(api_key_header)) -> bool:
    """Validate internal microservice authorization (fail-closed in production)."""
    expected = (os.getenv("BRAIN_AUTH_TOKEN") or BRAIN_AUTH_TOKEN or "").strip()
    if not expected:
        if _is_production_runtime():
            raise HTTPException(
                status_code=503,
                detail="Brain authentication token is not configured",
            )
        return True
    if not token or not hmac.compare_digest(token, expected):
        raise HTTPException(status_code=401, detail="Unauthorized brain access")
    return True


def verify_experience_writer(token: str | None = Depends(experience_write_header)) -> bool:
    """Require a separate internal credential for writing learning experiences."""
    expected = os.getenv("BRAIN_EXPERIENCE_WRITE_TOKEN", "").strip()
    if not expected:
        raise HTTPException(status_code=503, detail="Brain experience write credential is not configured")
    if not token or not hmac.compare_digest(token, expected):
        raise HTTPException(status_code=401, detail="Unauthorized experience writer")
    return True


# Schemas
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


@app.get("/")
def root():
    return {
        "service": "supremeai-tiny-brain",
        "status": "online",
        "memory_profile": "512MB-optimized",
        "timestamp": time.time(),
    }


@app.get("/health")
def health():
    experience_store = get_experience_store()
    return {
        "status": "healthy",
        "cache_size": len(DECISION_CACHE),
        "experience_learning": "configured" if experience_store else "disabled_not_configured",
        "uptime": time.time(),
    }


@app.get("/release")
def release():
    service = os.getenv("RENDER_SERVICE_NAME") or "supremeai-tiny-brain"
    try:
        from core.deployment.release_identity import build_release_payload
        # বাংলা মন্তব্য (#1050/#1060 root-fix): মনোরিপোতে SSOT ডেলিগেশন; আইসোলেটেড Docker কনটেইনারে ফলব্যাক।
        return build_release_payload(service=service)
    except ImportError:
        return {
            "service": service,
            "environment": os.getenv("ENVIRONMENT", "production"),
            "commit": os.getenv("RENDER_GIT_COMMIT") or os.getenv("GITHUB_SHA") or "",
            "build_id": os.getenv("RENDER_DEPLOY_ID") or "",
        }


def assess_uncertainty_status(req: RouteRequest) -> Literal[
    "not_assessed", "needs_clarification", "clarified"
]:
    """Contract-level clarification state from structural inputs only.

    F3 (Refs #2534 → #2514 F3/G3 → #4): never scans task/prompt text —
    only the explicit ``clarification`` field and the caller-reported
    attempt history. Mirrors the dynamic planner's structural rule
    (partial attempt + no clarification → clarification needed), while
    staying independent of the capability catalog: at contract level a
    reported partial attempt is a fact regardless of live names.
    """
    if req.clarification and req.clarification.strip():
        return "clarified"
    if any(attempt.outcome == "partial" for attempt in req.previous_attempts):
        return "needs_clarification"
    return "not_assessed"


def _complexity_rank_value(value: str) -> int:
    return {"simple": 0, "medium": 1, "complex": 2}.get(value, 0)


def _learning_guidance_for_task(req: RouteRequest) -> dict[str, Any]:
    learning_guidance: dict[str, Any] = {
        "status": "tenant_context_required",
        "recommended_strategy": None,
        "avoid_strategies": [],
    }
    if req.tenant_id:
        store = get_experience_store()
        if store is None:
            learning_guidance["status"] = "disabled_not_configured"
        else:
            try:
                learning_guidance = store.recall(tenant_id=req.tenant_id, goal=req.task)
            except (ExperienceStoreUnavailable, ValueError):
                logger.warning("Tiny Brain experience recall unavailable; continuing without learned guidance")
                learning_guidance = {
                    "status": "unavailable",
                    "recommended_strategy": None,
                    "avoid_strategies": [],
                }
    return learning_guidance


def _semantic_planner_kwargs(
    req: RouteRequest,
    provider_hint: str,
    learning_guidance: dict[str, Any],
) -> dict[str, Any]:
    return {
        "capabilities": req.capabilities,
        "semantic_intent": req.semantic_intent,
        "learning_guidance": learning_guidance,
        "complexity_hint": req.complexity,
        "context_length": req.context_length,
        "preferred_provider": provider_hint,
        "goal_context_count": len(req.goal_context),
        "clarification_provided": bool(req.clarification and req.clarification.strip()),
    }


def _record_shadow_telemetry(
    decision_id: str,
    tenant_id: str | None,
    comparison: PlannerComparison,
) -> None:
    """Best-effort shadow comparison persistence; never affects routing.

    Bounded telemetry only (intent identifiers, difference field names,
    scores) — the raw task/hint payloads are never stored. Skipped silently
    when durable storage is not configured; any failure is logged without
    payload details and swallowed.
    """
    try:
        store = get_experience_store()
        if store is None:
            return
        store.record_shadow_comparison(
            decision_id=decision_id,
            tenant_id=tenant_id,
            comparison=comparison.model_dump(),
        )
    except Exception:
        logger.warning("Tiny Brain shadow telemetry unavailable; continuing without it")


def _semantic_planner_for_request(
    req: RouteRequest,
    provider_hint: str,
    learning_guidance: dict[str, Any],
) -> dict[str, Any]:
    planning_context = "\n".join(
        [
            req.clarification or "",
            *(criterion.statement for criterion in req.acceptance_criteria),
            *(item.text for item in req.goal_context),
        ]
    )
    return build_semantic_plan(
        f"{req.task}\n{planning_context}",
        **_semantic_planner_kwargs(req, provider_hint, learning_guidance),
    )


@app.post("/v1/brain/route", response_model=RouteDecision)
def route_task(req: RouteRequest, authorized: bool = Depends(verify_brain_token)):
    """Plan a task and surface tenant-scoped, verified experience as advisory input."""
    task_digest = hashlib.sha256(req.task.encode("utf-8")).hexdigest()
    provider_hint = (req.preferred_provider or "auto").strip().lower() or "auto"
    semantic_digest = hashlib.sha256(
        req.semantic_intent.model_dump_json().encode("utf-8")
    ).hexdigest() if req.semantic_intent is not None else None
    cache_key = (task_digest, req.complexity, provider_hint, req.context_length, semantic_digest, req.planner_mode)
    decision_id = str(uuid.uuid4())

    # Never cache tenant-specific plans, learning, or catalog snapshots. For
    # anonymous/local requests, cache only the deterministic scaffold.
    if (
        req.tenant_id is None
        and not req.capabilities
        and not req.previous_attempts
        and not req.clarification
        and not req.acceptance_criteria
        and not req.goal_context
        and req.semantic_intent is None
        and (cached_result := DECISION_CACHE.get(cache_key))
    ):
        cached_decision = {**cached_result, "decision_id": decision_id, "cached": True}
        cached_plan = dict(cached_decision["plan"])
        cached_goal_contract = dict(cached_plan["goal_contract"])
        cached_goal_contract["goal_ref"] = decision_id
        cached_plan["goal_contract"] = cached_goal_contract
        cached_decision["plan"] = cached_plan
        return cached_decision

    legacy_plan = build_route_plan(
        req.task,
        complexity_hint=req.complexity,
        context_length=req.context_length,
        preferred_provider=provider_hint,
    )
    learning_guidance = _learning_guidance_for_task(req)
    # Legacy mode keeps the old zero-overhead path: the semantic planner runs
    # only for shadow comparison or when it is the active planner.
    semantic_plan: dict[str, Any] = (
        _semantic_planner_for_request(req, provider_hint, learning_guidance)
        if req.planner_mode != "legacy_keyword"
        else {}
    )

    planner_comparison: PlannerComparison | None = None
    if req.planner_mode == "shadow":
        differences: list[str] = []
        if legacy_plan["intent"] != semantic_plan["intent"]:
            differences.append("intent")
        if legacy_plan["requires_confirmation"] != semantic_plan["requires_confirmation"]:
            differences.append("requires_confirmation")
        if legacy_plan["security_boundary"] != semantic_plan["security_boundary"]:
            differences.append("security_boundary")
        if legacy_plan["complexity"] != semantic_plan["complexity"]:
            differences.append("complexity")
        if legacy_plan["required_capabilities"] != semantic_plan["required_capabilities"]:
            differences.append("required_capabilities")
        if legacy_plan["needs_web"] != semantic_plan["needs_web"]:
            differences.append("needs_web")
        if legacy_plan["freshness"] != semantic_plan["freshness"]:
            differences.append("freshness")
        planner_comparison = PlannerComparison(
            agree=not differences,
            differences=differences[:12],
            legacy={
                "intent": legacy_plan["intent"],
                "complexity": legacy_plan["complexity"],
                "security_boundary": legacy_plan["security_boundary"],
                "requires_confirmation": legacy_plan["requires_confirmation"],
                "required_capabilities": legacy_plan["required_capabilities"],
                "needs_web": legacy_plan["needs_web"],
                "freshness": legacy_plan["freshness"],
                "classification_score": legacy_plan["classification_score"],
            },
            semantic={
                "intent": semantic_plan["intent"],
                "complexity": semantic_plan["complexity"],
                "security_boundary": semantic_plan["security_boundary"],
                "requires_confirmation": semantic_plan["requires_confirmation"],
                "required_capabilities": semantic_plan["required_capabilities"],
                "needs_web": semantic_plan["needs_web"],
                "freshness": semantic_plan["freshness"],
                "classification_score": semantic_plan["classification_score"],
                "classifier": semantic_plan["classifier"],
                "abstain": semantic_plan["abstain"],
            },
        )
        _record_shadow_telemetry(decision_id, req.tenant_id, planner_comparison)

    if req.planner_mode == "semantic_experience":
        plan_source: dict[str, Any] = semantic_plan
        # Safety floor: never let a semantic hint lower the legacy keyword
        # boundary. This is transitional; catalog risk can also raise it.
        if legacy_plan["security_boundary"] == "destructive" or semantic_plan["security_boundary"] == "destructive":
            plan_source["security_boundary"] = "destructive"
        elif legacy_plan["security_boundary"] == "sensitive" or semantic_plan["security_boundary"] == "sensitive":
            plan_source["security_boundary"] = "sensitive"
        if legacy_plan["requires_confirmation"] or semantic_plan["requires_confirmation"]:
            plan_source["requires_confirmation"] = True
        if _complexity_rank_value(plan_source["complexity"]) < _complexity_rank_value(legacy_plan["complexity"]):
            plan_source["complexity"] = legacy_plan["complexity"]
        if plan_source["requires_confirmation"] and "human_review" not in plan_source["required_capabilities"]:
            plan_source["required_capabilities"] = [*plan_source["required_capabilities"], "human_review"]
    else:
        plan_source = legacy_plan
    plan: dict[str, Any] = dict(plan_source)
    plan["goal_contract"] = GoalContract(
        goal_ref=decision_id,
        acceptance_criteria=req.acceptance_criteria,
        criteria_source="caller_supplied" if req.acceptance_criteria else "not_supplied",
        context_items=req.goal_context,
        uncertainty_status=assess_uncertainty_status(req),
    ).model_dump()
    plan["learning_guidance"] = learning_guidance
    recommended = learning_guidance.get("recommended_strategy")
    if isinstance(recommended, dict) and isinstance(recommended.get("strategy"), dict):
        # Reapply prior method only as a bounded advisory. The Gateway must still
        # validate capabilities, policy, approvals, and the current request.
        plan["strategy_selection"] = {
            "strategy": StrategyExperience.model_validate(recommended["strategy"]).model_dump(),
            "source": "verified_experience",
            "advisory_only": True,
            "verified_successes": int(recommended.get("verified_successes", 0)),
            "evidence_refs": recommended.get("evidence_refs", [])[:4],
            "avoid_strategies": [
                item.get("strategy", {}).get("key")
                for item in learning_guidance.get("avoid_strategies", [])
                if isinstance(item, dict) and isinstance(item.get("strategy"), dict)
            ][:3],
        }
    else:
        plan["strategy_selection"] = {
            "strategy": plan["strategy"],
            "source": "deterministic_seed",
            "advisory_only": True,
            "avoid_strategies": [
                item.get("strategy", {}).get("key")
                for item in learning_guidance.get("avoid_strategies", [])
                if isinstance(item, dict) and isinstance(item.get("strategy"), dict)
            ][:3],
        }

    tier = {
        "simple": "fast",
        "medium": "balanced",
        "complex": "reasoning",
    }[plan["complexity"]]
    if plan["requires_confirmation"]:
        tier = "human_review"

    planning_context = "\n".join(
        [
            req.clarification or "",
            *(criterion.statement for criterion in req.acceptance_criteria),
            *(item.text for item in req.goal_context),
        ]
    )
    if req.planner_mode == "semantic_experience":
        discovery = build_capability_discovery(
            tenant_id=req.tenant_id,
            catalog_revision=req.capability_catalog_revision,
            snapshot_id=req.capability_snapshot_id,
            capabilities=req.capabilities,
        )
        semantic_discovery = build_semantic_discovery(
            f"{req.task}\n{planning_context}",
            **_semantic_planner_kwargs(req, provider_hint, learning_guidance),
        )
        # Keep existing discovery audit fields, but let semantic ranking choose
        # matches when it is the active planner.
        discovery = discovery.model_copy(
            update={
                "query_fingerprint": semantic_discovery["query_fingerprint"],
                "matches": semantic_discovery["matches"],
                "normalized_domains": semantic_discovery["normalized_domains"],
                "status": semantic_discovery["status"],
            }
        )
    else:
        discovery = build_capability_discovery(
            tenant_id=req.tenant_id,
            catalog_revision=req.capability_catalog_revision,
            snapshot_id=req.capability_snapshot_id,
            capabilities=req.capabilities,
        )
    plan["dynamic_plan"] = build_dynamic_plan(
        goal=f"{req.task}\n{planning_context}",
        capabilities=req.capabilities,
        budget=plan["budget"],
        requires_confirmation=plan["requires_confirmation"],
        security_boundary=plan["security_boundary"],
        previous_attempts=req.previous_attempts,
        prior_adaptation_count=req.prior_adaptation_count,
        remaining_budget=req.remaining_budget.model_dump() if req.remaining_budget else None,
        clarification_provided=bool(req.clarification and req.clarification.strip()),
    ).model_dump()

    decision = {
        "decision_id": decision_id,
        "recommended_model": "auto",
        "tier": tier,
        "estimated_latency_ms": None,
        "delegation_url": None,
        "delegation_target": "supremeai_gateway",
        "plan": plan,
        "capability_discovery": discovery.model_dump(),
        "cached": False,
        "planner_comparison": planner_comparison.model_dump() if planner_comparison else None,
    }

    # #2598 permanent-todo 1 (path ক): image intent থাকলে advisory route যোগ —
    # render/dispatch কখনো এখানে নয় (advisory_only), caller platform-এ পাঠায়।
    visual_advisory = build_visual_advisory(req.task)
    if visual_advisory is not None:
        decision["visual_route"] = visual_advisory

    # Only tenant-free deterministic plans enter this cache. It stores a one-way
    # task digest and never stores raw task text or tenant-specific experience.
    if req.tenant_id is None and not req.capabilities:
        if len(DECISION_CACHE) >= CACHE_MAX_ENTRIES:
            DECISION_CACHE.pop(next(iter(DECISION_CACHE)))
        DECISION_CACHE[cache_key] = decision
    return decision


@app.post("/v1/brain/outcome/evaluate", response_model=OutcomeEvaluationResponse)
def evaluate_goal_outcome(
    req: OutcomeEvaluationRequest,
    authorized: bool = Depends(verify_brain_token),
):
    """Aggregate a trusted verifier's criterion-level evidence without learning or execution."""
    trusted_verifiers = {
        item.strip()
        for item in os.getenv("BRAIN_TRUSTED_VERIFIERS", "").split(",")
        if item.strip()
    }
    verifier_trusted = req.verified_by in trusted_verifiers
    results = {item.criterion_id: item for item in req.results}
    evaluated = [
        EvaluatedCriterion(
            criterion_id=criterion.criterion_id,
            status=results[criterion.criterion_id].status,
            evidence_digests=[item.sha256.lower() for item in results[criterion.criterion_id].evidence],
        )
        for criterion in req.acceptance_criteria
    ]
    evidence_complete = all(
        item.status == "unverified" or bool(item.evidence_digests)
        for item in evaluated
    )
    statuses = [item.status for item in evaluated]
    achieved = any(status in {"satisfied", "partially_satisfied"} for status in statuses)
    if not verifier_trusted or not evidence_complete:
        status: Literal["fulfilled", "partially_fulfilled", "blocked", "unverified"] = "unverified"
    elif all(status == "satisfied" for status in statuses):
        status = "fulfilled"
    elif req.blocker_code and not achieved:
        status = "blocked"
    elif achieved:
        status = "partially_fulfilled"
    elif req.blocker_code:
        status = "blocked"
    else:
        status = "unverified"
    return OutcomeEvaluationResponse(
        decision_id=str(req.decision_id),
        status=status,
        verifier_trusted=verifier_trusted,
        verified_by=req.verified_by,
        blocker_code=req.blocker_code,
        criteria=evaluated,
    )


@app.post("/v1/brain/experience")
def record_problem_solving_experience(
    req: ExperienceRecordRequest,
    authorized: bool = Depends(verify_brain_token),
    writer_authorized: bool = Depends(verify_experience_writer),
):
    """Record an outcome; only allowlisted, evidence-backed results are reusable."""
    if not req.consent_to_learn:
        raise HTTPException(status_code=403, detail="Explicit consent is required to store this experience")
    trusted_verifiers = {
        item.strip()
        for item in os.getenv("BRAIN_TRUSTED_VERIFIERS", "").split(",")
        if item.strip()
    }
    if req.verified and req.verified_by not in trusted_verifiers:
        raise HTTPException(status_code=403, detail="Verifier is not in the trusted verifier allowlist")
    store = get_experience_store()
    if store is None:
        raise HTTPException(status_code=503, detail="Durable Brain experience storage is not configured")
    try:
        return store.record(req.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ExperienceStoreUnavailable as exc:
        logger.error("Tiny Brain experience write failed; outcome was not recorded")
        raise HTTPException(status_code=503, detail="Brain experience storage unavailable") from exc


@app.post("/v1/brain/security/assess", response_model=SecurityAssessmentDecision)
def assess_security_request(
    req: SecurityAssessmentRequest,
    authorized: bool = Depends(verify_brain_token),
):
    """Fail-closed security policy/report router; never starts a scanner or network test.

    বাংলা: শুধু নীতি ও রিপোর্ট মূল্যায়ন; কোনো scanner বা network test dispatch নয়।
    """
    # বাংলা: live endpoint-এ allowlist ইচ্ছাকৃতভাবে খালি — staging owner approval
    # ও আলাদা executor না থাকা পর্যন্ত কোনো host অনুমোদিত নয়।
    return evaluate_security_assessment(
        prompt=req.prompt,
        task_type=req.task_type,
        target_environment=req.target_environment,
        target_host=req.target_host,
        authorization_confirmed=req.authorization_confirmed,
        assessment_status=req.assessment_status,
        confirmed_findings=req.confirmed_findings,
        allowlisted_hosts=(),
    )


def _norm_tokens(text: str) -> set[str]:
    """বাংলা মন্তব্য: token-এর বর্ণমালা-নিরপেক্ষ normalisation — বাংলা লিপি, বাংলিশ
    (রোমানাইজড) ও ইংরেজি তিনটাই first-class। রোমানাইজড বাংলার অস্পষ্ট উচ্চারণ
    ভ্যারিয়েন্ট (aa/a, oo/u, ee/i, sh/s, kh/k ইত্যাদি) ক্যানোনিকাল ফরমে ফোল্ড হয়,
    তাই 'somossha' ও 'সমস্যা'-র মিল আর রেজেক্স-অন্ধত্বে হারায় না।"""
    import unicodedata

    lowered = unicodedata.normalize("NFC", (text or "").lower())
    raw = re.findall(r"[\w\u0980-\u09FF]+", lowered)
    # রোমানাইজড বাংলা উচ্চারণ-ভ্যারিয়েন্ট fold — deterministic, stdlib-only।
    _fold = str.maketrans({
        "a": "a", "à": "a", "á": "a", "â": "a", "ã": "a",
        "e": "e", "é": "e", "è": "e",
        "i": "i", "í": "i", "î": "i",
        "o": "o", "ó": "o", "ô": "o",
        "u": "u", "ú": "u", "û": "u",
        "c": "k", "ç": "s", "x": "ks", "q": "k", "z": "j", "v": "b", "w": "v",
    })
    # দ্বি-অক্ষর সমীকরণ: sh→s, ch→s, th→t, dh→d, kh→k, gh→g, bh→b, ph→f ইত্যাদি।
    folded = []
    for tok in raw:
        t = tok.translate(_fold)
        for big, small in (("sh", "s"), ("ch", "s"), ("th", "t"), ("dh", "d"),
                           ("kh", "k"), ("gh", "g"), ("bh", "b"), ("ph", "f"),
                           ("zh", "j")):
            t = t.replace(big, small)
        folded.append(t)
    return set(folded)


# বাংলা মন্তব্য: stopword — এদের overlap-এ গোনা মানে noise-কে confidence বানানো।
_EVAL_STOPWORDS = frozenset({
    "the", "a", "an", "is", "are", "to", "of", "in", "on", "and", "or", "for",
    "it", "this", "that", "do", "does", "did", "be", "was", "were", "with",
    "o", "e", "na", "ke", "ki", "ar", "she", "ta", "ti", "er",
})


def _heuristic_confidence(req: CognitiveEvalRequest, best_opt: str, best_score: float) -> float:
    """বাংলা মন্তব্য: confidence ফর্মুলার একমাত্র SSOT। overlap 0 হলে 0.5-এর
    নিচে নামানো নিষিদ্ধ — echo-loop (clarify → clarify → clarify) ঠেকাতে।"""
    return min(round(0.5 + (best_score * 0.5), 2), 0.99)


@app.post("/v1/brain/evaluate", response_model=CognitiveEvalResponse)
def evaluate_options(req: CognitiveEvalRequest, authorized: bool = Depends(verify_brain_token)):
    """Fast heuristics-based decision arbitrator without full LLM roundtrip overhead."""
    if not req.options:
        raise HTTPException(status_code=400, detail="Options list cannot be empty")

    # Lightweight heuristics scoring — Bengali/Banglish-robust (root-cause fix for
    # the clarify-echo-loop: romanized input used to score ~0 everywhere).
    prompt_tokens = {t for t in _norm_tokens(req.prompt) if t not in _EVAL_STOPWORDS}
    best_opt = req.options[0]
    best_score = 0.0
    best_matched: set[str] = set()
    for opt in req.options:
        opt_tokens = {t for t in _norm_tokens(opt) if t not in _EVAL_STOPWORDS}
        if not opt_tokens:
            continue
        overlap = prompt_tokens.intersection(opt_tokens)
        score = len(overlap) / max(len(opt_tokens), 1)
        if score > best_score:
            best_score = score
            best_opt = opt
            best_matched = overlap

    confidence = _heuristic_confidence(req, best_opt, best_score)
    # শেখানো নিয়ম (কীভাবে রেসপন্ড দেবে): রিজনিং-এ প্রমাণ দেখাও — কোন টার্ম
    # মিলেছে; কিছুই না মিললে প্রথম অপশনে default বলে স্বীকার করো (সৎ
    # অনিশ্চয়তা — ভুল আত্মবিশ্বাস নয়)।
    if best_score <= 0:
        reasoning = (
            "No lexical overlap with any option — defaulted to the first option. "
            "Treat as uncertain and ask for clarification before acting."
        )
    else:
        matched = ", ".join(sorted(best_matched)[:5])
        reasoning = (
            f"Matched {len(best_matched)} term(s) ({matched}) with the selected "
            f"option; overlap confidence: {confidence}."
        )
    return {
        "selected_option": best_opt,
        "confidence": confidence,
        "reasoning": reasoning,
    }
# --- PR risk evaluation endpoint (AI-Gated Auto-Merge) ---

# শেখানো নিয়ম: এসব সারফেস ছোঁলেই মানুষের চোখ — tiny gatekeeper পরামর্শ দেয়,
# hard guard override করে না।
_SENSITIVE_PATH_MARKERS = (
    ".github/workflows",
    "ops/ops/",
    "core/security",
    "alembic",
    "migrations",
    "secret",
    "credential",
)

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


@app.post("/v1/brain/pr-risk", response_model=PRRiskDecision)
def evaluate_pr_risk(req: PRRiskRequest, authorized: bool = Depends(verify_brain_token)):
    """Lightweight PR risk decision for AI-gated auto-merge (fail-closed friendly).

    শেখানো নিয়ম (কী করতে হবে): tiny gatekeeper শুধু পরামর্শদাতা — hard
    denial override কখনো নয়। যেসব ক্ষেত্রে সন্দেহ আছে, সবসময় HUMAN_REVIEW-ই
    পরামর্শ (fail-closed)।
    """
    if req.ci_test_status != "100%_PASS":
        return {
            "verdict": "HUMAN_REVIEW",
            "risk_level": "HIGH",
            "confidence": 0.5,
            "reasoning": "CI tests are not fully green; escalating to human review.",
        }
    additions = int((req.diff_stats or {}).get("additions", 0) or 0)
    if additions > 500:
        return {
            "verdict": "HUMAN_REVIEW",
            "risk_level": "HIGH",
            "confidence": 0.7,
            "reasoning": "Large diff (>500 added lines); requires human review.",
        }
    if not req.files:
        return {
            "verdict": "HUMAN_REVIEW",
            "risk_level": "HIGH",
            "confidence": 0.6,
            "reasoning": "No changed files reported; escalating for safety.",
        }
    # শেখানো নিয়ম (কীভাবে করতে হবে): সংবেদনশীল সারফেস (workflows/gates,
    # ops, security, auth, migrations, secrets) ছোঁলেও মানুষের চোখ লাগবে।
    sensitive = [
        f for f in req.files
        if any(m in f.lower() for m in _SENSITIVE_PATH_MARKERS)
    ]
    if sensitive:
        return {
            "verdict": "HUMAN_REVIEW",
            "risk_level": "HIGH",
            "confidence": 0.75,
            "reasoning": (
                f"Security/ops-sensitive surface touched ({sensitive[0]}); "
                "deterministic guards stay authoritative — human review advised."
            ),
        }
    # শেখানো নিয়ম: বড় মুছে ফেলা বা টেস্ট-সংকুচন = সন্দেহ (সংবিধানে
    # টেস্ট ম্যানিপুলেশন নিষিদ্ধ) — fail-closed দিকেই যাও।
    deletions = int((req.diff_stats or {}).get("deletions", 0) or 0)
    test_shrink = any(f.startswith("tests/") for f in req.files) and deletions > additions
    if deletions > 300 or test_shrink:
        return {
            "verdict": "HUMAN_REVIEW",
            "risk_level": "HIGH",
            "confidence": 0.7,
            "reasoning": (
                f"Heavy removals ({deletions} deleted"
                + ("; tests shrank" if test_shrink else "")
                + ") — test manipulation is constitutionally prohibited; "
                "human review advised."
            ),
        }
    return {
        "verdict": "AUTO_MERGE",
        "risk_level": "LOW",
        "confidence": 0.98,
        "reasoning": "Routine change with green CI and bounded diff.",
    }
