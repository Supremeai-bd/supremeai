"""Supervisor lease reap (২০২৬-১২-২৯ audit Cat16 P2)।

আগে supervisor-এ heartbeat শুধু log হতো — runaway (ঝুলন্ত) agent task কোনোদিন
reap হতো না। এখন lease_expires_at পেরিয়ে heartbeat-ও stale থাকলে monitor
task cancel করে failed mark করে।
"""

from __future__ import annotations

import asyncio
import time

from core.agents.runtime.agent_supervisor import AgentHealth, AgentSupervisor


async def test_lease_expired_stale_heartbeat_reaps_task():
    supervisor = AgentSupervisor()
    health = AgentHealth(status="running")
    now = time.time()
    health.last_heartbeat = now - 100  # stale beyond 3×1s dead threshold
    health.lease_expires_at = now - 10  # lease expired
    supervisor._health["runaway"] = health
    task = asyncio.create_task(asyncio.sleep(60))
    supervisor._agents["runaway"] = task

    monitor = asyncio.create_task(supervisor._health_monitor_loop(check_interval=1))
    try:
        # Monitor প্রথম iteration-এর পরেই reap করা উচিত
        for _ in range(50):
            await asyncio.sleep(0.1)
            if task.done():
                break
        assert task.done()
        assert health.status == "failed"
        assert "lease" in (health.last_error or "")
    finally:
        monitor.cancel()
        try:
            await monitor
        except asyncio.CancelledError:
            pass
        if not task.done():
            task.cancel()


async def test_fresh_lease_does_not_reap():
    supervisor = AgentSupervisor()
    health = AgentHealth(status="running")
    now = time.time()
    health.last_heartbeat = now  # fresh heartbeat
    health.lease_expires_at = now + 120
    supervisor._health["healthy"] = health
    task = asyncio.create_task(asyncio.sleep(60))
    supervisor._agents["healthy"] = task

    monitor = asyncio.create_task(supervisor._health_monitor_loop(check_interval=1))
    try:
        await asyncio.sleep(1.6)  # অন্তত একটা monitor iteration
        assert not task.done()
        assert health.status == "running"
    finally:
        monitor.cancel()
        try:
            await monitor
        except asyncio.CancelledError:
            pass
        task.cancel()
