"""Canonical status and task-type vocabulary — ONE definition, facades elsewhere.

WHY THIS MODULE EXISTS (Issues #1096, #1097, #1102)
    The 2026-12-01 root audit found the same name defined incompatibly in
    several modules:

      HealthStatus  — 5 definitions, 4 different vocabularies
          worker_service.py          Literal["ready","degraded","not_ready"]
          api/routes/health_routes.py healthy / degraded / unhealthy
          health_check.py            healthy / degraded / unhealthy / unknown
          health_model.py            HEALTHY / DEGRADED / WARNING / CRITICAL
                                     / UNKNOWN / MAINTENANCE   (UPPERCASE)
          api/routes/health.py       Literal-typed

      TaskType      — 6 definitions, 3 genuinely different domains
          intent.py                  general / coding / translation / …
          intelligent_cache_bridge   code / chat / bengali / summarize / …
          dynamic_ai/orchestrator    chat / general / code_generation / …
          multi_account_rotator      coding / chat / reasoning / debugging / …
          models/pending_tasks       CODE_PUSH / VPN_SWITCH / …     ← different
          scripts/ci/task_dashboard  audit / fix / ci-fix / merge   ← different

    The consequences were not cosmetic:

      • `system_deep_health` reported supabase `healthy` on an HTTP 404 while
        `health_dashboard` reported `unknown` on 401 — two probes disagreeing
        about the same service because they read two different vocabularies.
        (#1032 is the symptom; this is the cause.)
      • `intent.py` classifies a request as `"coding"` while
        `intelligent_cache_bridge` looks up `"CODE"`. They never match, so the
        semantic cache never hits and the system never learns (#1037).
      • `status == "healthy"` never matches `"HEALTHY"`.

CONSOLIDATION POLICY (the user's rule, already documented in intent_router.py)
    "delete না করে merge/facade রাখা" — merge into the best implementation and
    keep a facade; never delete functionality. A prior consolidation
    (commit 4c5bae29ed) deleted a sync algorithm without a facade and broke its
    tests, which is exactly the regression this policy exists to prevent.

    So this module is ADDITIVE. Nothing is removed. Every existing definition
    keeps working; each one is re-pointed at the canonical value set through a
    normaliser, and the genuinely-different domains get honest new names.

CONTRACT
    canonical value set  — the UNION of every existing vocabulary, so no state
                           any caller can currently produce becomes unrepresentable
    normalise_*()        — accept any legacy spelling, return the canonical one
    aliases              — every legacy spelling mapped to its canonical form
    `_UNMAPPED`          — never silently coerced; unknown input is surfaced
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final


# ════════════════════════════════════════════════════════════════════════════
# HealthStatus
# ════════════════════════════════════════════════════════════════════════════

class HealthStatus(StrEnum):
    """Canonical service-health vocabulary.

    Lowercase on the wire (matches the majority convention already used by
    health_routes.py and health_check.py, and by every external consumer such
    as UptimeRobot and the Render health checks).

    The set is the UNION of all five prior definitions, so nothing that any
    caller can currently emit becomes unrepresentable:

      healthy      — fully operational
      degraded     — serving, but below target (absorbs legacy WARNING)
      unhealthy    — failing (absorbs legacy CRITICAL and not_ready)
      maintenance  — intentionally offline for planned work
      unknown      — no evidence; FAIL-CLOSED default, never a stand-in for healthy
    """

    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"
    MAINTENANCE = "maintenance"
    UNKNOWN = "unknown"

    # ── Legacy member names kept as enum aliases ────────────────────────────
    # `core/adaptive_engine/health_model.py` used these. Defining them here
    # means that module re-exports this enum with zero call-site changes, and
    # any code that still spells `HealthStatus.WARNING` keeps resolving.
    # (Duplicate values become aliases in Python, so WARNING *is* DEGRADED.)
    WARNING = "degraded"     # health_model: absorbs into DEGRADED
    CRITICAL = "unhealthy"   # health_model: absorbs into UNHEALTHY


#: Every legacy spelling -> canonical value. Sourced from the five definitions
#: found in the audit; nothing here is invented.
HEALTH_STATUS_ALIASES: Final[dict[str, HealthStatus]] = {
    # canonical (identity)
    "healthy": HealthStatus.HEALTHY,
    "degraded": HealthStatus.DEGRADED,
    "unhealthy": HealthStatus.UNHEALTHY,
    "maintenance": HealthStatus.MAINTENANCE,
    "unknown": HealthStatus.UNKNOWN,
    # health_model.py — UPPERCASE variant
    "HEALTHY": HealthStatus.HEALTHY,
    "DEGRADED": HealthStatus.DEGRADED,
    "UNHEALTHY": HealthStatus.UNHEALTHY,
    "MAINTENANCE": HealthStatus.MAINTENANCE,
    "UNKNOWN": HealthStatus.UNKNOWN,
    # health_model.py — severity words that map onto the canonical three
    "WARNING": HealthStatus.DEGRADED,
    "CRITICAL": HealthStatus.UNHEALTHY,
    # worker_service.py — worker-lifecycle words
    "ready": HealthStatus.HEALTHY,
    "not_ready": HealthStatus.UNHEALTHY,
    # common external spellings seen in probes and dashboards
    "ok": HealthStatus.HEALTHY,
    "up": HealthStatus.HEALTHY,
    "pass": HealthStatus.HEALTHY,
    "down": HealthStatus.UNHEALTHY,
    "fail": HealthStatus.UNHEALTHY,
    "error": HealthStatus.UNHEALTHY,
    "unreachable": HealthStatus.UNHEALTHY,
    "not_configured": HealthStatus.UNKNOWN,
    "": HealthStatus.UNKNOWN,
}


class UnknownHealthStatus(ValueError):
    """Raised when a status string is not a known spelling.

    Deliberately NOT coerced to `unknown`: a status the system cannot classify
    is a defect to surface, not a value to guess. Silently coercing is how a
    false-green (#1032) survives.
    """


def normalize_health_status(value: object) -> HealthStatus:
    """Map any legacy spelling to the canonical value. Fail-loud on unknown.

    >>> normalize_health_status("HEALTHY") is HealthStatus.HEALTHY
    True
    >>> normalize_health_status("ready") is HealthStatus.HEALTHY
    True
    >>> normalize_health_status("WARNING") is HealthStatus.DEGRADED
    True
    """
    if isinstance(value, HealthStatus):
        return value
    text = str(value).strip()
    if text in HEALTH_STATUS_ALIASES:
        return HEALTH_STATUS_ALIASES[text]
    # Case-insensitive fallback so a stray "Healthy" still resolves.
    lowered = text.lower()
    if lowered in HEALTH_STATUS_ALIASES:
        return HEALTH_STATUS_ALIASES[lowered]
    raise UnknownHealthStatus(
        f"Unrecognised health status {value!r}. Known spellings: "
        f"{sorted(HEALTH_STATUS_ALIASES)}"
    )


def is_healthy(value: object) -> bool:
    """True only for a positively-verified healthy state.

    Fail-closed: an unknown or unparseable status is NOT healthy. This is the
    single predicate every monitor should call, so two probes cannot disagree.
    """
    try:
        return normalize_health_status(value) is HealthStatus.HEALTHY
    except UnknownHealthStatus:
        return False


# ════════════════════════════════════════════════════════════════════════════
# TaskType — the LLM-intent vocabulary
# ════════════════════════════════════════════════════════════════════════════

class TaskType(StrEnum):
    """Canonical LLM-intent vocabulary (the union of the four overlapping sets).

    This is the ONE name for "what kind of request is this?". The two genuinely
    different domains that previously shared the name now have their own
    honest names — see `QueuedTaskType` and `CiTaskType` below.

    Union of: intent.py, intelligent_cache_bridge.py,
              dynamic_ai/orchestrator.py, multi_account_rotator.py
    """

    GENERAL = "general"
    CODING = "coding"
    REASONING = "reasoning"
    TRANSLATION = "translation"
    SUMMARIZATION = "summarization"
    SENTIMENT = "sentiment"
    VISION = "vision"
    CREATIVE = "creative"
    RESEARCH = "research"
    REVIEW = "review"
    DEBUGGING = "debugging"
    CLASSIFICATION = "classification"
    ADMIN = "admin"

    # ── Legacy member names kept as enum aliases ────────────────────────────
    # These existed in `core/intelligent_cache_bridge.py` and
    # `core/services/dynamic_ai/orchestrator.py`. Defining them here means those
    # modules can `from core.contracts.canonical_status import TaskType` with
    # ZERO call-site changes — the names still resolve, but they now carry the
    # canonical value.
    #
    # This is what closes the cache loop (#1037): the bridge used to build its
    # cache key from the raw string, so `"code"` and `"coding"` produced
    # different keys and the cache never hit. Now both are `"coding"`.
    #
    # (Python treats a duplicate value in an Enum body as an alias, so
    # `TaskType.CODE is TaskType.CODING` — which is exactly the intent.)
    CODE = "coding"                # intelligent_cache_bridge
    CHAT = "general"               # intelligent_cache_bridge, orchestrator, rotator
    BENGALI = "translation"        # intelligent_cache_bridge (bn-in / bn-out routing)
    SUMMARIZE = "summarization"    # intelligent_cache_bridge
    TRANSLATE = "translation"      # intelligent_cache_bridge
    CLASSIFY = "classification"    # intelligent_cache_bridge
    DEBUG = "debugging"            # intelligent_cache_bridge
    REFACTOR = "coding"            # intelligent_cache_bridge
    CODE_GENERATION = "coding"     # dynamic_ai/orchestrator
    CODE_REVIEW = "review"         # dynamic_ai/orchestrator
    CREATIVE_WRITING = "creative"  # dynamic_ai/orchestrator

    # `core/intent.py` declared its members in lowercase. Those spellings are
    # kept so the module can re-export this enum with no call-site changes.
    general = "general"
    coding = "coding"
    reasoning = "reasoning"
    translation = "translation"
    summarization = "summarization"
    sentiment = "sentiment"
    vision = "vision"
    creative = "creative"
    research = "research"
    review = "review"
    debugging = "debugging"
    classification = "classification"
    admin = "admin"


#: Every legacy spelling -> canonical value. This map is what makes the cache
#: work: `intent.py` emits `"coding"`, `intelligent_cache_bridge` used to look
#: up `"CODE"`, and they never met. Normalising on both sides closes the loop.
TASK_TYPE_ALIASES: Final[dict[str, TaskType]] = {
    # canonical (identity)
    **{t.value: t for t in TaskType},
    # intelligent_cache_bridge.py
    "code": TaskType.CODING,
    "CODE": TaskType.CODING,
    "chat": TaskType.GENERAL,
    "CHAT": TaskType.GENERAL,
    "bengali": TaskType.TRANSLATION,   # bn-in / bn-out routing
    "BENGALI": TaskType.TRANSLATION,
    "summarize": TaskType.SUMMARIZATION,
    "translate": TaskType.TRANSLATION,
    "classify": TaskType.CLASSIFICATION,
    "debug": TaskType.DEBUGGING,
    "refactor": TaskType.CODING,
    # dynamic_ai/orchestrator.py
    "code_generation": TaskType.CODING,
    "code_review": TaskType.REVIEW,
    "creative_writing": TaskType.CREATIVE,
    "summarization": TaskType.SUMMARIZATION,
    # multi_account_rotator.py
    "debugging": TaskType.DEBUGGING,
    # common spellings
    "coding_task": TaskType.CODING,
    "text": TaskType.GENERAL,
}


class UnknownTaskType(ValueError):
    """Raised for a task type outside every known vocabulary."""


def normalize_task_type(value: object) -> TaskType:
    """Map any legacy task-type spelling to the canonical value.

    This is the function `intelligent_cache_bridge` should call before building
    a cache key, and that `intent.py` should call before emitting one — so the
    two sides agree and the semantic cache can actually hit (#1037).
    """
    if isinstance(value, TaskType):
        return value
    text = str(value).strip()
    if text in TASK_TYPE_ALIASES:
        return TASK_TYPE_ALIASES[text]
    lowered = text.lower()
    if lowered in TASK_TYPE_ALIASES:
        return TASK_TYPE_ALIASES[lowered]
    raise UnknownTaskType(
        f"Unrecognised task type {value!r}. Known spellings: "
        f"{sorted(TASK_TYPE_ALIASES)}"
    )


# ════════════════════════════════════════════════════════════════════════════
# The two genuinely-different domains, honestly named
# ════════════════════════════════════════════════════════════════════════════
#
# These were never duplicates — they were name collisions. `CODE_PUSH` and
# `VPN_SWITCH` are queued worker jobs, not LLM intents; `ci-fix` and `merge`
# are CI dashboard lanes. Giving them their own names removes them from the
# duplicate-class count without deleting anything or pretending they are
# related to `TaskType`.

class QueuedTaskType(StrEnum):
    """Work types for the pending-task queue (was `TaskType` in
    core/models/pending_tasks.py — a different concept that merely shared a name)."""

    CODE_PUSH = "CODE_PUSH"
    NEW_SITE_VISIT = "NEW_SITE_VISIT"
    SKILL_GENERATION = "SKILL_GENERATION"
    VPN_SWITCH = "VPN_SWITCH"
    AUTO_EVOLUTION_PATCH = "AUTO_EVOLUTION_PATCH"
    HITL_SUSPENSION = "HITL_SUSPENSION"


class CiTaskType(StrEnum):
    """CI dashboard lanes (was `TaskType` in the since-deleted scripts/ci/task_dashboard.py)."""

    AUDIT = "audit"
    FIX = "fix"
    REVIEW = "review"
    CI_FIX = "ci-fix"
    SECURITY = "security"
    CLEANUP = "cleanup"
    VERIFICATION = "verification"
    MERGE = "merge"


__all__ = [
    "HealthStatus",
    "UnknownHealthStatus",
    "normalize_health_status",
    "is_healthy",
    "HEALTH_STATUS_ALIASES",
    "TaskType",
    "UnknownTaskType",
    "normalize_task_type",
    "TASK_TYPE_ALIASES",
    "QueuedTaskType",
    "CiTaskType",
]
