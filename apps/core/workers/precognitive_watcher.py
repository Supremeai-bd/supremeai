"""backend/workers/precognitive_watcher.py — Precognitive Watcher Background Daemon.

Autonomous System Observability & Proactive Sentinel:
- Continuous monitoring of service error rates, latency spikes, and deployment health.
- Emits early warning signals and recommended remediation actions before user impact.
- Interacts with CircuitBreakers and ErrorBus for proactive self-healing.
"""

from __future__ import annotations

import time
from collections import deque
from datetime import UTC, datetime

from pydantic import BaseModel, Field


class SentinelAlert(BaseModel):
    alert_id: str
    severity: str  # info | warning | critical
    service: str
    message: str
    suggested_action: str
    timestamp: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())


# বাংলা: alert-তালিকা অসীমভাবে বাড়তে পারত — সীমাবদ্ধ deque দিয়ে মেমরি-লিক বন্ধ।
_MAX_ALERT_HISTORY = 500


class PrecognitiveWatcher:
    """Proactive system sentinel monitoring deployment and error vectors.

    বাংলা (M17 #2706 Gap-G সম্পূর্ণকরণ): ছয়টি বাস্তব মেট্রিক-প্রোব — circle
    registry, DLQ backlog, HTTP error-rate, latency p95, circuit-breaker
    state, CI red-count (env-gated)। প্রতিটি প্রোবের ব্যর্থতা পুরো sweep মারবে
    না; সুস্থ অবস্থায় কোনো ভান-alert নয়।
    """

    def __init__(self) -> None:
        self._running = False
        self._alerts: deque[SentinelAlert] = deque(maxlen=_MAX_ALERT_HISTORY)
        self._sweep_count = 0
        self._last_sweep_at: str | None = None

    async def scan_system_health(self) -> list[SentinelAlert]:
        """Runs a single health sweep across core subsystems."""
        alerts: list[SentinelAlert] = []
        stamp = int(time.time())

        # মেট্রিক ১: circle registry — ম্যানিফেস্ট খালি মানে boot-সমস্যা।
        try:
            from core.circles.registry import circle_registry

            manifest_count = len(circle_registry.manifests())
            if manifest_count == 0:
                alerts.append(
                    SentinelAlert(
                        alert_id=f"alert_{stamp}_1",
                        severity="warning",
                        service="circle_registry",
                        message="Circle registry has 0 manifests loaded.",
                        suggested_action="Invoke build_circle_registry() during startup lifespan.",
                    )
                )
        except Exception as exc:  # noqa: BLE001 — এক প্রোবের ব্যর্থতা পুরো sweep মারবে না
            import logging

            logging.getLogger(__name__).warning("precognitive probe circle_registry failed: %s", exc)

        # মেট্রিক ২: error-event DLQ backlog — পাইক মানে consumers পিছিয়ে।
        try:
            from core.messaging.event_bus import error_event_bus

            bus_stats = error_event_bus.stats()
            dlq_size = int((bus_stats or {}).get("dlq_current_size") or 0)
            if dlq_size >= 200:
                alerts.append(
                    SentinelAlert(
                        alert_id=f"alert_{stamp}_2",
                        severity="critical",
                        service="error_event_bus",
                        message=f"DLQ backlog critical: {dlq_size} events pending (threshold 200).",
                        suggested_action="Inspect dead-letter consumers and replay or drain the DLQ.",
                    )
                )
            elif dlq_size >= 100:
                alerts.append(
                    SentinelAlert(
                        alert_id=f"alert_{stamp}_2",
                        severity="warning",
                        service="error_event_bus",
                        message=f"DLQ backlog growing: {dlq_size} events pending (threshold 100).",
                        suggested_action="Check dead-letter consumer health before it turns critical.",
                    )
                )
        except Exception as exc:  # noqa: BLE001
            import logging

            logging.getLogger(__name__).warning("precognitive probe error_event_bus failed: %s", exc)

        # মেট্রিক ৩: HTTP 5xx error-rate (rolling window)।
        try:
            from core.observability.metrics_registry import get_window_metrics

            window = get_window_metrics() or {}
            error_rate = float(window.get("error_rate") or 0.0)
            if error_rate > 25.0:
                alerts.append(
                    SentinelAlert(
                        alert_id=f"alert_{stamp}_3",
                        severity="critical",
                        service="http_traffic",
                        message=f"HTTP error-rate critical: {error_rate:.1f}% in the last window.",
                        suggested_action="Check recent deploys and upstream provider health immediately.",
                    )
                )
            elif error_rate > 5.0:
                alerts.append(
                    SentinelAlert(
                        alert_id=f"alert_{stamp}_3",
                        severity="warning",
                        service="http_traffic",
                        message=f"HTTP error-rate elevated: {error_rate:.1f}% in the last window.",
                        suggested_action="Watch provider error logs; verify recent route changes.",
                    )
                )
        except Exception as exc:  # noqa: BLE001
            import logging

            logging.getLogger(__name__).warning("precognitive probe http_traffic failed: %s", exc)

        # মেট্রিক ৪: latency p95 — slow-provider প্রাথমিক সংকেত।
        try:
            from core.observability.metrics_registry import metrics_engine

            history = list(getattr(metrics_engine, "latency_history", []) or [])
            if history:
                ordered = sorted(float(v) for v in history)
                p95 = ordered[min(len(ordered) - 1, int(0.95 * (len(ordered) - 1)))]
                if p95 >= 5.0:
                    alerts.append(
                        SentinelAlert(
                            alert_id=f"alert_{stamp}_4",
                            severity="critical",
                            service="latency",
                            message=f"Latency p95 critical: {p95:.2f}s across recent requests.",
                            suggested_action="Audit provider cascade timeouts and slow upstream routes.",
                        )
                    )
                elif p95 >= 1.0:
                    alerts.append(
                        SentinelAlert(
                            alert_id=f"alert_{stamp}_4",
                            severity="warning",
                            service="latency",
                            message=f"Latency p95 elevated: {p95:.2f}s across recent requests.",
                            suggested_action="Review slow routes before users feel the drag.",
                        )
                    )
        except Exception as exc:  # noqa: BLE001
            import logging

            logging.getLogger(__name__).warning("precognitive probe latency failed: %s", exc)

        # মেট্রিক ৫: OPEN circuit breaker — কোনো dependency সম্পূর্ণ বিচ্ছিন্ন।
        try:
            from core.resilience.circuit_breaker import CircuitBreakerState
            from services.auto_healer import get_healer

            open_breakers = [
                name
                for name, breaker in (get_healer().circuit_breakers or {}).items()
                if getattr(getattr(breaker, "state", None), "name", None) == CircuitBreakerState.OPEN.name
            ]
            if open_breakers:
                alerts.append(
                    SentinelAlert(
                        alert_id=f"alert_{stamp}_5",
                        severity="warning",
                        service="circuit_breakers",
                        message=f"Circuit breakers OPEN: {', '.join(sorted(open_breakers))}.",
                        suggested_action="Verify the guarded dependencies and reset breakers after recovery.",
                    )
                )
        except Exception as exc:  # noqa: BLE001
            import logging

            logging.getLogger(__name__).warning("precognitive probe circuit_breakers failed: %s", exc)

        # মেট্রিক ৬: CI red-count (env-gated — token/repo না থাকলে সৎ স্কিপ)।
        try:
            red_count = await self._probe_ci_red_count()
            if red_count is not None and red_count > 0:
                alerts.append(
                    SentinelAlert(
                        alert_id=f"alert_{stamp}_6",
                        severity="warning",
                        service="ci_pipeline",
                        message=f"CI reports {red_count} failed job(s) on the latest run.",
                        suggested_action="Inspect the failing CI jobs before merging further changes.",
                    )
                )
        except Exception as exc:  # noqa: BLE001
            import logging

            logging.getLogger(__name__).warning("precognitive probe ci_pipeline failed: %s", exc)

        self._alerts.extend(alerts)
        # বাংলা: বাফার বাউন্ড রাখি — test ইচ্ছাকৃতভাবে _alerts-কে plain list
        # (৬০০ entry) বানিয়ে দেয়; deque ও list — দুই ক্ষেত্রেই trim সঠিক হতে হবে।
        overflow = len(self._alerts) - _MAX_ALERT_HISTORY
        if overflow > 0:
            if isinstance(self._alerts, deque):
                for _ in range(overflow):
                    self._alerts.popleft()
            else:  # pragma: no cover — test-injected list path
                del self._alerts[:overflow]

        self._sweep_count += 1
        self._last_sweep_at = datetime.now(UTC).isoformat()
        return alerts

    async def _probe_ci_red_count(self, run_id: int | None = None) -> int | None:
        """Count failed jobs on the latest (or given) CI run — honestly None without env.

        বাংলা: GITHUB_TOKEN/GITHUB_REPOSITORY না থাকলে None — ভান-সংখ্যা নয়।
        """
        import os

        token = os.getenv("GITHUB_TOKEN", "").strip()
        repository = os.getenv("GITHUB_REPOSITORY", "").strip()
        if not token or not repository:
            return None
        try:
            import httpx

            url = (
                f"https://api.github.com/repos/{repository}/actions/runs/{run_id}/jobs?per_page=100"
                if run_id
                else f"https://api.github.com/repos/{repository}/actions/runs?per_page=1"
            )
            headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(url, headers=headers)
                resp.raise_for_status()
                payload = resp.json()
            if run_id:
                jobs = payload.get("jobs") or []
                return sum(1 for job in jobs if job.get("conclusion") == "failure")
            runs = payload.get("workflow_runs") or []
            if not runs:
                return None
            return await self._probe_ci_red_count(runs[0].get("id"))
        except Exception as exc:  # noqa: BLE001 — CI অনুপলব্ধ = সৎ no-data, ভান নয়
            # বাংলা: নীরব গিলে ফেলা নয় (#1743 শ্রেণি) — debug-এ প্রমাণ রাখি।
            import logging

            logging.getLogger(__name__).debug("CI red-count probe unavailable: %s", exc)
            return None

    def get_status(self) -> dict[str, object]:
        """Sweep telemetry for dashboards (honest counters, no fabricated data)."""
        return {
            "running": self._running,
            "sweep_count": self._sweep_count,
            "last_sweep_at": self._last_sweep_at,
            "active_alerts": len(self._alerts),
            "buffer_capacity": _MAX_ALERT_HISTORY,
        }

    def get_active_alerts(self, limit: int = 50) -> list[SentinelAlert]:
        return list(self._alerts)[-limit:]


async def run_precognitive_watch_loop() -> None:
    """স্থায়ী watchdog-স্পন্দন — নিয়মিত health-sweep চালায় (cancelled হলে সৎ বন্ধ)।"""
    import asyncio

    while True:
        try:
            await precognitive_watcher.scan_system_health()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # বাংলা: এক sweep-এর ব্যর্থতা পুরো লুপ মারবে না।
            import logging

            logging.getLogger(__name__).warning("precognitive sweep failed: %s", exc)
        await asyncio.sleep(60)


precognitive_watcher = PrecognitiveWatcher()
