# বাংলা মন্তব্য: bisect_lesson_feed.py (Task 9 Phase 5, issue #1872) —
# লেসন গঠন (role: ci-fixer) ও ট্রিগার-চুক্তির hermetic টেস্ট; কোনো নেটওয়ার্ক নেই।

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "ci" / "bisect_lesson_feed.py"


def _load():
    name = "bisect_lesson_feed_under_test"
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


feed = _load()


def test_self_test_is_green():
    assert feed.self_test() == 0


def test_envelope_has_ci_fixer_required_fields():
    """Given একটি bisect রিপোর্ট
    When envelope গঠিত হয়
    Then role=ci-fixer ও তিনটি বাধ্যতামূলক ফিল্ড পূর্ণ।"""
    env = feed.build_lesson_envelope(
        {"suspect_commit": "abc123", "failing_tests": ["tests/test_x.py::test_y"]}
    )
    assert env["role"] == "ci-fixer"
    for field in feed.CI_FIXER_REQUIRED:
        assert env["knowledge"][field]
    assert "abc123" in env["knowledge"]["root_cause_analysis"]


def test_revert_mode_uses_reverted_pr():
    env = feed.build_lesson_envelope({"reverted_pr": 42, "reason": "regression"}, mode="revert")
    assert env["role"] == "ci-fixer"
    assert "42" in env["knowledge"]["root_cause_analysis"]


def test_body_markers_round_trip():
    env = feed.build_lesson_envelope({}, mode="bisect")
    body = feed.render_body(env)
    inner = body.split(feed._MARKER_OPEN)[1].split(feed._MARKER_CLOSE)[0]
    assert json.loads(inner) == env


def test_creds_gate_and_honest_noop(monkeypatch):
    """Given Supabase ক্রেড নেই
    When supabase_creds_present চলে
    Then False (dry-run-এ নামার সংকেত); ক্রেড থাকলে True।"""
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    monkeypatch.delenv("SUPABASE_ANON_KEY", raising=False)
    assert feed.supabase_creds_present() is False
    monkeypatch.setenv("SUPABASE_URL", "https://x.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "k")
    assert feed.supabase_creds_present() is True


def test_main_without_report_is_honest_noop():
    assert feed.main([]) == 0  # mode=bisect, no --report → nothing to feed
