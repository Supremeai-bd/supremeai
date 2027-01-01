"""core/tests/core/health/test_health_single_truth_1087.py — একক সত্য-উৎস চুক্তি (#1087 রায় ১)।

চুক্তি (Issue #1087 রায় ১):
  • `core.health_check` shim মুছে দেওয়া হয়েছে (C.1) — canonical একমাত্র পথ;
  • `HealthMonitor` (get_health_monitor() singleton) একমাত্র public API — ভারী চেক
    `monitor.comprehensive` / `await monitor.check_all()` delegation-এ, আলাদা ইনস্ট্যান্স নয়;
  • canonical `HealthStatus` ভোকাবুলারি drift নেই (#1032 false-green-এর রুট কারণ পিন)।

ইচ্ছাকৃত আচরণ-পরিবর্তন এখানে নেই — শুধু একক-সত্য-উৎস invariant লক।
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

# ভারী মডিউল মক (বিদ্যমান test_probe_shape_contract_1087.py প্যাটার্ন)
sys.modules.setdefault("psutil", MagicMock())
sys.modules.setdefault("prometheus_client", MagicMock())

import core.health.comprehensive_check as comp
from core.contracts.canonical_status import HealthStatus
from core.health.health_monitor import HealthMonitor, get_health_monitor


def test_canonical_vocabulary_identity():
    """বাংলা মন্তব্য: HealthStatus = canonical বস্তু — দুই প্রোব একই সার্ভিস নিয়ে একমত হবে (#1032)।"""
    assert comp.HealthStatus is HealthStatus


def test_health_monitor_is_single_public_api():
    """বাংলা মন্তব্য: monitor.comprehensive = প্রক্রিয়াব্যাপী সেই একই চেকার singleton।"""
    monitor = get_health_monitor()
    assert isinstance(monitor, HealthMonitor)
    assert monitor.comprehensive is comp.health_checker
    # বাংলা মন্তব্য: পরপর অ্যাক্সেসে একই বস্তু (lazy cache স্থিতিশীল)
    assert monitor.comprehensive is monitor.comprehensive


async def test_check_all_delegation_contract():
    """বাংলা মন্তব্য: monitor.check_all() ভারী চেকারের check_all-এ delegation করে — নতুন কোনো সমান্তরাল পাথ নেই।"""
    monitor = get_health_monitor()
    sentinel = {"status": "healthy", "via": "sentinel"}

    async def fake_check_all():
        return sentinel

    checker = monitor.comprehensive
    original = checker.check_all
    try:
        checker.check_all = fake_check_all  # type: ignore[method-assign]
        result = await monitor.check_all()
        assert result is sentinel
    finally:
        checker.check_all = original  # type: ignore[method-assign]


def test_no_implementation_outside_core_health_package():
    """বাংলা মন্তব্য: legacy shim ফাইলই নেই আর (C.1) — বাস্তবায়ন শুধু package-এই।"""
    repo_root = Path(__file__).resolve().parents[4]  # core/tests/core/health/ → repo root
    assert not (repo_root / "core" / "health_check.py").exists()
    # বাংলা মন্তব্য: বাস্তবায়ন এখন package-এর ভেতরে
    comp_src = (repo_root / "core" / "health" / "comprehensive_check.py").read_text(encoding="utf-8")
    assert "class ComprehensiveHealthChecker" in comp_src
