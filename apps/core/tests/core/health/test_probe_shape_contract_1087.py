"""core/tests/core/health/test_probe_shape_contract_1087.py — probe-shape + agreement contract.

#1087 (ধাপ ১+২) চুক্তি:
  • health_probes.py-এর প্রতিটি প্রোবের return-shape ও status-vocabulary পিন (regression);
  • HealthMonitor aggregate ও custom-probe error-shape পিন;
  • ComprehensiveHealthChecker.check_all-এর overall-নিয়ম (unhealthy > degraded > healthy) পিন;
  • canonical HealthStatus-এর সাথে ভোকাবুলারি drift নেই।

যাচাইকৃত সীমা: ইচ্ছাকৃত আচরণ-পরিবর্তন এখানে নেই — `is_ready()` degraded-এ True,
aggregate-এ probe-error ignore, `probe_database()` placeholder-up — তিনটি
**documented limitation** হিসেবে পিন (HEALTH_OWNERSHIP_1087.md §৩)।
"""

from __future__ import annotations

import sys
from unittest.mock import AsyncMock, MagicMock, patch

# ভারী মডিউল মক (বিদ্যমান test_health_monitor.py প্যাটার্ন)
sys.modules.setdefault("psutil", MagicMock())
sys.modules.setdefault("prometheus_client", MagicMock())

import pytest

from core.contracts.canonical_status import HealthStatus
from core.health.health_monitor import HealthMonitor
from core.health import health_probes as hp
from core.health_check import ComprehensiveHealthChecker, HealthCheckResult


# ── ফিক্সচার: কোনো প্রোব আসল নেটওয়ার্ক/redis/chaos স্পর্শ করবে না ───────────────


@pytest.fixture(autouse=True)
def _no_chaos(monkeypatch):
    monkeypatch.setattr(hp.chaos_engine, "inject_fault", AsyncMock(return_value=None))


@pytest.fixture(autouse=True)
def _no_real_secret_env(monkeypatch):
    monkeypatch.delenv("UPSTASH_REDIS_REST_URL", raising=False)
    monkeypatch.delenv("UPSTASH_REDIS_REST_TOKEN", raising=False)
    monkeypatch.setattr(hp, "_resolve_probe_secret", lambda key: "")


@pytest.fixture
def monitor():
    with (
        patch.object(HealthMonitor, "_setup_metrics"),
        patch("core.health.health_monitor.start_http_server", create=True),
    ):
        return HealthMonitor(metrics_port=9090)


# ── ১. health_probes.py — return-shape inventory (regression) ────────────────


async def test_probe_redis_dual_path_shape_and_hot_path_mirror(monkeypatch):
    """probe_redis: overall == হট-পাথ (direct) স্ট্যাটাস; উভয় সাব-ফলাফল স্বাধীন।"""
    fake_client = MagicMock()
    fake_client.ping = AsyncMock(return_value=True)
    # redis_manager.client read-only property — ক্লাস-স্তরে পিন করা ফেক দিয়ে বদল
    monkeypatch.setattr(type(hp.redis_manager), "client", property(lambda self: fake_client))

    result = await hp.probe_redis()

    assert set(result) == {"status", "latency", "used_path", "direct", "rest"}
    assert result["status"] == "up" and result["used_path"] == "direct-tcp"
    assert result["latency"] is not None
    assert result["direct"] == {"path": "direct-tcp", "status": "up", "latency": result["latency"]}
    # REST কনফিগার নেই → নিজের সাব-ফলাফলে 'unconfigured', overall ছুঁয়ে না (#706 চুক্তি)
    assert result["rest"]["status"] == "unconfigured"
    assert "reason" in result["rest"]


async def test_probe_redis_direct_down_carries_reason(monkeypatch):
    fake_client = MagicMock()
    fake_client.ping = AsyncMock(side_effect=ConnectionError("boom"))
    monkeypatch.setattr(type(hp.redis_manager), "client", property(lambda self: fake_client))

    result = await hp.probe_redis()

    assert result["status"] == "down" and "reason" in result
    assert result["direct"]["status"] == "down"
    assert "boom" in result["direct"]["reason"]


async def test_probe_redis_direct_down_when_client_not_initialized(monkeypatch):
    monkeypatch.setattr(type(hp.redis_manager), "client", property(lambda self: None))

    result = await hp.probe_redis_direct()

    assert result == {
        "path": "direct-tcp", "status": "down", "latency": None, "reason": "Not initialized",
    }


async def test_probe_database_shape_placeholder_up_documented():
    """সীমা-পিন: db ছাড়াও 'up' — placeholder (health_probes.py:205-209)।

    #1032-এর ভুয়া-সবুজ root-এর একটি প্রমাণিত অংশ; আচরণ বদলানো owner-অনুমোদনের
    কাজ — এই টেস্ট সেই সীমা দৃশ্যমান রাখে (HEALTH_OWNERSHIP_1087.md §৩)।
    """
    result = await hp.probe_database()
    assert set(result) == {"status", "latency"}
    assert result["status"] == "up" and result["latency"] is not None


async def test_probe_external_api_shape_up_on_any_response(monkeypatch):
    """নীতি-পিন: 401/403-ও 'up' — নেটওয়ার্ক/গেটওয়ে উঠলেই যথেষ্ট (docstring চুক্তি)।"""

    class FakeResp:
        def raise_for_status(self):  # pragma: no cover — get-ই যথেষ্ট
            return None

    class FakeClient:
        def __init__(self, *a, **k): ...
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def get(self, url):
            return FakeResp()

    monkeypatch.setattr(hp.httpx, "AsyncClient", FakeClient)
    result = await hp.probe_external_api("https://example.invalid/v1/models")
    assert set(result) == {"status", "latency"}
    assert result["status"] == "up" and result["latency"] is not None


# ── ২. HealthMonitor — custom-probe shape + aggregate চুক্তি ─────────────────


async def test_monitor_custom_probe_error_shape(monitor):
    """প্রোব ব্যর্থ হলে shape = {"status": "error", "message"} — এবং aggregate degraded
    (#1525 চুক্তি: probe-failure propagate)।"""

    def broken_probe():
        raise RuntimeError("probe blew up")

    monitor.register_probe("broken", broken_probe)
    with patch("psutil.cpu_percent", return_value=50.0), patch("psutil.virtual_memory") as vm:
        vm.return_value.percent = 40.0
        vm.return_value.available = 1024**3
        metrics = await monitor.get_system_metrics()

    assert metrics["probes"]["broken"] == {"status": "error", "message": "probe blew up"}
    assert metrics["status"] == "degraded"  # error → not healthy → aggregate degrade


async def test_monitor_probe_down_degrades_aggregate(monitor):
    """#1525 চুক্তি: explicit down প্রোব aggregate-কে degraded করে — দুই পাথ দুই রায় বন্ধ।"""
    monitor.register_probe("db", lambda: {"status": "down", "reason": "supabase 404"})
    with patch("psutil.cpu_percent", return_value=10.0), patch("psutil.virtual_memory") as vm:
        vm.return_value.percent = 10.0
        vm.return_value.available = 1024**3
        metrics = await monitor.get_system_metrics()
    assert metrics["probes"]["db"]["status"] == "down"
    assert metrics["status"] == "degraded"


async def test_monitor_statusless_payload_is_diagnostic_only(monitor):
    """status-বিহীন payload (Tier8 lifecycle telemetry) স্বাস্থ্য-রায় নয় — aggregate অপরিবর্তিত।"""
    monitor.register_probe("tier8", lambda: {"running": 3, "counts": {"ok": 1}})
    with patch("psutil.cpu_percent", return_value=10.0), patch("psutil.virtual_memory") as vm:
        vm.return_value.percent = 10.0
        vm.return_value.available = 1024**3
        metrics = await monitor.get_system_metrics()
    assert metrics["probes"]["tier8"] == {"running": 3, "counts": {"ok": 1}}  # raw দৃশ্যমান
    assert metrics["status"] == "healthy"


async def test_monitor_status_literals_match_canonical_healthstatus(monitor):
    """ভোকাবুলারি-চুক্তি: monitor-এর 'healthy'/'degraded' == canonical HealthStatus value।"""
    assert HealthStatus.HEALTHY.value == "healthy"
    assert HealthStatus.DEGRADED.value == "degraded"
    with patch("psutil.cpu_percent", return_value=99.0), patch("psutil.virtual_memory") as vm:
        vm.return_value.percent = 10.0
        vm.return_value.available = 1024**3
        metrics = await monitor.get_system_metrics()
    assert metrics["status"] == HealthStatus.DEGRADED.value  # সরাসরি canonical-এর সাথে মিল


# ── ৩. ComprehensiveHealthChecker — overall-নিয়ম (pure, সব check মক) ─────────


def _checker(monkeypatch, statuses):
    """৭টি check-ই canned HealthCheckResult দেয় (no-arg closure); predict নীরব।"""
    checker = ComprehensiveHealthChecker()

    for name in ("check_application", "check_redis", "check_database",
                 "check_external_services", "check_integrations", "check_memory", "check_disk"):
        async def canned(_n=name.removeprefix("check_")):
            return HealthCheckResult(
                status=statuses.get(_n, HealthStatus.HEALTHY), message=f"{_n} canned",
            )
        monkeypatch.setattr(checker, name, canned, raising=True)
    monkeypatch.setattr(checker, "predict_service_failure", AsyncMock(return_value=None),
                        raising=True)
    return checker


@pytest.mark.parametrize("combo,expected", [
    ({}, "healthy"),
    ({"application": HealthStatus.DEGRADED}, "degraded"),
    ({"redis": HealthStatus.UNHEALTHY, "memory": HealthStatus.DEGRADED}, "unhealthy"),
    ({"redis": HealthStatus.UNHEALTHY}, "unhealthy"),
])
async def test_check_all_overall_rule(monkeypatch, combo, expected):
    """অগ্রাধিকার নিয়ম: unhealthy > degraded > healthy — পরস্পরবিরোধী-উত্তর রোধে একমাত্রিক।"""
    checker = _checker(monkeypatch, dict(combo))
    result = await checker.check_all()
    assert result["status"] == expected
    assert {"healthy", "degraded", "unhealthy"} <= set(result["summary"])


async def test_check_all_per_check_status_uses_canonical_vocabulary(monkeypatch):
    checker = _checker(monkeypatch, {"application": HealthStatus.DEGRADED})
    result = await checker.check_all()
    assert result["checks"]["application"]["status"] == HealthStatus.DEGRADED.value
    allowed = {s.value for s in HealthStatus}
    for check in result["checks"].values():
        assert check["status"] in allowed  # কোনো এক-কালের স্ট্যাটাস-স্ট্রিং নেই


# ── ৪. primitive ভোকাবুলারি স্তর — health_probes up/down আলাদা স্তর হিসেবে পিন ──


def test_probe_vocabulary_is_primitive_level_only():
    """health_probes.py-র status-মান শুধু {up, down, unconfigured} — healthy/degraded
    আবরণে ছড়ায় না (দুই-স্তর ভোকাবুলারি চুক্তি: primitive বনাম canonical)।"""
    from pathlib import Path

    text = Path(hp.__file__).read_text(encoding="utf-8")
    assert '"status": "healthy"' not in text and '"status": "degraded"' not in text
    assert '"status": "up"' in text and '"status": "down"' in text
    assert '"status": "unconfigured"' in text
