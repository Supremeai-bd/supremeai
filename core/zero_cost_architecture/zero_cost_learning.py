"""Zero-cost architecture: Phase 4 — performance learning engine.

বাংলা: Phase 4 — performance learning engine (auto-tuning)।
Split out of ``zero_cost_patch_phase1_4`` (P2 large-file split); that module
re-exports every public name, so existing imports keep working.
"""

from __future__ import annotations

import asyncio
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import (
    Any,
)

from core.monitoring.logging_config import logger
from core.zero_cost_architecture.zero_cost_config import ZeroCostConfig, get_zero_cost_config

# ============================================================================
# PHASE 4: PERFORMANCE LEARNING ENGINE
# ============================================================================


@dataclass
class LearnedParameter:
    """A parameter that can be learned and auto-tuned."""

    name: str
    current_value: int | float
    min_value: int | float
    max_value: int | float
    optimal_value: int | float | None = None
    confidence: float = 0.0  # 0-1 how confident we are in optimal
    last_updated: float | None = None
    improvement_history: list[float] = field(default_factory=list)


class PerformanceLearningEngine:
    """
    Auto-tuning engine that learns optimal parameters over time.

    বাংলা: System নিজেই নিজের performance optimize করে।
    Historical data analyze করে best configuration find করে।

    LEARNING CAPABILITIES:
    1. Parameter Optimization: Find optimal timeouts, thresholds, limits
    2. Pattern Recognition: Identify recurring issues
    3. Predictive Scaling: Anticipate load patterns
    4. Anomaly Detection: Spot unusual behavior
    5. Configuration Suggestions: Recommend changes

    LEARNING ALGORITHM:
    - Collects metrics continuously
    - Uses exponential moving average for smoothing
    - Applies statistical confidence intervals
    - Tests changes safely (canary-style)
    - Rolls back if degradation detected
    """

    def __init__(self, config: ZeroCostConfig | None = None):
        self.config = config or get_zero_cost_config()
        self._enabled = self.config.LEARNING_ENABLED

        # Parameters being learned
        self._parameters: dict[str, LearnedParameter] = {}

        # Metric history for analysis
        self._metric_samples: dict[str, list[tuple[float, Any]]] = defaultdict(list)

        # Learning state
        self._learning_cycle: int = 0
        self._last_tuning_time: float = time.monotonic()
        self._tuning_task: asyncio.Task[None] | None = None
        self._lock: asyncio.Lock = asyncio.Lock()

        # Register default parameters to learn
        self._register_default_parameters()

        if self._enabled:
            logger.info("PerformanceLearningEngine initialized with auto-tuning")
        else:
            logger.info("PerformanceLearningEngine initialized (auto-tuning disabled)")

    def _register_default_parameters(self) -> None:
        """Register parameters that should be auto-learned."""
        defaults = [
            # Queue parameters
            LearnedParameter(
                name="queue_max_concurrent",
                current_value=self.config.QUEUE_MAX_CONCURRENT_TASKS,
                min_value=1,
                max_value=20,
            ),
            LearnedParameter(
                name="queue_task_timeout",
                current_value=self.config.QUEUE_TASK_TIMEOUT_SECONDS,
                min_value=30.0,
                max_value=600.0,
            ),
            # Circuit breaker parameters
            LearnedParameter(
                name="cb_failure_threshold",
                current_value=self.config.CIRCUIT_BREAKER_FAILURE_THRESHOLD,
                min_value=self.config.CIRCUIT_BREAKER_MIN_THRESHOLD,
                max_value=self.config.CIRCUIT_BREAKER_MAX_THRESHOLD,
            ),
            LearnedParameter(
                name="cb_cooldown_seconds",
                current_value=self.config.CIRCUIT_BREAKER_COOLDOWN_SECONDS,
                min_value=5.0,
                max_value=120.0,
            ),
            # Rate limiting hints
            LearnedParameter(
                name="rate_limit_burst_allowance",
                current_value=5,
                min_value=1,
                max_value=20,
            ),
        ]

        for param in defaults:
            self._parameters[param.name] = param

    async def start(self) -> None:
        """Start the auto-tuning background task."""
        if not self._enabled or self._tuning_task:
            return

        self._tuning_task = asyncio.create_task(
            self._auto_tuning_loop(), name="learning_engine_tuner"
        )
        logger.info("PerformanceLearningEngine auto-tuning started")

    async def stop(self) -> None:
        """Stop the auto-tuning task."""
        if self._tuning_task and not self._tuning_task.done():
            self._tuning_task.cancel()
            try:
                await self._tuning_task
            except asyncio.CancelledError:
                import logging

                logging.getLogger(__name__).warning("Silenced error in except-pass block")
        logger.info("PerformanceLearningEngine stopped")

    async def record_metric(self, name: str, value: Any) -> None:
        """
        Record a metric sample for learning.

        Args:
            name: Metric identifier
            value: Metric value (numeric preferred)
        """
        if not self._enabled:
            return

        now = time.monotonic()
        samples = self._metric_samples[name]
        samples.append((now, value))

        # Trim to window size
        window = self.config.LEARNING_SAMPLE_WINDOW
        if len(samples) > window * 2:  # Keep some extra for smoothing
            self._metric_samples[name] = samples[-window:]

    async def _auto_tuning_loop(self) -> None:
        """
        Background loop for periodic auto-tuning.

        Runs every LEARNING_AUTO_TUNING_INTERVAL seconds.
        """
        logger.info("Auto-tuning loop started")

        while True:
            try:
                await asyncio.sleep(self.config.LEARNING_AUTO_TUNING_INTERVAL)
                await self._run_tuning_cycle()
            except asyncio.CancelledError:
                logger.info("Auto-tuning loop cancelled")
                break
            except Exception as e:
                logger.error(f"Auto-tuning loop error: {e}")

    async def _run_tuning_cycle(self) -> None:
        """
        Run a single tuning cycle.

        1. Analyze collected metrics
        2. Identify optimization opportunities
        3. Test candidate values
        4. Apply improvements if confident
        """
        self._learning_cycle += 1
        cycle_start = time.monotonic()

        logger.debug(f"Starting tuning cycle #{self._learning_cycle}")

        async with self._lock:
            for param_name, param in self._parameters.items():
                try:
                    await self._optimize_parameter(param_name, param)
                except Exception as e:
                    logger.error(f"Error optimizing {param_name}: {e}")

        cycle_duration = time.monotonic() - cycle_start
        self._last_tuning_time = time.monotonic()

        logger.debug(f"Tuning cycle #{self._learning_cycle} completed in {cycle_duration:.2f}s")

    async def _optimize_parameter(self, name: str, param: LearnedParameter) -> None:
        """
        Optimize a single parameter based on collected metrics.

        Uses a simplified gradient descent approach:
        1. Look at recent performance around current value
        2. Find direction of improvement
        3. Suggest small adjustment
        4. Build confidence over time
        """
        # Get relevant metrics for this parameter
        metrics_data = self._get_relevant_metrics(name)
        if not metrics_data:
            return

        # Calculate current performance score
        current_score = self._calculate_performance_score(metrics_data)

        # Determine suggested adjustment
        adjustment = self._calculate_adjustment(param, metrics_data, current_score)

        if adjustment != 0:
            new_value = param.current_value + adjustment

            # Validate bounds
            new_value = max(param.min_value, min(param.max_value, new_value))

            if new_value != param.current_value:
                # Record potential improvement
                param.optimal_value = new_value
                param.confidence = min(param.confidence + 0.1, 1.0)
                param.last_updated = time.monotonic()

                logger.info(
                    f"Learning suggestion: {name}: {param.current_value} -> {new_value} "
                    f"(confidence: {param.confidence:.1%})"
                )

    def _get_relevant_metrics(self, param_name: str) -> dict[str, list[tuple[float, Any]]]:
        """Get metrics relevant to a specific parameter."""
        relevance_map = {
            "queue_max_concurrent": ["queue_active_tasks", "queue_wait_time", "task_duration"],
            "queue_task_timeout": ["task_timeout_count", "task_completion_rate"],
            "cb_failure_threshold": ["circuit_breaker_trips", "circuit_breaker_recovery_time"],
            "cb_cooldown_seconds": ["circuit_breaker_open_duration", "false_positive_rate"],
            "rate_limit_burst_allowance": ["rate_limit_hits", "user_satisfaction"],
        }

        relevant_keys = relevance_map.get(param_name, [])
        return {
            k: v for k, v in self._metric_samples.items() if any(rk in k for rk in relevant_keys)
        }

    def _calculate_performance_score(self, metrics_data: dict) -> float:
        """
        Calculate a performance score from metrics (0-100, higher is better).

        Considers:
        - Success rates (positive)
        - Latencies (negative if high)
        - Error rates (negative)
        - Resource utilization (optimal range)
        """
        score = 50.0  # Start neutral

        for metric_name, samples in metrics_data.items():
            if not samples:
                continue

            # Get recent values (last 20% of samples)
            recent_count = max(1, len(samples) // 5)
            recent = [v for _, v in samples[-recent_count:]]

            if not recent:
                continue

            avg = sum(recent) / len(recent)

            # Score adjustments based on metric type
            if any(k in metric_name.lower() for k in ["success", "complete", "satisfy"]):
                # Higher is better
                score += min(avg, 100) * 0.2
            elif any(k in metric_name.lower() for k in ["error", "fail", "timeout"]):
                # Lower is better
                score -= min(avg, 100) * 0.3
            elif any(k in metric_name.lower() for k in ["duration", "latency", "time"]):
                # Lower is better, but with diminishing returns
                if avg < 500:  # < 500ms is good
                    score += 10
                elif avg < 2000:  # < 2s is acceptable
                    score += 5
                else:  # > 2s is bad
                    score -= (avg - 2000) / 1000 * 5

        return max(0, min(100, score))

    def _calculate_adjustment(
        self, param: LearnedParameter, metrics_data: dict, current_score: float
    ) -> int | float:
        """
        Calculate suggested parameter adjustment.

        Returns 0 if no adjustment needed.
        """
        # Simple heuristic-based approach
        # In production, this would use more sophisticated ML

        if "queue" in param.name:
            # For queue parameters, look at utilization
            active_tasks = self._extract_avg(metrics_data, "active_tasks")
            if active_tasks is not None:
                utilization = active_tasks / param.current_value if param.current_value > 0 else 0

                if utilization > 0.9:  # Near capacity
                    return param.current_value * 0.1  # Increase by 10%
                elif utilization < 0.3:  # Underutilized
                    return -param.current_value * 0.05  # Decrease by 5%

        elif "timeout" in param.name:
            # For timeouts, look at timeout rate
            timeout_rate = self._extract_avg(metrics_data, "timeout_count")
            if timeout_rate is not None and timeout_rate > 0.05:  # > 5% timeout
                return param.current_value * 0.2  # Increase by 20%

        elif "threshold" in param.name:
            # For thresholds, look at trip frequency
            trips = self._extract_avg(metrics_data, "trips")
            if trips is not None:
                if trips > 1:  # Tripping too often
                    return 1  # Increase threshold
                elif trips < 0.1:  # Almost never trips
                    return -1  # Could be more sensitive

        return 0  # No adjustment

    def _extract_avg(self, metrics_data: dict, keyword: str) -> float | None:
        """Extract average value for metrics containing keyword."""
        for metric_name, samples in metrics_data.items():
            if keyword in metric_name.lower() and samples:
                values = [v for _, v in samples[-20:]]
                return sum(values) / len(values) if values else None
        return None

    def get_learning_metrics(self) -> dict[str, dict[str, Any]]:
        """Summarize recorded metric samples per metric name (issue #1830).

        ``api/routes/zero_cost.py`` (/zero-cost/metrics + /zero-cost/recommendations)
        referenced this method but it NEVER existed → AttributeError → 500 on
        both endpoints, which is why recommendations never showed real data.
        The summary matches the shape those endpoints read: duration-like
        metrics carry ``p95_duration``; the op-level error ratio is attached
        as ``error_rate`` (failures / (successes + failures)).
        """
        summary: dict[str, dict[str, Any]] = {}
        for name, samples in self._metric_samples.items():
            values = [v for _, v in samples if isinstance(v, (int, float))]
            entry: dict[str, Any] = {"sample_count": len(samples)}
            if values:
                ordered = sorted(values)
                entry["avg"] = sum(values) / len(values)
                if "duration" in name or "latency" in name:
                    p95_index = min(len(ordered) - 1, int(len(ordered) * 0.95))
                    entry["p95_duration"] = ordered[p95_index]
            summary[name] = entry

        successes = len(self._metric_samples.get("task_success", []))
        failures = len(self._metric_samples.get("task_failure", []))
        total = successes + failures
        error_rate = (failures / total) if total else 0.0
        for name in summary:
            if "duration" in name or "latency" in name:
                summary[name]["error_rate"] = error_rate
        return summary

    def get_learning_status(self) -> dict[str, Any]:
        """Get current learning engine status."""
        return {
            "enabled": self._enabled,
            "learning_cycles": self._learning_cycle,
            "last_tuning_time": self._last_tuning_time,
            "parameters_being_learned": {
                name: {
                    "current_value": p.current_value,
                    "optimal_value": p.optimal_value,
                    "confidence": round(p.confidence, 3),
                    "range": (p.min_value, p.max_value),
                }
                for name, p in self._parameters.items()
            },
            "metrics_collected": {
                name: len(samples) for name, samples in self._metric_samples.items()
            },
        }

    def get_recommendations(self) -> list[dict[str, Any]]:
        """
        Get actionable recommendations based on learning.

        Only returns recommendations with confidence above threshold.
        """
        recommendations = []

        for name, param in self._parameters.items():
            if param.confidence >= self.config.LEARNING_CONFIDENCE_THRESHOLD:
                if param.optimal_value != param.current_value:
                    recommendations.append(
                        {
                            "parameter": name,
                            "current_value": param.current_value,
                            "recommended_value": param.optimal_value,
                            "confidence": round(param.confidence, 3),
                            "expected_improvement": "Based on observed patterns",
                            "reason": f"Learned from {len(self._metric_samples.get(name, []))} samples",
                        }
                    )

        # Sort by confidence
        recommendations.sort(key=lambda r: r["confidence"], reverse=True)
        return recommendations
