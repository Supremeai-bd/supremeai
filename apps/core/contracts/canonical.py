"""Canonical, provider-neutral control-plane contracts.

These contracts are intentionally serializable and contain no persistence or provider code.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any


class ExecutionStatus(StrEnum):
    ACCEPTED = "accepted"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    # বাংলা মন্তব্য: circles-এর fail-closed ও approval ফলাফলও একই union-এ থাকে।
    APPROVAL_REQUIRED = "approval_required"
    REJECTED = "rejected"
    UNAVAILABLE = "unavailable"


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    CONSUMED = "consumed"


class PolicyDecision(StrEnum):
    """Canonical policy verdict (Issue #1102 divergent-enum sweep).

    `core/external_agents/control/policy_engine.py` declared the same concept
    with different names and different case (ALLOWED / POLICY_BLOCKED /
    HITL_REQUIRED). Those spellings are kept as enum aliases so that module can
    re-export this enum with no call-site change, while the canonical values
    stay lowercase for the wire.
    """

    ALLOW = "allow"
    DENY = "deny"
    REQUIRE_APPROVAL = "require_approval"

    # ── legacy member names, kept as aliases ───────────────────────────────
    ALLOWED = "allow"              # policy_engine
    POLICY_BLOCKED = "deny"        # policy_engine
    HITL_REQUIRED = "require_approval"  # policy_engine


class Severity(StrEnum):
    """Canonical severity vocabulary (Issue #1102 divergent-enum sweep).

    NINE modules declared this name with SEVEN different value sets, spanning
    two genuinely different scales plus a presentation variant:

      log-style    info / warning / error / critical        (config_validator,
                                                             pyerrorfix, devops)
      risk-style   critical / high / medium / low / info    (auto_healer,
                                                             security_auditor)
      no-issue     safe / good                              (free-tier monitor,
                                                             error checker)
      glyphs       🔴 / 🟡 / 🟢                             (pydantic checker)

    The values below are the UNION, so no module's vocabulary becomes
    unrepresentable. `order()` gives a single ranking across both scales —
    without it, "is ERROR worse than HIGH?" had no answer and every caller
    open-coded its own comparison.

    The glyph enum is NOT folded in: it is a display vocabulary, not a
    severity scale, and `f"{member}"` renders its value. It is renamed to
    `FindingSeverity` in place so the rendering is unchanged.
    """

    # log-style (the most widely used)
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"
    # no-issue family
    SAFE = "safe"
    GOOD = "good"
    # risk-style
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"

    @classmethod
    def order(cls, value: str | Severity) -> int:
        """Rank a severity, most severe highest. Unknown -> -1 (fail-closed low).

        The two source scales are interleaved by what each level MEANT at its
        call sites: `high` sat where `error` sits, `medium` where `warning`
        sits, `low` where `info` sits. `critical` is the top of both.
        """
        ranking = {
            cls.CRITICAL: 6,
            cls.ERROR: 5, cls.HIGH: 5,
            cls.WARNING: 4, cls.MEDIUM: 4,
            cls.INFO: 3, cls.LOW: 3,
            cls.SAFE: 1, cls.GOOD: 1,
        }
        try:
            return ranking[cls(value)]
        except (ValueError, KeyError):
            return -1

    @classmethod
    def at_least(cls, value: str | Severity, floor: str | Severity) -> bool:
        """True when `value` is at least as severe as `floor`. Fail-closed:
        an unrecognised value never clears the floor."""
        v, f = cls.order(value), cls.order(floor)
        return v >= 0 and f >= 0 and v >= f


class AlertSeverity(StrEnum):
    """Canonical ALERT severity vocabulary (Issue #1102 divergent-enum sweep).

    Five modules declared this name with five different member sets — all on
    the same scale, all lowercase, but no two agreed on which levels exist:

      _monitoring_legacy   info / warning / critical / emergency
      performance_monitor  info / warning / critical
      sentinel_agent       critical / high / medium / low
      alert_manager        critical / warning / info / debug
      audit_log_analyzer   critical / high / medium / low / info

    An alert raised as HIGH in one module had no representation in another, and
    `alert_manager` carried a hand-written `severity_order` list because the
    enum gave it no ranking. The union below covers every level any module can
    emit; `order()` replaces the hand-written list.

    Kept separate from `Severity`: an ALERT is a notification with its own
    extremes (DEBUG below, EMERGENCY above) and its own delivery policy. The
    overlap is real but the domains are not the same one.
    """

    DEBUG = "debug"
    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    WARNING = "warning"
    HIGH = "high"
    CRITICAL = "critical"
    EMERGENCY = "emergency"

    @classmethod
    def order(cls, value: str | AlertSeverity) -> int:
        """Rank an alert severity, most severe highest. Unknown -> -1.

        The two sub-scales are interleaved by meaning, exactly as in
        `Severity`: `high` where `warning` would sit on the log scale, `medium`
        where `info` would. `debug` is below everything; `emergency` above all.
        """
        ranking = {
            cls.EMERGENCY: 7,
            cls.CRITICAL: 6,
            cls.HIGH: 5,
            cls.WARNING: 4, cls.MEDIUM: 4,
            cls.INFO: 3, cls.LOW: 3,
            cls.DEBUG: 0,
        }
        try:
            return ranking[cls(value)]
        except (ValueError, KeyError):
            return -1

    @classmethod
    def at_least(cls, value: str | AlertSeverity, floor: str | AlertSeverity) -> bool:
        """True when `value` is at least as severe as `floor`. Fail-closed."""
        v, f = cls.order(value), cls.order(floor)
        return v >= 0 and f >= 0 and v >= f


class TaskStatus(StrEnum):
    """Canonical task-status vocabulary (Issue #1102 divergent-enum sweep).

    Four modules declared this name. Two agreed on a lowercase lifecycle
    (task_contract, zero_cost_patch); two did not, and they were not the same
    concept anyway:

      core/models/pending_tasks   PENDING/APPROVED/REJECTED/EXECUTED/CANCELLED
                                  -> an APPROVAL workflow, renamed ApprovalTaskStatus
      core/tier8/swarm            auto()-valued integers
                                  -> a swarm state machine, renamed SwarmTaskStatus

    The union below is the two that really are task execution status.
    """

    PENDING = "pending"
    QUEUED = "queued"
    PLANNING = "planning"
    RUNNING = "running"
    EXECUTING = "executing"
    VERIFYING = "verifying"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMEOUT = "timeout"
    ROLLED_BACK = "rolled_back"

    @classmethod
    def is_terminal(cls, value: str | TaskStatus) -> bool:
        """True for a state the task will not leave on its own.

        Fail-closed in the useful direction: an unrecognised status is NOT
        terminal, so a poller keeps waiting instead of declaring a task done.
        """
        try:
            return cls(value) in (cls.COMPLETED, cls.FAILED, cls.CANCELLED,
                                  cls.TIMEOUT, cls.ROLLED_BACK)
        except ValueError:
            return False


class TaskState(StrEnum):
    """Canonical task-state vocabulary (Issue #1102).

    Four modules declared this name across two cases AND two levels of detail.
    The two UPPERCASE ones are richer, task-engine-specific machines and are
    renamed rather than flattened:

      core/adaptive_engine/task_engine     14 states -> TaskEngineState
      core/external_agents/contracts       9 states  -> AgentTaskState

    The union below is the two lowercase ones (task_contract, task_dashboard).
    """

    QUEUED = "queued"
    READY = "ready"
    WAITING = "waiting"
    WAITING_FOR_AGENT = "waiting"  # বাংলা মন্তব্য: dashboard-এর আগের spelling।
    ASSIGNED = "assigned"
    RUNNING = "running"
    EXECUTING = "executing"
    VERIFYING = "verifying"
    SUCCEEDED = "succeeded"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"
    BLOCKED = "blocked"


class DeploymentStatus(StrEnum):
    """Canonical deployment-status vocabulary (Issue #1102).

    Three modules, two cases. Two already used lowercase and agree on the
    lifecycle; `deployment_tracker` used uppercase with no `.value` reads at
    all, so it migrates onto this union without a behaviour change.
    """

    PENDING = "pending"
    BUILDING = "building"
    IN_PROGRESS = "in_progress"
    DEPLOYING = "deploying"
    HEALTH_CHECKING = "health_checking"
    TESTING = "testing"
    SWITCHING = "switching"
    ACTIVE = "active"
    SUCCEEDED = "succeeded"
    SUCCESS = "success"
    FAILED = "failed"
    ROLLING_BACK = "rolling_back"
    ROLLED_BACK = "rolled_back"
    SUPERSEDED = "superseded"

    @classmethod
    def is_settled(cls, value: str | DeploymentStatus) -> bool:
        """True once the deployment has stopped moving. Fail-closed: unknown
        is not settled, so a watcher keeps waiting rather than assuming done."""
        try:
            return cls(value) in (cls.ACTIVE, cls.SUCCEEDED, cls.SUCCESS,
                                  cls.FAILED, cls.ROLLED_BACK, cls.SUPERSEDED)
        except ValueError:
            return False


class AttackType(StrEnum):
    """Canonical adversarial-attack vocabulary (Issue #1102).

    Two modules declared this with different member sets that overlap on only
    one value (prompt_injection). A defence that handled `fgsm` had no name for
    `jailbreak`, so coverage could not be compared. Union of both.
    """

    # gradient / optimisation attacks
    FGSM = "fgsm"
    PGD = "pgd"
    CARLINI_WAGNER = "carlini_wagner"
    CW = "carlini_wagner"  # বাংলা মন্তব্য: আগের defense API-এর একই member।
    JSMA = "jsma"
    BIM = "bim"
    MIM = "mim"
    # input / behaviour attacks
    PROMPT_INJECTION = "prompt_injection"
    JAILBREAK = "jailbreak"
    DATA_POISONING = "data_poisoning"
    ADVERSARIAL_EXAMPLE = "adversarial_example"
    MODEL_EXTRACTION = "model_extraction"
    EVASION = "evasion"
    TEXT_POISONING = "text_poisoning"


class MetricType(StrEnum):
    """Canonical metric KIND vocabulary (Issue #1102).

    `metrics_collector` and `performance_monitor` disagreed on one member —
    summary vs timer — for the same slot in the same four-kind list.
    `core/models/meta_ai.py` used this name for metric NAMES (response_time_ms,
    accuracy_score, …), which is a different concept and is renamed.
    """

    COUNTER = "counter"
    GAUGE = "gauge"
    HISTOGRAM = "histogram"
    SUMMARY = "summary"
    TIMER = "timer"


class ProviderStatus(StrEnum):
    """Canonical provider-health vocabulary (Issue #1102).

    Three modules, three overlapping sets — a provider marked `rate_limited` by
    the limiter was invisible to the registry, which called it `degraded`.
    Union of all three.
    """

    ACTIVE = "active"
    AVAILABLE = "available"
    INACTIVE = "inactive"
    DEGRADED = "degraded"
    RATE_LIMITED = "rate_limited"
    MAINTENANCE = "maintenance"
    DISABLED_TEMPORARY = "disabled_temporary"
    DISABLED_PERMANENT = "disabled_permanent"
    NOT_CONFIGURED = "not_configured"
    FAILED = "failed"
    DOWN = "down"
    UNKNOWN = "unknown"
    PENDING_KEY_EXTRACTION = "pending_key_extraction"

    @classmethod
    def is_usable(cls, value: str | ProviderStatus) -> bool:
        """True when the provider can serve right now. Fail-closed: an unknown
        status is NOT usable, so a router does not send traffic to it."""
        try:
            return cls(value) in (cls.ACTIVE, cls.AVAILABLE)
        except ValueError:
            return False


class VulnerabilityType(StrEnum):
    """Canonical vulnerability vocabulary (Issue #1102).

    The scanner classified by ATTACK TECHNIQUE (sql_injection, xss, …) and the
    auditor by FINDING SOURCE (dependency, configuration, …). Both are real and
    they meet on the same report, so one union covers both axes.
    """

    SQL_INJECTION = "sql_injection"
    XSS = "xss"
    CSRF = "csrf"
    PATH_TRAVERSAL = "path_traversal"
    COMMAND_INJECTION = "command_injection"
    INSECURE_DESERIALIZATION = "insecure_deserialization"
    HARDCODED_SECRET = "hardcoded_secret"
    WEAK_CRYPTO = "weak_crypto"
    INSECURE_DEPENDENCY = "insecure_dependency"
    RACE_CONDITION = "race_condition"
    # বাংলা মন্তব্য: scanner-এর নতুন নিরাপত্তা pattern-গুলোর wire value অক্ষত।
    SSRF = "ssrf"
    OPEN_REDIRECT = "open_redirect"
    # finding-source axis
    DEPENDENCY = "dependency"
    CONFIGURATION = "configuration"
    CODE_PATTERN = "code_pattern"
    SECRET_LEAK = "secret_leak"
    PERMISSION = "permission"


class PolicyScope(StrEnum):
    """Canonical policy-scope vocabulary (Issue #1102).

    `governance/policy_types` scoped a policy by WHAT it governs
    (agent / task_type / provider / tenant / global); `models/execution_policy`
    scoped it by WHEN it applies (global / per_platform / per_action). Different
    axes, one name — the second is renamed PolicyApplicability.
    """

    GLOBAL = "global"
    AGENT = "agent"
    TASK_TYPE = "task_type"
    PROVIDER = "provider"
    TENANT = "tenant"


class RiskLevel(StrEnum):
    """Canonical risk vocabulary (Issue #1102 divergent-enum sweep).

    `core/task_contract.py` and `core/circles/contracts.py` both declared this
    with byte-identical values, so this is a straight duplicate rather than a
    divergence. Both now re-export this one.
    """

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"

    # ── legacy member names, kept as aliases ───────────────────────────────
    # The (since deleted) `scripts/advanced_analysis/migration_safety_diff.py`
    # used UPPERCASE and spelled the lowest level SAFE rather than LOW — same
    # meaning (no data loss), different word. The aliases stay for callers
    # that still use the legacy member names.
    SAFE = "low"
    low = "low"
    medium = "medium"
    high = "high"
    critical = "critical"

    @classmethod
    def is_high_or_above(cls, value: str) -> bool:
        """True for HIGH and CRITICAL — the fail-closed threshold helper the
        callers were each open-coding."""
        try:
            return cls(value) in (cls.HIGH, cls.CRITICAL)
        except ValueError:
            return False


def utc_now() -> datetime:
    return datetime.now(UTC)


def _required(value: str, name: str) -> str:
    if not value or len(value) > 256:
        raise ValueError(f"invalid {name}")
    return value


@dataclass(frozen=True)
class ExecutionContext:
    execution_id: str = field(default_factory=lambda: f"exec_{uuid.uuid4().hex}")
    tenant_id: str = ""
    actor_id: str = ""
    workspace_id: str = ""
    correlation_id: str = ""
    idempotency_key: str = ""
    capability: str = ""
    risk_level: str = "medium"
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name in (
            "execution_id",
            "tenant_id",
            "actor_id",
            "workspace_id",
            "correlation_id",
            "idempotency_key",
            "capability",
        ):
            _required(getattr(self, name), name)

    def to_dict(self) -> dict[str, Any]:
        return {
            "execution_id": self.execution_id,
            "tenant_id": self.tenant_id,
            "actor_id": self.actor_id,
            "workspace_id": self.workspace_id,
            "correlation_id": self.correlation_id,
            "idempotency_key": self.idempotency_key,
            "capability": self.capability,
            "risk_level": self.risk_level,
            "metadata": self.metadata,
        }


@dataclass(frozen=True)
class ExecutionResult:
    status: ExecutionStatus
    output: Any = None
    error_code: str | None = None
    error_message: str | None = None
    evidence: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "output": self.output,
            "error_code": self.error_code,
            "error_message": self.error_message,
            "evidence": list(self.evidence),
        }


@dataclass(frozen=True)
class CapabilityContract:
    """Provider-neutral description of an executable capability."""

    capability_id: str
    version: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    permissions: tuple[str, ...] = ()
    resource_requirements: dict[str, Any] = field(default_factory=dict)
    tenant_id: str | None = None

    def __post_init__(self) -> None:
        _required(self.capability_id, "capability_id")
        _required(self.version, "version")


@dataclass(frozen=True)
class ResourceContract:
    """A selectable execution resource without provider-specific behavior."""

    resource_id: str
    provider: str
    kind: str
    state: str = "available"
    capabilities: tuple[str, ...] = ()
    tenant_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _required(self.resource_id, "resource_id")
        _required(self.provider, "provider")
        _required(self.kind, "kind")


@dataclass(frozen=True)
class ArtifactReference:
    """Small control-plane pointer to a potentially large immutable artifact."""

    artifact_id: str
    uri: str
    media_type: str
    sha256: str
    size_bytes: int
    tenant_id: str
    run_id: str
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name in ("artifact_id", "uri", "media_type", "sha256", "tenant_id", "run_id"):
            _required(getattr(self, name), name)
        if self.size_bytes < 0:
            raise ValueError("size_bytes must be non-negative")


@dataclass(frozen=True)
class PolicyEvaluation:
    decision: PolicyDecision
    capability_id: str
    actor_id: str
    tenant_id: str
    reason: str = ""
    approval_id: str | None = None


@dataclass(frozen=True)
class EventEnvelope:
    event_type: str
    context: ExecutionContext
    payload: dict[str, Any]
    event_id: str = field(default_factory=lambda: f"evt_{uuid.uuid4().hex}")
    occurred_at: datetime = field(default_factory=utc_now)
    sequence: int | None = None

    @property
    def fingerprint(self) -> str:
        raw = json.dumps(
            {
                "event_type": self.event_type,
                "execution_id": self.context.execution_id,
                "payload": self.payload,
            },
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        return hashlib.sha256(raw.encode()).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "event_type": self.event_type,
            "context": self.context.to_dict(),
            "payload": self.payload,
            "occurred_at": self.occurred_at.isoformat(),
            "sequence": self.sequence,
            "fingerprint": self.fingerprint,
        }


@dataclass(frozen=True)
class ApprovalRequest:
    approval_id: str
    context: ExecutionContext
    action: str
    status: ApprovalStatus = ApprovalStatus.PENDING
    reason: str = ""
    expires_at: datetime | None = None

    def consume(self) -> ApprovalRequest:
        if self.status is not ApprovalStatus.APPROVED:
            raise ValueError("approval must be approved before consumption")
        if self.expires_at and self.expires_at <= utc_now():
            raise ValueError("approval expired")
        return ApprovalRequest(
            self.approval_id,
            self.context,
            self.action,
            ApprovalStatus.CONSUMED,
            self.reason,
            self.expires_at,
        )


__all__ = [
    "AlertSeverity",
    "AttackType",
    "MetricType",
    "ProviderStatus",
    "VulnerabilityType",
    "PolicyScope",
    "TaskStatus",
    "TaskState",
    "DeploymentStatus",
    "RiskLevel",
    "Severity",
    "ApprovalRequest",
    "ApprovalStatus",
    "ArtifactReference",
    "CapabilityContract",
    "EventEnvelope",
    "ExecutionContext",
    "ExecutionResult",
    "ExecutionStatus",
    "PolicyDecision",
    "PolicyEvaluation",
    "ResourceContract",
]
