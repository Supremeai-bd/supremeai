"""SupremeAI Tiny AI Brain Backend — 512MB Micro-Service.

বাংলা: আল্ট্রা-লাইটওয়েট মাইক্রো-এআই ব্রেন সার্ভিস। 
512MB RAM সিলিংয়ে চলার উপযোগী অপ্টিমাইজড FastAPI মাইক্রোসার্ভিস।
- মেমোরি কনজিউম কম (100MB এর কম)
- দ্রুত মেগাস্ট্রিম বা ইনফারেন্স ক্যাশ রাউটিং
- মডেল ইনফারেন্স ডেলিগেশন ও হেলথ মেট্রিক্স
"""

from __future__ import annotations

import hmac
import logging
import os
import re
import time
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security.api_key import APIKeyHeader
from pydantic import BaseModel, Field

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

BRAIN_AUTH_TOKEN = os.getenv("BRAIN_AUTH_TOKEN", "")

# Bounded worker-local cache for deterministic route decisions.
DECISION_CACHE: dict[tuple[str, str | None, str | None, bool], dict[str, Any]] = {}
CACHE_MAX_ENTRIES = 500


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info(">>> Booting SupremeAI 512MB Micro-AI Brain Backend...")
    yield
    logger.info(">>> Shutting down SupremeAI Tiny AI Brain Backend...")


app = FastAPI(
    title="SupremeAI Tiny Brain Service",
    description="Ultra-lightweight 512MB Micro-AI Decision Engine and Router",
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


# Schemas
class RouteRequest(BaseModel):
    task: str = Field(..., description="Task description or prompt")
    complexity: str | None = Field("low", description="low | medium | high")
    preferred_provider: str | None = Field("auto", description="auto | openrouter | gemini | local")
    context_length: int | None = Field(0, description="Estimated token length")


class RouteDecision(BaseModel):
    recommended_model: str
    tier: str
    estimated_latency_ms: int
    delegation_url: str | None = None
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
    return {
        "status": "healthy",
        "cache_size": len(DECISION_CACHE),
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
    """Ultra-fast deterministic model routing based on memory footprint and complexity."""
    # Cache the context bucket used by the rule, not an unrelated prior decision.
    prefer_local = (req.preferred_provider or "auto").lower() == "local"
    use_flagship = req.complexity == "high" or (req.context_length or 0) > 8000
    # শেখানো নিয়ম (কীভাবে করতে হবে): স্পষ্ট "local" পছন্দ = খরচ-সীমা —
    # মাঝারি কাজে tier বাড়ানো হয় না; কিন্তু জটিলতা high হলে capability-ই
    # আগে (flagship-এই থাকে)।
    use_standard = req.complexity == "medium" and not prefer_local
    cache_key = (req.task[:100], req.complexity, req.preferred_provider, use_flagship)
    if cached_result := DECISION_CACHE.get(cache_key):
        return {**cached_result, "cached": True}

    # Minimal deterministic routing logic
    if use_flagship:
        decision = {
            "recommended_model": "google/gemini-2.5-pro",
            "tier": "flagship",
            "estimated_latency_ms": 950,
            "delegation_url": "https://openrouter.ai/api/v1",
            "cached": False,
        }
    elif use_standard:
        decision = {
            "recommended_model": "google/gemini-2.5-flash",
            "tier": "standard",
            "estimated_latency_ms": 350,
            "delegation_url": "https://openrouter.ai/api/v1",
            "cached": False,
        }
    else:
        # Low complexity / Micro-AI
        decision = {
            "recommended_model": "google/gemma-2-9b-it:free",
            "tier": "zero-cost-micro",
            "estimated_latency_ms": 120,
            "delegation_url": "https://openrouter.ai/api/v1",
            "cached": False,
        }

    # Evict if cache exceeds threshold
    if len(DECISION_CACHE) >= CACHE_MAX_ENTRIES:
        DECISION_CACHE.pop(next(iter(DECISION_CACHE)))
    DECISION_CACHE[cache_key] = decision

    return decision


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
