"""core/agent_supervisor.py — Centralized Agent Supervisor for SupremeAI 2.0.

বাংলা মন্তব্য: এই মডিউলটি সব background agent-এর lifecycle, health monitoring,
এবং auto-restart ব্যবস্থাপনা করে। আগে প্রতিটি agent নিজস্ব lifecycle ম্যানেজ করত,
যার ফলে agent crash করলে কেউ restart দিত না এবং shutdown-এ task leak হতো।

Key Components:
- `AgentSupervisor`: Centralized registry for all background agents with health monitoring,
  auto-restart on failure, and graceful shutdown with configurable timeout.
- `AgentHealth`: Data class tracking each agent's health status, restart count, and last error.

Usage:
    supervisor = AgentSupervisor()
    await supervisor.start_agent("sentinel", sentinel.run_periodic_loop(), health_check_interval=60)
    await supervisor.shutdown_all(timeout=30)
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any

from core.bg_tasks import spawn
from core.errors.error_bus import with_error_bus
from core.mcp_runtime.mcp_client import control_tower
from core.messaging.event_bus import ErrorContext, ErrorEvent, error_event_bus
from core.monitoring.logging_config import logger


#: বাংলা: heartbeat ticker প্রতি renewal-এ lease এগিয়ে দেয়; lease_expires_at
#: পেরিয়ে গিয়েও heartbeat stale থাকলে monitor runaway task reap (cancel) করে।
#: ২০২৬-১২-২৯ audit Cat16 P2 — আগে supervisor-এ lease pattern-ই ছিল না।
DEFAULT_LEASE_SECONDS = 120.0


@dataclass
class AgentHealth:
    """Health status for a single agent."""

    status: str = "initializing"  # initializing | running | failed | stopped
    started_at: float = 0.0
    last_heartbeat: float = 0.0
    lease_expires_at: float = 0.0
    restart_count: int = 0
    last_error: str | None = None
    consecutive_failures: int = 0


class AgentSupervisor:
    """
    Centralized supervisor for all background agents.

    বাংলা মন্তব্য: এই supervisor সব agent-কে রেজিস্টার করে, তাদের health মনিটর করে,
    এবং কোনো agent crash করলে auto-restart করে। shutdown-এ সব agent-কে gracefulভাবে
    stop করে এবং timeout handle করে।

    Features:
    - Auto-restart with exponential backoff (1s → 2s → 4s → 8s → max 30s)
    - Health monitoring with heartbeat tracking
    - Graceful shutdown with configurable timeout
    - Failure metrics and event bus integration
    - Dead agent detection (no heartbeat within threshold)
    """

    def __init__(self) -> None:
        self._agents: dict[str, asyncio.Task] = {}
        self._health: dict[str, AgentHealth] = {}
        self._restart_events: dict[str, asyncio.Event] = {}
        self._shutdown_event = asyncio.Event()
        self._monitor_task: asyncio.Task | None = None
        self._lock = asyncio.Lock()

    # ── Public API ──────────────────────────────────────────────────────────────

    async def start_agent(
        self,
        name: str,
        coro_factory: Callable[[], Coroutine[Any, Any, None]],
        health_check_interval: int = 60,
        max_restarts: int = 10,
        restart_delay: float = 1.0,
    ) -> None:
        """Register and start an agent with health monitoring.

        Args:
            name: Unique agent name (e.g., "sentinel", "auto-healer")
            coro_factory: Async callable that returns the agent's main coroutine.
                         Must be a factory so we can re-create it on restart.
            health_check_interval: How often (seconds) the monitor checks this agent.
            max_restarts: Maximum consecutive restarts before giving up.
            restart_delay: Initial delay before restart (doubles on each failure).
        """
        if name in self._agents and not self._agents[name].done():
            logger.warning(f"Agent '{name}' is already running. Skipping duplicate start.")
            return

        self._health[name] = AgentHealth(
            status="initializing",
            started_at=time.time(),
        )
        self._restart_events[name] = asyncio.Event()

        task = asyncio.create_task(
            self._run_with_monitoring(name, coro_factory, max_restarts, restart_delay),
            name=f"agent-{name}",
        )
        self._agents[name] = task
        logger.info(f"✅ Agent '{name}' registered and started.")

    async def stop_agent(self, name: str, timeout: float = 10.0) -> None:
        """Gracefully stop a single agent."""
        task = self._agents.get(name)
        if not task or task.done():
            return

        health = self._health.get(name)
        if health:
            health.status = "stopped"

        task.cancel()
        try:
            await asyncio.wait_for(task, timeout=timeout)
            logger.info(f"✅ Agent '{name}' stopped gracefully.")
        except TimeoutError:
            logger.warning(f"⚠️ Agent '{name}' did not stop within {timeout}s timeout.")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            import logging

            logging.getLogger(__name__).exception(f"Silenced error: {e}")

    async def shutdown_all(self, timeout: int = 30) -> None:
        """Gracefully shut down all agents with a global timeout.

        বাংলা মন্তব্য: সব agent-কে cancel() পাঠায় এবং gather() দিয়ে wait করে।
        Timeout হলে বাকি agent-দের force-cancel করে।
        """
        self._shutdown_event.set()

        # Cancel monitor task first
        if self._monitor_task and not self._monitor_task.done():
            self._monitor_task.cancel()
            try:
                await self._monitor_task
            except asyncio.CancelledError:
                logger.debug("Monitor task gracefully cancelled.")
            except Exception as e:
                import logging

                logging.getLogger(__name__).exception(f"Silenced error: {e}")

        if not self._agents:
            logger.info("No agents to shut down.")
            return

        # Signal all agents to stop
        for name in self._health:
            self._health[name].status = "stopped"

        # Cancel all agent tasks
        for _name, task in self._agents.items():
            if not task.done():
                task.cancel()

        # Wait for all tasks with timeout
        if self._agents:
            try:
                await asyncio.wait_for(
                    asyncio.gather(*self._agents.values(), return_exceptions=True),
                    timeout=timeout,
                )
                logger.info(f"✅ All {len(self._agents)} agents shut down gracefully.")
            except TimeoutError:
                logger.warning(
                    f"⚠️ Agent shutdown timed out after {timeout}s. "
                    f"Remaining: {sum(1 for t in self._agents.values() if not t.done())} agents."
                )
            except asyncio.CancelledError:
                logger.warning("⚠️ Agent shutdown was cancelled.")
            except Exception as e:
                import logging

                logging.getLogger(__name__).exception(f"Silenced error: {e}")

        self._agents.clear()
        self._health.clear()

    def get_health(self, name: str | None = None) -> dict[str, Any]:
        """Get health status for all agents or a specific agent."""
        if name:
            h = self._health.get(name)
            if not h:
                return {"error": f"Agent '{name}' not found"}
            return {
                "name": name,
                "status": h.status,
                "uptime": time.time() - h.started_at if h.started_at else 0,
                "restart_count": h.restart_count,
                "last_error": h.last_error,
                "consecutive_failures": h.consecutive_failures,
            }

        return {
            name: {
                "status": h.status,
                "uptime": time.time() - h.started_at if h.started_at else 0,
                "restart_count": h.restart_count,
                "last_error": h.last_error,
                "consecutive_failures": h.consecutive_failures,
            }
            for name, h in self._health.items()
        }

    def is_agent_running(self, name: str) -> bool:
        """Check if a specific agent is currently running."""
        task = self._agents.get(name)
        return task is not None and not task.done()

    async def wait_for_agent(self, name: str, timeout: float = 30.0) -> bool:
        """Wait for an agent to be running (useful for startup coordination)."""
        event = self._restart_events.get(name)
        if not event:
            return False
        try:
            await asyncio.wait_for(event.wait(), timeout=timeout)
            return True
        except TimeoutError:
            return False

    # ── Internal Monitoring ─────────────────────────────────────────────────────

    @with_error_bus("_run_with_monitoring")
    async def _run_with_monitoring(
        self,
        name: str,
        coro_factory: Callable[[], Coroutine[Any, Any, None]],
        max_restarts: int,
        restart_delay: float,
    ) -> None:
        """Run agent with auto-restart on failure.

        বাংলা মন্তব্য: agent crash করলে exponential backoff দিয়ে auto-restart করে।
        পর পর max_restarts বার fail করলে agent-কে permanently stop করা হয়।
        """
        health = self._health[name]
        restart_count = 0

        while not self._shutdown_event.is_set():
            heartbeat_ticker: asyncio.Task | None = None
            try:
                health.status = "running"
                health.last_heartbeat = time.time()
                health.lease_expires_at = time.time() + DEFAULT_LEASE_SECONDS
                self._restart_events[name].set()

                # বাংলা মন্তব্য: আগে last_heartbeat শুধু agent শুরু হওয়ার সময় একবার সেট হতো,
                # চলাকালীন কখনো আপডেট হতো না। ফলে ৯০ সেকেন্ড পরই সুস্থ agent-ও
                # "no heartbeat" ওয়ার্নিং দিত (log noise-এর মূল কারণ)। এখন coroutine
                # চলাকালীন একটি ব্যাকগ্রাউন্ড ticker নিয়মিত heartbeat রিফ্রেশ করবে —
                # যতক্ষণ event loop-এ agent-এর task সচল থাকবে।
                async def _tick_heartbeat() -> None:
                    while True:
                        await asyncio.sleep(10)
                        health.last_heartbeat = time.time()
                        # Lease renewal: ticker যতক্ষণ বেঁচে আছে ততক্ষণ lease বৈধ।
                        health.lease_expires_at = time.time() + DEFAULT_LEASE_SECONDS

                heartbeat_ticker = asyncio.create_task(
                    _tick_heartbeat(), name=f"{name}-heartbeat-ticker"
                )

                # Run the agent's main coroutine
                coro = coro_factory()
                await coro

                # If coroutine completes without exception, agent stopped normally
                logger.info(f"Agent '{name}' completed normally.")
                break

            except asyncio.CancelledError:
                cause = (
                    "Uvicorn shutdown or manual cancellation"
                    if self._shutdown_event.is_set()
                    else "Task cancellation"
                )
                logger.info(f"Agent '{name}' cancelled ({cause}). Shutting down.")
                health.status = "stopped"
                break

            except Exception as exc:
                exc_type = type(exc).__name__
                if "asyncpg" in exc.__class__.__module__ or "psycopg" in exc.__class__.__module__:
                    cause = "DB dependency stall / connection error"
                elif "redis" in exc.__class__.__module__:
                    cause = "Redis dependency stall / connection error"
                else:
                    cause = "Unhandled exception / logic bug"

                restart_count += 1
                health.restart_count = restart_count
                health.consecutive_failures += 1
                health.last_error = str(exc)
                health.status = "failed"

                logger.error(
                    f"❌ Agent '{name}' failed due to {cause} [{exc_type}] (attempt #{restart_count}): {exc}"
                )

                # Emit error event
                try:
                    error_event_bus.emit(
                        ErrorEvent(
                            module="agent_supervisor",
                            error_type="AGENT_FAILED",
                            message=f"Agent '{name}' failed: {exc}",
                            severity="WARNING",
                            structured_context=ErrorContext(module="auto_fixed"),
                            context={
                                "agent": name,
                                "restart_count": restart_count,
                                "error": str(exc)[:200],
                            },
                        )
                    )
                except Exception as bus_exc:
                    logger.warning(f"Failed to emit agent restart event: {bus_exc}")

                # Check max restarts
                if restart_count >= max_restarts:
                    logger.critical(
                        f"🔥 Agent '{name}' exceeded max restarts ({max_restarts}). Giving up permanently."
                    )
                    health.status = "failed_permanent"
                    try:
                        error_event_bus.emit(
                            ErrorEvent(
                                module="agent_supervisor",
                                error_type="AGENT_PERMANENTLY_FAILED",
                                message=f"Agent '{name}' permanently failed after {max_restarts} restarts",
                                severity="CRITICAL",
                                structured_context=ErrorContext(module="auto_fixed"),
                                context={
                                    "agent": name,
                                    "max_restarts": max_restarts,
                                    "last_error": str(exc)[:200],
                                },
                            )
                        )

                        # --- SupremeAI MCP Control Tower Integration ---
                        logger.info(
                            f"Triggering MCP Control Tower health sweep due to agent '{name}' failure..."
                        )
                        try:
                            # Run in a background task so we don't block
                            async def _trigger_mcp():
                                await control_tower.connect()
                                await control_tower.call_tool("health.sweep", {"force": True})
                                await control_tower.disconnect()

                            spawn(_trigger_mcp())
                        except Exception as mcp_err:
                            logger.error(f"Failed to trigger MCP Control Tower: {mcp_err}")

                    except Exception as bus_exc:
                        logger.warning(f"Failed to emit permanent failure event: {bus_exc}")
                    break

                # Exponential backoff before restart
                delay = min(restart_delay * (2 ** (restart_count - 1)), 30.0)
                logger.info(
                    f"🔄 Restarting agent '{name}' in {delay:.1f}s "
                    f"(attempt {restart_count}/{max_restarts})..."
                )
                await asyncio.sleep(delay)

            finally:
                health.lease_expires_at = 0.0
                if heartbeat_ticker is not None and not heartbeat_ticker.done():
                    heartbeat_ticker.cancel()
                    try:
                        await heartbeat_ticker
                    except asyncio.CancelledError:
                        logger.debug("Heartbeat ticker cancelled.")
                    except Exception as e:
                        logger.error(f"Error cancelling heartbeat for agent '{name}': {e}")

        # Cleanup
        health.status = "stopped"
        logger.info(f"Agent '{name}' supervisor loop ended.")

    async def _health_monitor_loop(self, check_interval: int = 30) -> None:
        """Periodic health check for all agents.

        বাংলা মন্তব্য: প্রতি check_interval সেকেন্ডে সব agent-এর heartbeat চেক করে।
        কোনো agent dead (no heartbeat for 3x interval) হলে alert পাঠায়।
        """
        dead_threshold = check_interval * 3

        while not self._shutdown_event.is_set():
            await asyncio.sleep(check_interval)

            for name, health in list(self._health.items()):
                if health.status != "running":
                    continue

                task = self._agents.get(name)
                if task and task.done() and not task.cancelled():
                    # Task died without triggering our exception handler
                    # (e.g., if the coroutine returned normally but shouldn't have)
                    logger.warning(
                        f"⚠️ Agent '{name}' task completed unexpectedly. "
                        f"Status was '{health.status}'."
                    )
                    health.status = "failed"
                    health.last_error = "Task completed unexpectedly"

                # Check for dead agent (no heartbeat)
                if health.last_heartbeat > 0:
                    time_since_heartbeat = time.time() - health.last_heartbeat
                    is_dead = time_since_heartbeat > dead_threshold
                    # বাংলা মন্তব্য: state-change-based logging — প্রতি ৩০ সেকেন্ডে repeat করে
                    # warning না দিয়ে শুধু dead হওয়ার মুহূর্তে এবং recovery-তে log করা হয়,
                    # যা log noise কমায় (রিপোর্টের item 5)।
                    was_dead = getattr(health, "_reported_dead", False)
                    if is_dead and not was_dead:
                        logger.warning(
                            f"⚠️ Agent '{name}' has no heartbeat for "
                            f"{time_since_heartbeat:.0f}s (threshold: {dead_threshold}s)."
                        )
                        health._reported_dead = True
                    elif not is_dead and was_dead:
                        logger.info(f"✅ Agent '{name}' heartbeat recovered.")
                        health._reported_dead = False
                        health._reported_lease_expired = False
                    # Lease reap: lease মেয়াদ শেষ + heartbeat-ও stale হলে runaway
                    # task cancel করে failed mark করো (আগে শুধু log হতো, task ঝুলত)।
                    lease_expired = (
                        health.lease_expires_at > 0
                        and time.time() > health.lease_expires_at
                    )
                    if (
                        lease_expired
                        and is_dead
                        and not getattr(health, "_reported_lease_expired", False)
                    ):
                        logger.warning(
                            f"⚠️ Agent '{name}' lease expired + heartbeat stale — reaping runaway task."
                        )
                        health._reported_lease_expired = True
                        health.status = "failed"
                        health.last_error = "lease expired (heartbeat stale) — reaped by supervisor"
                        if task and not task.done():
                            task.cancel()

    async def start_monitor(self, check_interval: int = 30) -> None:
        """Start the background health monitor."""
        if self._monitor_task and not self._monitor_task.done():
            return
        self._monitor_task = asyncio.create_task(
            self._health_monitor_loop(check_interval),
            name="agent-health-monitor",
        )
        logger.info("✅ Agent health monitor started.")


# Global singleton
agent_supervisor = AgentSupervisor()
