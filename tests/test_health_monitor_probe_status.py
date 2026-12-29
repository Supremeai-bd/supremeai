"""বাংলা (#1087): real monitor source, isolated DB/logging seams; no network/metrics port."""
import asyncio
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.contracts.canonical_status import HealthStatus


@pytest.fixture
def monitor(monkeypatch):
    # বাংলা: ConfigService/database এবং process logging এই unit scope-এর বাইরে।
    monkeypatch.setitem(sys.modules, "core.services.config_service", SimpleNamespace(ConfigService=Mock()))
    monkeypatch.setitem(sys.modules, "core.monitoring.logging_config", SimpleNamespace(logger=Mock()))
    psutil = SimpleNamespace(cpu_percent=lambda **_: 20, virtual_memory=lambda: SimpleNamespace(percent=30, available=1024**3))
    monkeypatch.setitem(sys.modules, "psutil", psutil)
    path = Path(__file__).resolve().parents[1] / "apps/core/health/health_monitor.py"
    spec = importlib.util.spec_from_file_location("health_monitor_probe_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module._PROMETHEUS_AVAILABLE = False
    instance = module.HealthMonitor()
    instance.uptime_seconds = Mock()
    instance.cpu_usage_percent = Mock()
    instance.memory_usage_percent = Mock()
    instance.memory_available_mb = Mock()
    instance.active_tasks = Mock()
    instance.status = Mock()
    return instance


@pytest.mark.parametrize("status", ["unhealthy", "degraded", "unknown", "maintenance", "error", "down", "CRITICAL", None, "not-a-health-status"])
def test_negative_or_unknown_probe_status_cannot_leave_aggregate_healthy(monitor, status):
    payload = {"status": status, "details": {"fixture": "preserve"}}
    monitor.register_probe("dependency", lambda: payload)
    result = asyncio.run(monitor.get_system_metrics())
    assert result["status"] == "degraded"
    assert result["probes"]["dependency"] is payload
    monitor.status.set.assert_called_once_with(0)


@pytest.mark.parametrize("status", ["healthy", "HEALTHY", "ok", "ready", HealthStatus.HEALTHY])
def test_positive_health_aliases_use_canonical_contract(monitor, status):
    monitor.register_probe("dependency", lambda: {"status": status})
    result = asyncio.run(monitor.get_system_metrics())
    assert result["status"] == "healthy"
    monitor.status.set.assert_called_once_with(1)


def test_sync_probe_exception_degrades_summary_and_gauge(monitor):
    def probe():
        raise RuntimeError("offline fixture")
    monitor.register_probe("dependency", probe)
    result = asyncio.run(monitor.get_system_metrics())
    assert result["status"] == "degraded"
    assert result["probes"]["dependency"] == {"status": "error", "message": "offline fixture"}
    monitor.status.set.assert_called_once_with(0)


def test_async_probe_exception_is_awaited_once_and_cannot_be_false_green(monitor):
    calls = []
    async def probe():
        calls.append(1)
        raise RuntimeError("offline fixture")
    monitor.register_probe("dependency", probe)
    result = asyncio.run(monitor.get_system_metrics())
    assert calls == [1]
    assert result["status"] == "degraded"
    assert result["probes"]["dependency"]["status"] == "error"


def test_healthy_probe_cannot_promote_failed_probe(monitor):
    monitor.register_probe("failed", lambda: {"status": "unhealthy"})
    monitor.register_probe("good", lambda: {"status": "healthy"})
    assert asyncio.run(monitor.get_system_metrics())["status"] == "degraded"


def test_high_resource_usage_cannot_be_promoted_by_healthy_probe(monitor, monkeypatch):
    monkeypatch.setattr(sys.modules["psutil"], "cpu_percent", lambda **_: 99)
    monitor.register_probe("good", lambda: {"status": "healthy"})
    assert asyncio.run(monitor.get_system_metrics())["status"] == "degraded"


@pytest.mark.parametrize("running", [True, False])
def test_existing_tier8_diagnostics_are_not_misclassified_as_health_status(monitor, running):
    payload = {"running": running, "pending_proposals": 0}
    monitor.register_probe("tier8", lambda: payload)
    result = asyncio.run(monitor.get_system_metrics())
    assert result["status"] == "healthy"
    assert result["probes"]["tier8"] is payload


def test_failed_custom_probe_does_not_change_noncritical_readiness_policy(monitor):
    monitor.register_probe("dependency", lambda: {"status": "unhealthy"})
    assert asyncio.run(monitor.get_system_metrics())["status"] == "degraded"
    assert asyncio.run(monitor.is_ready()) is True
    assert asyncio.run(monitor.is_live()) is True
