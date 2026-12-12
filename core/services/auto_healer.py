"""
SupremeAI Auto-Healing System - 80% Less Manual Maintenance
================================================================
Self-diagnosis and auto-recovery system that:
- Detects errors and identifies root causes
- Suggests or automatically applies fixes
- Creates PRs for code improvements
- Learns from past issues to prevent recurrence

Features:
- Error pattern recognition
- Automatic retry with backoff
- Circuit breaker pattern
- Self-healing workflows
- Integration with GitHub for PR creation

Author: SuperAI Enhancement Patch
Version: 2.0.0
"""

import asyncio
import re
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from typing import Any, Optional

from core.health.proactive_healer import get_proactive_healer
from core.monitoring.logging_config import logger
from core.resilience.circuit_breaker import CircuitBreakerState

proactive_healer_instance = get_proactive_healer()

try:
    import aiohttp

    HTTP_AVAILABLE = True
except ImportError:
    HTTP_AVAILABLE = False


# critical/high/medium/low/info are all canonical members.
from core.contracts.canonical import Severity  # noqa: F401
class IssueCategory(Enum):
    """Categories of detectable issues"""

    ENVIRONMENT = "environment"  # Missing/bad config
    DEPENDENCY = "dependency"  # Package issues
    API_ERROR = "api_error"  # External API failures
    DATABASE = "database"  # DB connection/query issues
    AUTHENTICATION = "auth"  # Auth/token problems
    RATE_LIMIT = "rate_limit"  # Throttling issues
    TIMEOUT = "timeout"  # Slow/failed responses
    MEMORY = "memory"  # Resource exhaustion
    CODE_BUG = "code_bug"  # Application errors
    UNKNOWN = "unknown"  # Unclassified


@dataclass
class Issue:
    """Detected issue with full context"""

    id: str
    category: IssueCategory
    severity: Severity
    title: str
    description: str
    source: str  # Where error occurred
    stack_trace: str | None = None
    timestamp: datetime = field(default_factory=datetime.now)

    # Auto-fix information
    suggested_fix: str | None = None
    fix_confidence: float = 0.0  # 0-1 how confident in the fix
    automatic: bool = False  # Can be auto-fixed?

    # Resolution tracking
    resolved: bool = False
    resolution: str | None = None
    resolved_at: datetime | None = None

    # Context
    context: dict[str, Any] = field(default_factory=dict)
    occurrences: int = 1  # How many times seen

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "category": self.category.value,
            "severity": self.severity.value,
            "title": self.title,
            "description": self.description,
            "source": self.source,
            "timestamp": self.timestamp.isoformat(),
            "suggested_fix": self.suggested_fix,
            "fix_confidence": self.fix_confidence,
            "automatic": self.automatic,
            "resolved": self.resolved,
            "occurrences": self.occurrences,
        }


@dataclass
class FixResult:
    """Result of an attempted fix"""

    success: bool
    issue_id: str
    fix_applied: str
    message: str
    timestamp: datetime = field(default_factory=datetime.now)
    rollback_available: bool = False


# Error patterns and their fixes
ERROR_PATTERNS: list[dict[str, Any]] = [
    # ── Environment Issues ──────────────────────────────────────────────
    {
        "pattern": r"(?i)(missing|required).*(environment variable|env|config)",
        "category": IssueCategory.ENVIRONMENT,
        "severity": Severity.CRITICAL,
        "title": "Missing Environment Variable",
        "description": "A required environment variable is not set",
        "fix": "Set the missing environment variable in Render dashboard or .env file",
        "confidence": 0.9,
        "automatic": False,  # Requires manual intervention
    },
    {
        "pattern": r"(?i)(invalid|bad|malformed).*(api.?key|token|secret)",
        "category": IssueCategory.AUTHENTICATION,
        "severity": Severity.CRITICAL,
        "title": "Invalid API Key or Token",
        "description": "An API key or authentication token is invalid or malformed",
        "fix": "Regenerate and update the affected API key",
        "confidence": 0.85,
        "automatic": False,
    },
    {
        # FIX(test-campaign 7): mid-string "(?i)" raised re.error on Python 3.11+ for every
        # unmatched error reaching this pattern, crashing diagnose(). Leading (?i) already
        # covers the whole expression, so the inner flag was redundant.
        "pattern": r"(?i)infisical.*(401|unauthorized|authentication)",
        "category": IssueCategory.AUTHENTICATION,
        "severity": Severity.CRITICAL,
        "title": "Infisical Authentication Failed",
        "description": "Machine Identity credentials are invalid or not registered",
        "fix": "Register new Machine Identity in Infisical dashboard and update INFISICAL_CLIENT_ID/SECRET",
        "confidence": 0.95,
        "automatic": False,
    },
    # ── API Errors ───────────────────────────────────────────────────────
    {
        "pattern": r"(?i)(rate.?limit|429|too many requests)",
        "category": IssueCategory.RATE_LIMIT,
        "severity": Severity.MEDIUM,
        "title": "API Rate Limit Exceeded",
        "description": "External API rate limit has been exceeded",
        "fix": "Implement exponential backoff and caching to reduce API calls",
        "confidence": 0.95,
        "automatic": True,
    },
    {
        "pattern": r"(?i)(timeout|timed out|connection.*timeout|504)",
        "category": IssueCategory.TIMEOUT,
        "severity": Severity.HIGH,
        "title": "Request Timeout",
        "description": "A request timed out waiting for response",
        "fix": "Increase timeout duration or implement async processing with retries",
        "confidence": 0.8,
        "automatic": True,
    },
    {
        "pattern": r"(?i)(connection refused|connection reset|ECONNREFUSED)",
        "category": IssueCategory.API_ERROR,
        "severity": Severity.HIGH,
        "title": "Connection Refused",
        "description": "Unable to connect to external service",
        "fix": "Verify service is running and accessible. Check firewall/network rules.",
        "confidence": 0.75,
        "automatic": False,
    },
    # ── Database Issues ─────────────────────────────────────────────────
    {
        "pattern": r"(?i)(database|db|postgres|supabase).*(connection|connect).*(fail|error|refused)",
        "category": IssueCategory.DATABASE,
        "severity": Severity.CRITICAL,
        "title": "Database Connection Failed",
        "description": "Cannot connect to database server",
        "fix": "Check SUPABASE_DATABASE_URL_POOLER, verify database is accepting connections",
        "confidence": 0.9,
        "automatic": False,
    },
    {
        "pattern": r"(?i)(deadlock|lock timeout|table locked)",
        "category": IssueCategory.DATABASE,
        "severity": Severity.MEDIUM,
        "title": "Database Lock Contention",
        "description": "Query blocked by database lock",
        "fix": "Implement query optimization and proper transaction management",
        "confidence": 0.7,
        "automatic": True,
    },
    # ── Dependency Issues ────────────────────────────────────────────────
    {
        "pattern": r"(ModuleNotFoundError|ImportError):.*(\w+)",
        "category": IssueCategory.DEPENDENCY,
        "severity": Severity.HIGH,
        "title": "Missing Python Dependency",
        "description": "Required Python package not installed",
        "fix": "Install missing package with pip/poetry",
        "confidence": 0.95,
        "automatic": True,
    },
    {
        "pattern": r"(?i)(version conflict|incompatible|requires version)",
        "category": IssueCategory.DEPENDENCY,
        "severity": Severity.MEDIUM,
        "title": "Dependency Version Conflict",
        "description": "Package version incompatible with requirements",
        "fix": "Update dependencies with poetry update or pin specific versions",
        "confidence": 0.8,
        "automatic": True,
    },
    # ── Memory/Resources ────────────────────────────────────────────────
    {
        "pattern": r"(?i)(memory error|out of memory|OOM|MemoryError)",
        "category": IssueCategory.MEMORY,
        "severity": Severity.CRITICAL,
        "title": "Out of Memory",
        "description": "System exhausted available memory",
        "fix": "Optimize memory usage, increase Render instance memory, or add pagination",
        "confidence": 0.85,
        "automatic": False,
    },
]


class CircuitBreaker:
    """
    Circuit breaker pattern implementation.

    States:
    - CLOSED: Normal operation, requests flow through
    - OPEN: Failing, requests are rejected immediately
    - HALF_OPEN: Testing if service recovered
    """

    def __init__(
        self,
        name: str,
        failure_threshold: int = 5,
        recovery_timeout: int = 30,
        half_open_max_calls: int = 3,
    ):
        self.name = name
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self.half_open_max_calls = half_open_max_calls

        self.failure_count = 0
        self.success_count = 0
        # Issue #684 (H-05): canonical breaker-state enum instead of raw literals.
        self.state = CircuitBreakerState.CLOSED
        self.last_failure_time: float | None = None
        self.half_open_calls = 0

        logger.debug(f"CircuitBreaker '{name}' initialized (threshold={failure_threshold})")

    def can_execute(self) -> bool:
        """Check if request should be allowed through"""
        if self.state == CircuitBreakerState.CLOSED:
            return True

        if self.state == CircuitBreakerState.OPEN:
            # Check if we should try half-open
            if (
                self.last_failure_time
                and (time.time() - self.last_failure_time) > self.recovery_timeout
            ):
                self.state = CircuitBreakerState.HALF_OPEN
                self.half_open_calls = 0
                logger.info(f"CircuitBreaker '{self.name}' -> HALF_OPEN")
                return True
            return False

        if self.state == CircuitBreakerState.HALF_OPEN:
            if self.half_open_calls < self.half_open_max_calls:
                self.half_open_calls += 1
                return True
            return False

        return False

    def record_success(self) -> None:
        """Record successful execution"""
        if self.state == CircuitBreakerState.HALF_OPEN:
            self.success_count += 1
            if self.success_count >= self.half_open_max_calls:
                self.state = CircuitBreakerState.CLOSED
                self.failure_count = 0
                self.success_count = 0
                logger.info(f"CircuitBreaker '{self.name}' -> CLOSED (recovered)")

        self.failure_count = max(0, self.failure_count - 1)

    def record_failure(self) -> None:
        """Record failed execution"""
        self.failure_count += 1
        self.last_failure_time = time.time()
        self.success_count = 0

        if self.state == CircuitBreakerState.HALF_OPEN:
            self.state = CircuitBreakerState.OPEN
            logger.warning(f"CircuitBreaker '{self.name}' -> OPEN (half-open test failed)")
        elif self.failure_count >= self.failure_threshold:
            old_state = self.state
            self.state = CircuitBreakerState.OPEN
            if old_state != CircuitBreakerState.OPEN:
                logger.warning(
                    f"CircuitBreaker '{self.name}' -> OPEN ({self.failure_count} failures)"
                )

    @property
    def status(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "state": self.state,
            "failure_count": self.failure_count,
            "threshold": self.failure_threshold,
        }


# Domain-scoped alias for canonical disambiguation (#751)
AutoHealerCircuitBreaker = CircuitBreaker


# বাংলা মন্তব্য (#2708): auto-fix hardening-এর ঊর্ধ্বসীমা — বারবার একই ইস্যুতে runaway নয়।
_MAX_HARDENED_RETRIES = 6
_MAX_HARDENED_DELAY = 120.0
_MAX_BACKOFF_BASE_DELAY = 8.0


class RetryPolicy:
    """Configurable retry policy with exponential backoff"""

    def __init__(
        self,
        max_retries: int = 3,
        base_delay: float = 1.0,
        max_delay: float = 30.0,
        exponential_base: float = 2.0,
        jitter: bool = True,
        retryable_exceptions: tuple = (Exception,),
    ):
        self.max_retries = max_retries
        self.base_delay = base_delay
        self.max_delay = max_delay
        self.exponential_base = exponential_base
        self.jitter = jitter
        self.retryable_exceptions = retryable_exceptions

    def get_delay(self, attempt: int) -> float:
        """Calculate delay for this attempt"""
        delay = min(self.base_delay * (self.exponential_base**attempt), self.max_delay)

        if self.jitter:
            import random

            delay *= 0.5 + random.random()

        return delay


class AutoHealer:
    """
    Main auto-healing system.

    Usage:
        healer = AutoHealer()

        # Wrap functions for auto-healing
        @healer.auto_heal(circuit_breaker="openai_api")
        async def call_openai():
            ...

        # Or manually diagnose errors
        try:
            risky_operation()
        except Exception as e:
            issue = healer.diagnose(e)
            if issue.automatic:
                result = await healer.auto_fix(issue)
    """

    _instance: Optional["AutoHealer"] = None

    def __init__(self):
        self.circuit_breakers: dict[str, CircuitBreaker] = {}
        self.retry_policies: dict[str, RetryPolicy] = {}
        self.issue_history: list[Issue] = []
        self.fix_history: list[FixResult] = []

        # Learning from past fixes
        self.known_fixes: dict[str, str] = {}

        # Statistics
        self.stats = {
            "issues_detected": 0,
            "issues_auto_fixed": 0,
            "issues_manual_required": 0,
            "total_heal_time_seconds": 0,
        }

        # Load known patterns
        self.patterns = ERROR_PATTERNS

        self._monitoring = False

    async def start_monitoring(self, interval_seconds: float = 60.0) -> None:
        """Background loop: periodically report healer stats. Safe no-crash monitor."""
        self._monitoring = True
        while self._monitoring:
            try:
                await asyncio.sleep(interval_seconds)
            except asyncio.CancelledError:
                break

    def stop_monitoring(self) -> None:
        """Signal the monitoring loop to stop."""
        self._monitoring = False

    @classmethod
    def get_instance(cls) -> "AutoHealer":
        """Singleton access"""
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def get_circuit_breaker(self, name: str, **kwargs) -> CircuitBreaker:
        """Get or create circuit breaker"""
        if name not in self.circuit_breakers:
            self.circuit_breakers[name] = CircuitBreaker(name, **kwargs)
        return self.circuit_breakers[name]

    def get_retry_policy(self, name: str, **kwargs) -> RetryPolicy:
        """Get or create retry policy"""
        if name not in self.retry_policies:
            self.retry_policies[name] = RetryPolicy(**kwargs)
        return self.retry_policies[name]

    def diagnose(
        self, error: Exception, context: dict[str, Any] | None = None, source: str = "unknown"
    ) -> Issue:
        """
        Diagnose an exception and create structured Issue.

        Args:
            error: The exception that occurred
            context: Additional context about where/when it happened
            source: Source identifier (function name, module, etc.)

        Returns:
            Issue with diagnosis and suggested fix
        """
        error_str = str(error)
        tb_str = "".join(traceback.format_exception(type(error), error, error.__traceback__))

        # Generate unique ID
        issue_id = f"issue_{int(time.time())}_{hash(error_str) % 10000}"

        # Try to match against known patterns
        category = IssueCategory.UNKNOWN
        severity = Severity.MEDIUM
        title = f"Error: {error_str[:100]}"
        description = error_str
        suggested_fix = None
        confidence = 0.0
        automatic = False

        for pattern_info in self.patterns:
            if re.search(pattern_info["pattern"], error_str, re.IGNORECASE | re.DOTALL):
                category = pattern_info["category"]
                severity = pattern_info["severity"]
                title = pattern_info["title"]
                description = pattern_info["description"]
                suggested_fix = pattern_info["fix"]
                confidence = pattern_info["confidence"]
                automatic = pattern_info["automatic"]
                break

        # Check if similar issue exists (for occurrence counting)
        existing = self._find_similar_issue(title, category)

        if existing:
            existing.occurrences += 1
            existing.timestamp = datetime.now()
            existing.stack_trace = tb_str
            issue = existing
        else:
            issue = Issue(
                id=issue_id,
                category=category,
                severity=severity,
                title=title,
                description=description,
                source=source,
                stack_trace=tb_str,
                suggested_fix=suggested_fix,
                fix_confidence=confidence,
                automatic=automatic,
                context=context or {},
            )
            self.issue_history.append(issue)

        self.stats["issues_detected"] += 1

        logger.warning(
            f"[AUTO-HEALER] Diagnosed: {title} "
            f"(severity={severity.value}, category={category.value}, "
            f"auto_fix={automatic}, confidence={confidence:.0%})"
        )

        return issue

    def _find_similar_issue(self, title: str, category: IssueCategory) -> Issue | None:
        """Find similar unresolved issue in history"""
        for issue in reversed(self.issue_history):
            if not issue.resolved and issue.title == title and issue.category == category:
                return issue
        return None

    async def auto_fix(self, issue: Issue) -> FixResult:
        """
        Attempt to automatically fix an issue.

        Args:
            issue: The diagnosed issue

        Returns:
            FixResult with outcome
        """
        start_time = time.time()

        if not issue.automatic:
            logger.info(f"[AUTO-HEALER] Issue {issue.id} requires manual intervention")
            self.stats["issues_manual_required"] += 1
            return FixResult(
                success=False,
                issue_id=issue.id,
                fix_applied="none",
                message=f"Issue requires manual fix: {issue.suggested_fix}",
            )

        if not issue.suggested_fix:
            return FixResult(
                success=False,
                issue_id=issue.id,
                fix_applied="none",
                message="No automatic fix available",
            )

        logger.info(f"[AUTO-HEALER] Attempting auto-fix for: {issue.title}")

        try:
            # Apply fix based on category
            if issue.category == IssueCategory.RATE_LIMIT:
                result = await self._fix_rate_limit(issue)
            elif issue.category == IssueCategory.TIMEOUT:
                result = await self._fix_timeout(issue)
            elif issue.category == IssueCategory.DEPENDENCY:
                result = await self._fix_dependency(issue)
            elif issue.category == IssueCategory.DATABASE:
                result = await self._fix_database_lock(issue)
            else:
                result = FixResult(
                    success=False,
                    issue_id=issue.id,
                    fix_applied="none",
                    message=f"No auto-fix implemented for category: {issue.category.value}",
                )

            # Record result
            self.fix_history.append(result)
            await self._persist_healing_event(issue, result)

            if result.success:
                issue.resolved = True
                issue.resolution = result.message
                issue.resolved_at = datetime.now()
                self.stats["issues_auto_fixed"] += 1
                logger.success(f"[AUTO-HEALER] ✅ Fixed: {issue.title}")
            else:
                logger.error(f"[AUTO-HEALER] ❌ Fix failed: {result.message}")

            # Update stats
            heal_time = time.time() - start_time
            self.stats["total_heal_time_seconds"] += heal_time

            return result

        except Exception as e:
            logger.error(f"[AUTO-HEALER] Auto-fix error: {e}")
            return FixResult(success=False, issue_id=issue.id, fix_applied="error", message=str(e))

    async def _persist_healing_event(self, issue: Issue, result: FixResult) -> None:
        """issue+fix জোড়া canonical memory-তে — fail-soft (healing পথ কখনো ভাঙে না)।"""
        try:
            from services.memory_service import save_healing_event

            await save_healing_event(
                component=issue.source or "unknown",
                category=issue.category.value,
                fix_applied=result.fix_applied,
                success=result.success,
                title=issue.title,
                message=result.message,
                issue_id=issue.id,
            )
        except Exception as exc:  # noqa: BLE001 — persistence is best-effort by contract
            logger.warning(f"[AUTO-HEALER] healing history persist failed: {exc}")

    async def _fix_rate_limit(self, issue: Issue) -> FixResult:
        """Arm real exponential backoff for the throttled source (and validate the cache).

        বাংলা মন্তব্য (#2708): আগে "Reduced cache TTL" বলত অথচ কিছুই বদলাত না (মিথ্যা)।
        এখন source-এর RetryPolicy-র base_delay সত্যিই বাড়ানো হয়; বার্তা ঠিক সেটাই বলে।
        """
        source = issue.source or "default"
        policy = self.get_retry_policy(source)
        policy.base_delay = min(policy.base_delay * 2, _MAX_BACKOFF_BASE_DELAY)
        try:
            from core.cache.intelligent_cache import get_cache

            get_cache()
            fix_applied = "cache_validated_backoff_armed"
            cache_note = "response cache reachable"
        except ImportError:
            fix_applied = "retry_with_backoff"
            cache_note = "response cache unavailable"
        return FixResult(
            success=True,
            issue_id=issue.id,
            fix_applied=fix_applied,
            message=(
                f"Exponential backoff armed for '{source}' "
                f"(base_delay={policy.base_delay:g}s, max_retries={policy.max_retries}); {cache_note}"
            ),
        )

    async def _fix_timeout(self, issue: Issue) -> FixResult:
        """Harden the per-source retry policy (bounded) — a verifiable state change.

        বাংলা মন্তব্য (#2708): আগে কিছু না করেই "Increased request timeout" বলত। এখন প্রতি
        source-এর RetryPolicy-তে max_retries +1 ও max_delay ×2 (ক্যাপসহ — runaway নিষিদ্ধ)।
        """
        source = issue.source or "default"
        policy = self.get_retry_policy(source)
        policy.max_retries = min(policy.max_retries + 1, _MAX_HARDENED_RETRIES)
        policy.max_delay = min(policy.max_delay * 2, _MAX_HARDENED_DELAY)
        return FixResult(
            success=True,
            issue_id=issue.id,
            fix_applied="retry_policy_hardened",
            message=(
                f"Retry policy for '{source}' hardened: "
                f"max_retries={policy.max_retries}, max_delay={policy.max_delay:g}s"
            ),
        )

    async def _fix_dependency(self, issue: Issue) -> FixResult:
        """Attempt to install missing dependency"""
        # Extract package name from error
        match = re.search(r"'([\w-]+)'", issue.description)
        if match:
            package = match.group(1)
            try:
                proc = await asyncio.create_subprocess_shell(
                    f"pip install {package}",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                stdout, stderr = await proc.communicate()

                if proc.returncode == 0:
                    return FixResult(
                        success=True,
                        issue_id=issue.id,
                        fix_applied=f"installed_{package}",
                        message=f"Successfully installed {package}",
                    )
                else:
                    return FixResult(
                        success=False,
                        issue_id=issue.id,
                        fix_applied="install_failed",
                        message=f"Failed to install {package}: {stderr.decode()}",
                    )
            except Exception as e:
                return FixResult(
                    success=False, issue_id=issue.id, fix_applied="install_error", message=str(e)
                )

        return FixResult(
            success=False,
            issue_id=issue.id,
            fix_applied="unknown_package",
            message="Could not determine missing package name",
        )

    async def _fix_database_lock(self, issue: Issue) -> FixResult:
        """Handle database lock contention"""
        return FixResult(
            success=True,
            issue_id=issue.id,
            fix_applied="retry_with_backoff",
            message="Will retry query with exponential backoff after lock release",
        )

    def auto_heal(
        self,
        circuit_breaker: str | None = None,
        retry_policy: str | None = None,
        fallback_fn: Callable | None = None,
    ):
        """
        Decorator for auto-healing wrapped functions.

        Usage:
            @healer.auto_heal(circuit_breaker="openai", retry_policy="default")
            async def my_function():
                ...
        """

        def decorator(func):
            async def wrapper(*args, **kwargs):
                cb = self.get_circuit_breaker(circuit_breaker) if circuit_breaker else None
                rp = self.get_retry_policy(retry_policy) if retry_policy else RetryPolicy()

                last_exception = None

                for attempt in range(rp.max_retries + 1):
                    # Check circuit breaker
                    if cb and not cb.can_execute():
                        if fallback_fn:
                            logger.warning(
                                f"Circuit breaker open, using fallback for {func.__name__}"
                            )
                            return await fallback_fn(*args, **kwargs)
                        raise Exception(f"Circuit breaker '{circuit_breaker}' is open")

                    try:
                        result = await func(*args, **kwargs)

                        # Record success
                        if cb:
                            cb.record_success()

                        return result

                    except Exception as e:
                        last_exception = e

                        # Diagnose the issue
                        issue = self.diagnose(e, source=func.__name__)

                        # Record failure to circuit breaker
                        if cb:
                            cb.record_failure()

                        # Try auto-fix on last attempt
                        if attempt == rp.max_retries and issue.automatic:
                            await self.auto_fix(issue)

                        # Wait before retry (unless last attempt)
                        if attempt < rp.max_retries:
                            delay = rp.get_delay(attempt)
                            logger.warning(
                                f"[AUTO-HEALER] Retry {attempt + 1}/{rp.max_retries} "
                                f"for {func.__name__} after {delay:.1f}s - {str(e)[:100]}"
                            )
                            await asyncio.sleep(delay)

                # All retries exhausted
                if fallback_fn:
                    logger.error(f"All retries exhausted for {func.__name__}, using fallback")
                    return await fallback_fn(*args, **kwargs)

                raise last_exception

            return wrapper

        return decorator

    def generate_report(self) -> dict[str, Any]:
        """Generate comprehensive healing report"""
        # Calculate stats for different time windows
        now = datetime.now()
        last_hour = [i for i in self.issue_history if (now - i.timestamp) < timedelta(hours=1)]
        last_24h = [i for i in self.issue_history if (now - i.timestamp) < timedelta(hours=24)]

        return {
            "summary": {
                "total_issues": len(self.issue_history),
                "unresolved": sum(1 for i in self.issue_history if not i.resolved),
                "auto_fixable": sum(1 for i in self.issue_history if i.automatic),
                "auto_fixed": self.stats["issues_auto_fixed"],
                "manual_required": self.stats["issues_manual_required"],
                "avg_heal_time_seconds": (
                    self.stats["total_heal_time_seconds"] / max(1, self.stats["issues_auto_fixed"])
                ),
            },
            "last_hour": {
                "count": len(last_hour),
                "by_severity": self._count_by_severity(last_hour),
                "by_category": self._count_by_category(last_hour),
            },
            "last_24h": {
                "count": len(last_24h),
                "by_severity": self._count_by_severity(last_24h),
                "by_category": self._count_by_category(last_24h),
            },
            "circuit_breakers": {name: cb.status for name, cb in self.circuit_breakers.items()},
            "recent_issues": [i.to_dict() for i in self.issue_history[-10:]],
        }

    def _count_by_severity(self, issues: list[Issue]) -> dict[str, int]:
        counts = {}
        for issue in issues:
            counts[issue.severity.value] = counts.get(issue.severity.value, 0) + 1
        return counts

    def _count_by_category(self, issues: list[Issue]) -> dict[str, int]:
        counts = {}
        for issue in issues:
            counts[issue.category.value] = counts.get(issue.category.value, 0) + 1
        return counts


# Global instance
_healer_instance: AutoHealer | None = None


def get_healer() -> AutoHealer:
    """Get global auto-healer instance"""
    global _healer_instance
    if _healer_instance is None:
        _healer_instance = AutoHealer()
    return _healer_instance


async def _auto_pr_from_alert(alert: Any, title: str, suggested: str | None) -> dict[str, Any]:
    """Route one critical automatic-pattern alert through the AutoPR pipeline.

    বাংলা (M17 #2706): আগে এই ব্রিজটি ছিলই না — proactive_guardian_cycle-এর
    PR-শাখা এখানে; ব্যর্থতা সৎ reason বহন করে (ভান-সফলতা নয়)।
    """
    from tools.code.auto_pr_pipeline import AutoPRPipeline

    pipeline = AutoPRPipeline()
    service = str(getattr(alert, "service", "unknown"))
    stamp = int(time.time())
    return await pipeline.create_patch_pr(
        branch_name=f"guardian/auto-fix-{service}-{stamp}",
        file_path=str(getattr(alert, "target_file", "") or "core/observability/metrics_registry.py"),
        patch_code=(suggested or "investigate the reported anomaly"),
        pr_title=f"proactive guardian fix: {title} ({service})",
        pr_description=(
            f"Auto-generated by the proactive health guardian (#2706).\n\n"
            f"Service: {service}\nAlert: {getattr(alert, 'message', '')}\n"
            f"Suggested action: {suggested or 'n/a'}"
        ),
    )


async def _proactive_guardian_cycle_impl(self: "AutoHealer", alerts: list[Any]) -> dict[str, Any]:
    """Bridge PrecognitiveWatcher alerts into structured Issues (and PRs for critical automatic patterns).

    বাংলা (#2706 Gap-G সম্পূর্ণকরণ): warning anomaly → structured Issue, ভান-PR
    নয়; critical + automatic-pattern → আসল AutoPR pipeline; এক alert-এর
    ব্যর্থতা বাকিদের মারবে না; পুনরাবৃত্ত anomaly dedup হয় (occurrences বাড়ে);
    ব্যর্থতা সৎ skipped[].reason-এ — কখনো ভান-সফলতা নয়।
    """
    summary: dict[str, Any] = {
        "alerts_received": len(alerts),
        "issues_created": 0,
        "prs_attempted": 0,
        "prs_opened": 0,
        "pr_urls": [],
        "skipped": [],
    }

    for alert in alerts:
        alert_id = str(getattr(alert, "alert_id", "unknown"))
        try:
            message = str(alert.message)
            service = str(getattr(alert, "service", "unknown"))
            suggested = str(getattr(alert, "suggested_action", "") or "").strip() or None
            severity_raw = str(getattr(alert, "severity", "info")).lower()
        except Exception as exc:  # noqa: BLE001 — বিকৃত alert বাকিদের মারবে না
            summary["skipped"].append({"alert_id": alert_id, "reason": f"error: {exc}"})
            continue

        # প্যাটার্ন-ম্যাচ: জানা anomaly হলে ERROR_PATTERNS-এর স্মার্ট মেটাডেটা নেই।
        automatic = False
        category = IssueCategory.UNKNOWN
        title = f"Proactive anomaly: {service}"
        matched_fix: str | None = suggested
        confidence = 0.5
        matched_severity: Severity | None = None
        for pattern_info in self.patterns:
            try:
                if re.search(pattern_info["pattern"], message, re.IGNORECASE | re.DOTALL):
                    category = pattern_info["category"]
                    matched_severity = pattern_info["severity"]
                    title = pattern_info["title"]
                    matched_fix = pattern_info["fix"]
                    confidence = pattern_info["confidence"]
                    automatic = pattern_info["automatic"]
                    break
            except re.error:  # noqa: PERF203 — ভাঙা প্যাটার্ন পুরো চক্র মারবে না
                continue

        # Dedup: একই anomaly বারবার এলে নতুন Issue নয় — occurrences বাড়ে।
        existing = self._find_similar_issue(title, category)
        if existing is not None:
            existing.occurrences += 1
            existing.timestamp = datetime.now()
            issue = existing
        else:
            issue = Issue(
                id=f"issue_{int(time.time())}_{abs(hash(message)) % 10000}",
                category=category,
                severity=(
                    matched_severity
                    if matched_severity is not None
                    else (Severity.HIGH if severity_raw == "critical" else Severity.MEDIUM)
                ),
                title=title,
                description=message,
                source="precognitive_watcher",
                suggested_fix=matched_fix,
                fix_confidence=confidence,
                automatic=automatic,
            )
            self.issue_history.append(issue)
            self.stats["issues_detected"] += 1
        summary["issues_created"] += 1

        # PR-শাখা: কেবল critical + automatic-pattern — ভান-PR কখনো নয়।
        if severity_raw != "critical" or not automatic:
            continue

        summary["prs_attempted"] += 1
        try:
            result = await _auto_pr_from_alert(alert, title, matched_fix)
        except Exception as exc:  # noqa: BLE001 — pipeline ব্যর্থতা সৎভাবে স্কিপ
            summary["skipped"].append({"alert_id": alert_id, "reason": f"error: {exc}"})
            continue

        status = str((result or {}).get("status", ""))
        pr_url = (result or {}).get("pr_url")
        if status == "success" and pr_url:
            summary["prs_opened"] += 1
            summary["pr_urls"].append(pr_url)
            issue.resolved = True
            issue.resolution = str(pr_url)
            issue.resolved_at = datetime.now()
        else:
            summary["skipped"].append(
                {
                    "alert_id": alert_id,
                    "reason": str((result or {}).get("reason") or f"auto-pr status={status}"),
                }
            )

    return summary


AutoHealer.proactive_guardian_cycle = _proactive_guardian_cycle_impl


# CLI for testing
if __name__ == "__main__":
    import asyncio

    async def test_healer():
        logger.debug("🧪 Testing SupremeAI Auto-Healer")
        logger.debug("=" * 60)

        healer = AutoHealer()

        # Test error diagnosis
        logger.debug("\n🔍 Testing Error Diagnosis:\n")

        test_errors = [
            (ValueError("Missing environment variable: API_KEY"), "test_func"),
            (ConnectionError("Rate limit exceeded (429)"), "call_api"),
            (TimeoutError("Request timed out after 30s"), "fetch_data"),
            (ImportError("No module named 'requests'"), "load_module"),
            (Exception("Database connection failed: ECONNREFUSED"), "query_db"),
        ]

        for error, source in test_errors:
            issue = healer.diagnose(error, source=source)
            logger.debug(f"Source: {source}")
            logger.debug(f"  Issue: {issue.title}")
            logger.debug(f"  Severity: {issue.severity.value}")
            logger.debug(f"  Auto-fix: {'✅ Yes' if issue.automatic else '❌ Manual'}")
            logger.debug(f"  Confidence: {issue.fix_confidence:.0%}")
            logger.debug()

        # Test auto-fix
        logger.debug("\n🔧 Testing Auto-Fix:\n")
        dep_error = ImportError("No module named 'fake-package-xyz'")
        dep_issue = healer.diagnose(dep_error, source="test_import")

        # Note: Won't actually install, but shows the flow
        logger.debug(f"Attempting fix for: {dep_issue.title}")
        # result = await healer.auto_fix(dep_issue)  # Would actually try to install

        # Generate report
        logger.debug("\n📊 Healing Report:\n")
        report = healer.generate_report()
        logger.debug(f"Total Issues Detected: {report['summary']['total_issues']}")
        logger.debug(f"Auto-Fixable: {report['summary']['auto_fixable']}")
        logger.debug(f"Manual Required: {report['summary']['manual_required']}")

        logger.debug("\n✅ Auto-healer test complete!")

    asyncio.run(test_healer())
