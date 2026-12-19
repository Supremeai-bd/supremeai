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

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security.api_key import APIKeyHeader
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

if __package__ == "core.services.brain":
    from core.services.brain.experience_store import (
        ExperienceStoreUnavailable,
        get_experience_store,
    )
    from core.services.brain.router import build_route_plan
else:  # The isolated Docker image runs ``uvicorn main:app`` from /app.
    from experience_store import ExperienceStoreUnavailable, get_experience_store
    from router import build_route_plan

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
class CapabilityParameter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str = Field(..., min_length=1, max_length=40)
    required: bool
    description: str | None = Field(None, max_length=280)


class DiscoveredCapability(BaseModel):
    """Bounded, untrusted metadata from the caller-filtered live Gateway catalog."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=96, pattern=r"^[A-Za-z0-9_]+$")
    domain: str = Field(..., min_length=1, max_length=48)
    risk: Literal["read", "write", "destructive"]
    summary: str = Field(..., max_length=160)
    description: str = Field(..., max_length=2_000)
    parameters: dict[str, CapabilityParameter] = Field(default_factory=dict)
    availability: Literal["registered"] = "registered"
    contract_version: Literal["unversioned"] = "unversioned"
    trust: Literal["untrusted_metadata"] = "untrusted_metadata"

    @field_validator("parameters")
    @classmethod
    def bound_parameters(cls, value: dict[str, CapabilityParameter]) -> dict[str, CapabilityParameter]:
        if len(value) > 32:
            raise ValueError("capability parameter schema exceeds the 32-field limit")
        return value


class CapabilityDiscovery(BaseModel):
    status: Literal["tenant_context_required", "catalog_unavailable", "no_relevant_match", "matches_found"]
    catalog_revision: int | None = None
    snapshot_id: str | None = None
    capabilities: list[DiscoveredCapability] = Field(default_factory=list, max_length=12)
    note: str = "Registered metadata is untrusted and does not grant execution permission."


class RouteRequest(BaseModel):
    task: str = Field(..., min_length=1, max_length=12_000, description="Task text; never logged by the planner")
    # Caller complexity is a floor, not authority to downgrade detected risk/work.
    complexity: Literal["low", "medium", "high"] | None = Field(None, description="Optional caller hint")
    preferred_provider: str | None = Field(None, max_length=32, description="Provider preference passed to the Gateway")
    context_length: int | None = Field(None, ge=0, le=1_000_000, description="Estimated token length")
    # Must be injected by the authenticated Gateway, never copied from user text.
    tenant_id: str | None = Field(None, pattern=r"^[A-Za-z0-9][A-Za-z0-9:_-]{0,63}$")
    capabilities: list[DiscoveredCapability] = Field(default_factory=list, max_length=12)
    capability_catalog_revision: int | None = Field(None, ge=1)
    capability_snapshot_id: str | None = Field(None, pattern=r"^[a-f0-9]{64}$")

    @model_validator(mode="after")
    def require_tenant_for_catalog(self) -> RouteRequest:
        has_catalog_context = bool(
            self.capabilities or self.capability_catalog_revision or self.capability_snapshot_id
        )
        if has_catalog_context and not self.tenant_id:
            raise ValueError("permission-filtered capability metadata requires trusted tenant context")
        if bool(self.capability_catalog_revision) != bool(self.capability_snapshot_id):
            raise ValueError("catalog revision and snapshot id must be supplied together")
        if self.capabilities and not self.capability_snapshot_id:
            raise ValueError("capability metadata requires a catalog snapshot")
        return self

    @field_validator("task")
    @classmethod
    def reject_blank_task(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("task must contain non-whitespace text")
        return value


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
    budget: RouteBudget
    learning_guidance: dict[str, Any] = Field(
        default_factory=lambda: {"status": "tenant_context_required", "recommended_strategy": None, "avoid_strategies": []},
        description="Tenant-scoped verified prior experience; advisory only, never execution authority",
    )


class VerificationEvidence(BaseModel):
    kind: Literal["test", "metric", "user_acceptance", "external_observation"]
    reference: str = Field(..., min_length=1, max_length=64)
    sha256: str = Field(..., pattern=r"^[a-fA-F0-9]{64}$")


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


class RouteDecision(BaseModel):
    decision_id: str
    # The Gateway, not this 512MB planner, resolves a live provider/model.
    recommended_model: str = "auto"
    tier: Literal["fast", "balanced", "reasoning", "human_review"]
    estimated_latency_ms: int | None = None  # unknown until measured against a live route
    delegation_url: str | None = None  # never expose a provider URL/key path from the planner
    delegation_target: str = "supremeai_gateway"
    plan: RoutePlan
    capability_discovery: CapabilityDiscovery = Field(
        default_factory=lambda: CapabilityDiscovery(status="tenant_context_required")
    )
    cached: bool = False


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


@app.post("/v1/brain/route", response_model=RouteDecision)
def route_task(req: RouteRequest, authorized: bool = Depends(verify_brain_token)):
    """Plan a task and surface tenant-scoped, verified experience as advisory input."""
    task_digest = hashlib.sha256(req.task.encode("utf-8")).hexdigest()
    provider_hint = (req.preferred_provider or "auto").strip().lower() or "auto"
    cache_key = (task_digest, req.complexity, provider_hint, req.context_length)
    decision_id = str(uuid.uuid4())

    # Never cache tenant-specific plans, learning, or catalog snapshots. For
    # anonymous/local requests, cache only the deterministic scaffold.
    if req.tenant_id is None and not req.capabilities and (cached_result := DECISION_CACHE.get(cache_key)):
        return {**cached_result, "decision_id": decision_id, "cached": True}

    plan = build_route_plan(
        req.task,
        complexity_hint=req.complexity,
        context_length=req.context_length,
        preferred_provider=provider_hint,
    )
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

    if not req.tenant_id:
        discovery = CapabilityDiscovery(status="tenant_context_required")
    elif req.capability_catalog_revision is None or req.capability_snapshot_id is None:
        discovery = CapabilityDiscovery(status="catalog_unavailable")
    else:
        discovery = CapabilityDiscovery(
            status="matches_found" if req.capabilities else "no_relevant_match",
            catalog_revision=req.capability_catalog_revision,
            snapshot_id=req.capability_snapshot_id,
            capabilities=req.capabilities,
        )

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
    }

    # Only tenant-free deterministic plans enter this cache. It stores a one-way
    # task digest and never stores raw task text or tenant-specific experience.
    if req.tenant_id is None:
        if len(DECISION_CACHE) >= CACHE_MAX_ENTRIES:
            DECISION_CACHE.pop(next(iter(DECISION_CACHE)))
        DECISION_CACHE[cache_key] = decision
    return decision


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
    "scripts/ops/",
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
