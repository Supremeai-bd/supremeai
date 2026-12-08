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


# ── #1866 মার্জের পর: সত্য nightly_bisect রিপোর্ট চুক্তি ─────────────────────


def _load_nightly_bisect():
    name = "nightly_bisect_for_contract"
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / "ci" / "nightly_bisect.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


def test_parses_real_format_report_output():
    """Given #1866-এর আসল nightly_bisect.format_report আউটপুট
    When parse_bisect_markdown খায়
    Then nodeid/status/culprit sha/PR/steps/detail সবই বের হয় —
    ফিল্ড-নাম বা আকার বদলালে এই টেস্টই লাল হবে (চুক্তি-পাহারা)।"""
    nb = _load_nightly_bisect()
    results = [
        nb.BisectResult(
            nodeid="tests/test_x.py::test_y",
            status="found",
            culprit_sha="abc1234567890",
            culprit_subject="fix: the thing | with a pipe",
            pr_number="1234",
            steps_run=4,
        ),
        nb.BisectResult(nodeid="tests/test_f.py::test_j", status="skipped_flaky", steps_run=0),
        nb.BisectResult(nodeid="tests/test_t.py::test_z", status="timeout", steps_run=6),
    ]
    text = nb.format_report(results, total_new_failures=3, good_base="deadbeefcafebabe")
    parsed = feed.parse_bisect_markdown(text)

    # নোট: format_report সা ছাঁটে [:10] — পার্সার রিপোর্টের যা আছে তাই ধরে।
    assert parsed["suspect_commit"] == "abc1234567"
    assert parsed["pr_number"] == "1234"
    assert parsed["failing_tests"] == ["tests/test_x.py::test_y"]
    assert parsed["flaky_tests"] == ["tests/test_f.py::test_j"]
    assert any(r["status"] == "timeout" for r in parsed["rows"])
    assert parsed["rows"][0]["detail"] == "fix: the thing | with a pipe", "escaped pipe restores"
    assert "`tests/test_x.py::test_y`" in parsed["root_cause"]

    env = feed.build_lesson_envelope(parsed, mode="bisect")
    for field in feed.CI_FIXER_REQUIRED:
        assert env["knowledge"][field]


def test_empty_bisect_report_is_honest_noop(tmp_path):
    """Given খালি রিপোর্ট (কিছুই পিন হয়নি)
    When main() চলে
    Then exit 0 এবং কিছুই ফিড হয় না।"""
    nb = _load_nightly_bisect()
    text = nb.format_report([], total_new_failures=0, good_base="abcdef0123456789")
    p = tmp_path / "bisect_report.md"
    p.write_text(text, encoding="utf-8")
    assert feed.main(["--report", str(p)]) == 0


def test_markdown_report_pr_number_reaches_ingest(tmp_path, monkeypatch):
    """Given found-সারিতে PR নম্বরসহ রিপোর্ট
    When main() চলে
    Then ingest-কলে সেই PR নম্বরই যায় (report-driven pr-num)।"""
    nb = _load_nightly_bisect()
    text = nb.format_report(
        [
            nb.BisectResult(
                nodeid="tests/test_x.py::test_y",
                status="found",
                culprit_sha="abc1234567890",
                pr_number="777",
                steps_run=3,
            )
        ],
        total_new_failures=1,
        good_base="abcdef0123456789",
    )
    p = tmp_path / "bisect_report.md"
    p.write_text(text, encoding="utf-8")

    captured = {}

    def fake_feed(body, *, pr_num, title, dry_run):
        captured["pr_num"] = pr_num
        captured["title"] = title
        return 0

    monkeypatch.setattr(feed, "feed_lesson", fake_feed)
    assert feed.main(["--report", str(p)]) == 0
    assert captured["pr_num"] == 777
