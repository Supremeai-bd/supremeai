"""Zero-cost architecture: Phase 3 — self-healing adaptive circuit breaker.

বাংলা: Phase 3 — স্ব-নিরাময়ী adaptive circuit breaker।
Split out of ``zero_cost_patch_phase1_4`` (P2 large-file split); that module
re-exports every public name, so existing imports keep working.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import (
    Any,
)

from core.monitoring.logging_config import logger
from core.zero_cost_architecture.zero_cost_config import ZeroCostConfig, get_zero_cost_config

# ============================================================================
# PHASE 3: SELF-HEALING ADAPTIVE CIRCUIT BREAKER
# ============================================================================


class AdaptiveCircuitBreakerState(Enum):
    """Enhanced circuit breaker states with degradation levels."""

    CLOSED = "closed"  # Normal operation
    DEGRADED = "degraded"  # Slowing down, increased monitoring
    OPEN = "open"  # Failing, rejecting requests
    HALF_OPEN = "half_open"  # Testing recovery
    FORCE_CLOSED = "force_closed"  # Admin override - always allow
    ISOLATED = "isolated"  # Component isolated for investigation


@dataclass
class BreakerMetrics:
    """Metrics for adaptive circuit breaker tuning."""

    total_requests: int = 0
    successful_requests: int = 0
    failed_requests: int = 0
    rejected_requests: int = 0
    avg_response_time_ms: float = 0.0
    failure_rate: float = 0.0
    consecutive_failures: int = 0
    consecutive_successes: int = 0
    last_failure_time: float | None = None
    last_success_time: float | None = None
    state_changes: int = 0
    adaptive_threshold_history: list[int] = field(default_factory=list)


class AdaptiveCircuitBreaker:
    """
    Self-healing circuit breaker with adaptive thresholds.

    বাংলা: Traditional circuit breaker-এর উপরে intelligence যোগ করা হয়েছে।
    System নিজেই নিজের threshold optimize করে।

    KEY FEATURES:
    1. Adaptive Threshold Adjustment: Learns optimal failure threshold
    2. Degraded State: Gradual slowdown before full open
    3. Health Score Integration: Considers multiple signals
    4. Self-Recovery: Automatic testing and restoration
    5. Isolation Mode: Safe investigation mode
    6. Metrics Export: For monitoring dashboards

    ADAPTIVE ALGORITHM:
    - Monitors failure patterns over time
    - Adjusts threshold based on failure rate trends
    - More conservative during high traffic
    - More aggressive during low traffic
    """

    def __init__(
        self,
        name: str,
        config: ZeroCostConfig | None = None,
        initial_failure_threshold: int | None = None,
        initial_recovery_timeout: float | None = None,
    ):
        self.name = name
        self.config = config or get_zero_cost_config()

        # Dynamic thresholds (can be adjusted by learning engine)
        self.failure_threshold = (
            initial_failure_threshold or self.config.CIRCUIT_BREAKER_FAILURE_THRESHOLD
        )
        self.recovery_timeout = (
            initial_recovery_timeout or self.config.CIRCUIT_BREAKER_COOLDOWN_SECONDS
        )
        self.half_open_max_calls = self.config.CIRCUIT_BREAKER_HALF_OPEN_MAX_CALLS

        # Current state
        self.state = AdaptiveCircuitBreakerState.CLOSED
        self._state_entry_time: float = time.monotonic()
        self._half_open_calls: int = 0

        # Metrics collection
        self.metrics = BreakerMetrics()

        # Adaptive learning state
        self._adaptive_enabled = self.config.CIRCUIT_BREAKER_ADAPTIVE_ENABLED
        self._failure_history: list[tuple[float, bool]] = []  # (timestamp, success)
        self._max_history_size: int = 200

        # Health score (0-100, higher is better)
        self._health_score: float = 100.0

        # Lock for thread safety
        self._lock: asyncio.Lock = asyncio.Lock()

        logger.info(
            f"AdaptiveCircuitBreaker '{name}' initialized: "
            f"threshold={self.failure_threshold}, recovery={self.recovery_timeout}s, "
            f"adaptive={'enabled' if self._adaptive_enabled else 'disabled'}"
        )

    @property
    def health_score(self) -> float:
        """Current health score (0-100)."""
        return self._health_score

    @property
    def is_available(self) -> bool:
        """Check if circuit allows requests."""
        return self.state in (
            AdaptiveCircuitBreakerState.CLOSED,
            AdaptiveCircuitBreakerState.DEGRADED,
            AdaptiveCircuitBreakerState.HALF_OPEN,
            AdaptiveCircuitBreakerState.FORCE_CLOSED,
        )

    async def acquire(self) -> bool:
        """
        Attempt to acquire permission to make a request.

        Returns:
            True if request should proceed
        """
        async with self._lock:
            self.metrics.total_requests += 1

            if self.state == AdaptiveCircuitBreakerState.FORCE_CLOSED:
                return True

            if self.state == AdaptiveCircuitBreakerState.ISOLATED:
                self.metrics.rejected_requests += 1
                return False

            if self.state == AdaptiveCircuitBreakerState.OPEN:
                # Check if recovery timeout has passed
                elapsed = time.monotonic() - self._state_entry_time
                if elapsed >= self.recovery_timeout:
                    logger.info(f"Circuit '{self.name}' transitioning to HALF_OPEN")
                    self._transition_to(AdaptiveCircuitBreakerState.HALF_OPEN)
                    return True
                else:
                    self.metrics.rejected_requests += 1
                    return False

            if self.state == AdaptiveCircuitBreakerState.HALF_OPEN:
                if self._half_open_calls >= self.half_open_max_calls:
                    self.metrics.rejected_requests += 1
                    return False
                self._half_open_calls += 1
                return True

            # CLOSED or DEGRADED - allow through
            return True

    async def record_success(self, response_time_ms: float | None = None) -> None:
        """Record a successful request."""
        async with self._lock:
            self.metrics.successful_requests += 1
            self.metrics.consecutive_successes += 1
            self.metrics.consecutive_failures = 0
            self.metrics.last_success_time = time.monotonic()

            # Record for adaptive learning
            self._record_outcome(True)

            # Update health score
            self._update_health_score(success=True, response_time=response_time_ms)

            # State transitions
            if self.state == AdaptiveCircuitBreakerState.HALF_OPEN:
                logger.info(f"Circuit '{self.name}' recovered, transitioning to CLOSED")
                self._transition_to(AdaptiveCircuitBreakerState.CLOSED)
            elif self.state == AdaptiveCircuitBreakerState.DEGRADED:
                # Check if we should exit degraded state
                if self.metrics.consecutive_successes >= self.failure_threshold // 2:
                    logger.info(f"Circuit '{self.name}' exiting DEGRADED state")
                    self._transition_to(AdaptiveCircuitBreakerState.CLOSED)

    async def record_failure(self, error: Exception | None = None) -> None:
        """Record a failed request."""
        async with self._lock:
            self.metrics.failed_requests += 1
            self.metrics.consecutive_failures += 1
            self.metrics.consecutive_successes = 0
            self.metrics.last_failure_time = time.monotonic()

            # Record for adaptive learning
            self._record_outcome(False)

            # Update health score
            self._update_health_score(success=False)

            # State transitions based on current state
            if self.state == AdaptiveCircuitBreakerState.HALF_OPEN:
                logger.warning(f"Circuit '{self.name}' failed in HALF_OPEN, reopening")
                self._transition_to(AdaptiveCircuitBreakerState.OPEN)
            elif self.state == AdaptiveCircuitBreakerState.DEGRADED:
                if self.metrics.consecutive_failures >= self.failure_threshold:
                    logger.warning(f"Circuit '{self.name}' opening from DEGRADED state")
                    self._transition_to(AdaptiveCircuitBreakerState.OPEN)
            elif self.state == AdaptiveCircuitBreakerState.CLOSED:
                if self.metrics.consecutive_failures >= self.failure_threshold:
                    # Consider DEGRADED first if health score is moderate
                    if 40 <= self._health_score <= 70:
                        logger.warning(f"Circuit '{self.name}' entering DEGRADED state")
                        self._transition_to(AdaptiveCircuitBreakerState.DEGRADED)
                    else:
                        logger.warning(f"Circuit '{self.name}' opening")
                        self._transition_to(AdaptiveCircuitBreakerState.OPEN)

            # Trigger adaptive adjustment
            if self._adaptive_enabled:
                await self._adjust_threshold()

    def _transition_to(self, new_state: AdaptiveCircuitBreakerState) -> None:
        """Transition to a new state."""
        old_state = self.state
        self.state = new_state
        self._state_entry_time = time.monotonic()
        self.metrics.state_changes += 1

        if new_state == AdaptiveCircuitBreakerState.HALF_OPEN:
            self._half_open_calls = 0

        logger.info(f"Circuit '{self.name}' state change: {old_state.value} -> {new_state.value}")

    def _record_outcome(self, success: bool) -> None:
        """Record outcome for adaptive learning."""
        now = time.monotonic()
        self._failure_history.append((now, success))

        # Trim history
        if len(self._failure_history) > self._max_history_size:
            keep = self._max_history_size // 2
            self._failure_history = self._failure_history[-keep:]

    def _update_health_score(self, success: bool, response_time: float | None = None) -> None:
        """
        Update health score based on outcomes.

        Health score considers:
        - Recent success/failure ratio
        - Response time trends
        - Consecutive failures (heavy penalty)
        - Recovery momentum (bonus)
        """
        # Base decay
        self._health_score *= self.config.LEARNING_DECAY_FACTOR

        if success:
            # Success bonus
            self._health_score += 10

            # Fast response bonus
            if response_time and response_time < 500:  # < 500ms
                self._health_score += 5
            elif response_time and response_time > 2000:  # > 2s
                self._health_score -= 5

            # Consecutive success bonus
            if self.metrics.consecutive_successes > 3:
                self._health_score += min(self.metrics.consecutive_successes, 10)
        else:
            # Failure penalty (heavier than success bonus)
            self._health_score -= 15

            # Consecutive failure exponential penalty
            if self.metrics.consecutive_failures > 1:
                penalty = min(self.metrics.consecutive_failures**1.5, 30)
                self._health_score -= penalty

        # Clamp to valid range
        self._health_score = max(0.0, min(100.0, self._health_score))

    async def _adjust_threshold(self) -> None:
        """
        Adaptively adjust failure threshold based on observed patterns.

        ALGORITHM:
        1. Analyze recent failure pattern
        2. If failures are bursty (clustered), increase threshold
        3. If failures are sporadic, decrease threshold
        4. Consider overall system health
        5. Stay within configured bounds
        """
        if len(self._failure_history) < 20:  # Need sufficient data
            return

        recent = self._failure_history[-50:]  # Last 50 events
        failures = sum(1 for _, success in recent if not success)
        failure_rate = failures / len(recent)

        old_threshold = self.failure_threshold

        # Burst detection: are failures clustered?
        if failure_rate > 0.6:  # High failure rate
            # Increase threshold to be more tolerant
            new_threshold = min(
                self.failure_threshold + 2, self.config.CIRCUIT_BREAKER_MAX_THRESHOLD
            )
        elif failure_rate < 0.1 and len(recent) > 30:  # Very reliable
            # Decrease threshold for faster failure detection
            new_threshold = max(
                self.failure_threshold - 1, self.config.CIRCUIT_BREAKER_MIN_THRESHOLD
            )
        else:
            # Maintain current threshold
            new_threshold = self.failure_threshold

        if new_threshold != old_threshold:
            self.failure_threshold = new_threshold
            self.metrics.adaptive_threshold_history.append(new_threshold)
            logger.info(
                f"Circuit '{self.name}' adaptive threshold adjustment: "
                f"{old_threshold} -> {new_threshold} (failure_rate={failure_rate:.1%})"
            )

    def force_close(self) -> None:
        """Force circuit to closed state (admin operation)."""
        self._transition_to(AdaptiveCircuitBreakerState.FORCE_CLOSED)
        logger.warning(f"Circuit '{self.name}' force closed by operator")

    def force_open(self) -> None:
        """Force circuit to open state (maintenance)."""
        self._transition_to(AdaptiveCircuitBreakerState.OPEN)
        logger.warning(f"Circuit '{self.name}' force opened by operator")

    def isolate(self) -> None:
        """Isolate circuit for investigation."""
        self._transition_to(AdaptiveCircuitBreakerState.ISOLATED)
        logger.warning(f"Circuit '{self.name}' isolated for investigation")

    def reset(self) -> None:
        """Reset circuit to initial state."""
        self._transition_to(AdaptiveCircuitBreakerState.CLOSED)
        self.metrics = BreakerMetrics()
        self._health_score = 100.0
        self._failure_history.clear()
        logger.info(f"Circuit '{self.name}' reset to initial state")

    def get_status(self) -> dict[str, Any]:
        """Get comprehensive circuit status."""
        uptime = time.monotonic() - self._state_entry_time

        return {
            "name": self.name,
            "state": self.state.value,
            "health_score": round(self._health_score, 2),
            "is_available": self.is_available,
            "current_threshold": self.failure_threshold,
            "recovery_timeout": self.recovery_timeout,
            "time_in_current_state_s": round(uptime, 2),
            "metrics": {
                "total_requests": self.metrics.total_requests,
                "successful_requests": self.metrics.successful_requests,
                "failed_requests": self.metrics.failed_requests,
                "rejected_requests": self.metrics.rejected_requests,
                "consecutive_failures": self.metrics.consecutive_failures,
                "consecutive_successes": self.metrics.consecutive_successes,
                "failure_rate": round(
                    self.metrics.failed_requests / max(self.metrics.total_requests, 1), 4
                ),
                "state_changes": self.metrics.state_changes,
            },
            "adaptive": {
                "enabled": self._adaptive_enabled,
                "threshold_adjustments": len(self.metrics.adaptive_threshold_history),
                "recent_threshold": self.metrics.adaptive_threshold_history[-5:]
                if self.metrics.adaptive_threshold_history
                else [],
            },
        }


# Need to define CircuitBreakerOpenError here for compatibility
class CircuitBreakerOpenError(RuntimeError):
    """Raised when adaptive circuit breaker rejects request."""

    def __init__(self, name: str, state: AdaptiveCircuitBreakerState):
        self.name = name
        self.state = state
        super().__init__(f"Adaptive circuit breaker '{name}' is {state.value}. Request rejected.")
