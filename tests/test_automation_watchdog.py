"""Contract tests for scripts/agents/automation_watchdog.py (pure core + injected I/O).

বাংলা মন্তব্য: signal উৎস লাইভ GitHub API-তে সরানোর পরের চুক্তি —
  * per-heartbeat stale_after_s (নাইটলি schedule ৩৬ ঘণ্টা)
  * evaluator idle (PR কার্যকলাপ নেই) ≠ stale; API ব্যর্থ = unknown (fail-closed)
  * collect_observations কোনো লোকাল ফাইল বা মুছে ফেলা workflow পড়ে না
  * --report-only সবসময় exit 0, finding → ::warning:: + step summary
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime

import pytest

from scripts.agents import automation_watchdog as wd

NOW = 1_800_000_000.0
H = 3600


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=UTC).isoformat().replace("+00:00", "Z")


def _runs(epoch: float | None) -> dict:
    return {"workflow_runs": [] if epoch is None else [{"created_at": _iso(epoch)}]}


def test_heartbeat_uses_its_own_threshold():
    obs = {
        "heartbeats": [
            {"name": "schedule:db-backup.yml", "last_seen_epoch": NOW - 30 * H, "stale_after_s": 36 * H},
            {"name": "schedule:ops-maintenance.yml", "last_seen_epoch": NOW - 40 * H, "stale_after_s": 36 * H},
        ],
        "evaluator": {"name": "ev", "last_success_epoch": NOW - H},
    }
    findings = wd.evaluate(obs, NOW)
    assert [f["scope"] for f in findings] == ["schedule:ops-maintenance.yml"]


def test_heartbeat_without_threshold_keeps_the_legacy_default():
    obs = {"heartbeats": [{"name": "loop", "last_seen_epoch": NOW - 7 * H}],
           "evaluator": {"name": "ev", "last_success_epoch": NOW - H}}
    assert [f["type"] for f in wd.evaluate(obs, NOW)] == ["stale_heartbeat"]


def test_evaluator_idle_is_not_stale_but_unknown_still_fails_closed():
    idle = {"evaluator": {"name": "ev", "last_success_epoch": NOW - 48 * H, "last_activity_epoch": NOW - 30 * H}}
    assert wd.evaluate(idle, NOW) == []

    stale = {"evaluator": {"name": "ev", "last_success_epoch": NOW - 48 * H, "last_activity_epoch": NOW - 2 * H}}
    assert [f["type"] for f in wd.evaluate(stale, NOW)] == ["stale_ci_evaluator"]

    unknown = {"evaluator": {"name": "ev", "last_success_epoch": None, "last_activity_epoch": NOW - 30 * H}}
    assert [f["type"] for f in wd.evaluate(unknown, NOW)] == ["stale_ci_evaluator"]


def test_evaluator_liveness_counts_only_pr_ci_runs():
    """বাংলা (#2220 ধাপ ৪খ): push/হাতে-চালানো dispatch run PR evaluator-এর প্রমাণ নয়; PR-mode dispatch হ্যাঁ।"""
    runs = {"workflow_runs": [{"event": "push", "created_at": _iso(NOW)},
                              {"event": "workflow_dispatch", "display_title": "manual", "created_at": _iso(NOW - 1)},
                              {"event": "workflow_dispatch", "display_title": "PR CI #7 · " + "a" * 40,
                               "created_at": _iso(NOW - 2)},
                              {"event": "pull_request", "created_at": _iso(NOW - 3)}]}
    assert wd._first_run_epoch(wd._pr_ci_only(runs)) == NOW - 2
    assert wd._first_run_epoch(wd._pr_ci_only({"workflow_runs": runs["workflow_runs"][:2]})) is None
    assert wd._pr_ci_only(None) is None


def test_first_run_epoch_is_fail_closed_on_bad_payloads():
    assert wd._first_run_epoch(_runs(NOW)) == NOW
    for bad in (None, {}, {"workflow_runs": []}, {"workflow_runs": [{"created_at": "nope"}]}, [], "x"):
        assert wd._first_run_epoch(bad) is None


def test_collect_reads_live_api_only(monkeypatch):
    calls: list[str] = []

    def fake_gh_json(endpoint: str):
        calls.append(endpoint)
        if endpoint.startswith("actions/workflows/db-backup.yml/"):
            return _runs(NOW - 10 * H)
        if endpoint.startswith("actions/workflows/ops-maintenance.yml/"):
            return _runs(None)  # never succeeded → unknown
        if endpoint.startswith(f"actions/workflows/{wd.EVALUATOR_WORKFLOW}/"):
            assert "event=" not in endpoint  # বাংলা (#2220 ধাপ ৪খ): PR CI client-side (`_pr_ci_only`)
            epoch = NOW - H if "status=success" in endpoint else NOW - H / 2
            return {"workflow_runs": [{"event": "push", "created_at": _iso(NOW)},
                                      {"event": "pull_request", "created_at": _iso(epoch)}]}
        if endpoint.startswith("issues?"):
            return []
        raise AssertionError(f"unexpected endpoint {endpoint}")

    monkeypatch.setattr(wd, "gh_json", fake_gh_json)
    monkeypatch.setattr(wd.time, "time", lambda: NOW)
    obs = wd.collect_observations()

    assert not any("ai-pr-evaluation" in c for c in calls), "deleted workflow must not be queried"
    assert all("event=schedule&status=success" in c for c in calls if "db-backup" in c or "ops-maintenance" in c)
    by_name = {hb["name"]: hb for hb in obs["heartbeats"]}
    assert set(by_name) == {f"schedule:{w}" for w in wd.CRITICAL_SCHEDULES}
    assert by_name["schedule:db-backup.yml"]["last_seen_epoch"] == NOW - 10 * H
    assert by_name["schedule:ops-maintenance.yml"]["last_seen_epoch"] is None
    assert obs["evaluator"]["last_activity_epoch"] == NOW - H / 2

    findings = wd.evaluate(obs, NOW)
    assert [(f["type"], f["scope"]) for f in findings] == [("stale_heartbeat", "schedule:ops-maintenance.yml")]


def test_report_only_always_exits_zero_and_annotates(monkeypatch, tmp_path, capsys):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setattr(wd, "collect_observations", lambda: {
        "now_epoch": NOW,
        "heartbeats": [{"name": "schedule:ops-maintenance.yml", "last_seen_epoch": None, "stale_after_s": 36 * H}],
        "claims": [],
        "evaluator": {"name": "ev", "last_success_epoch": NOW - H},
    })
    monkeypatch.setattr(sys, "argv", ["automation_watchdog.py", "--report-only"])
    assert wd.main() == 0
    out = capsys.readouterr().out
    assert "::warning title=watchdog stale_heartbeat::schedule:ops-maintenance.yml" in out
    assert "DEGRADED" in summary.read_text(encoding="utf-8")


def test_without_report_only_findings_still_exit_one(monkeypatch, capsys):
    monkeypatch.setattr(wd, "collect_observations", lambda: {
        "now_epoch": NOW, "heartbeats": [{"name": "x", "last_seen_epoch": None}], "claims": [],
        "evaluator": {"name": "ev", "last_success_epoch": NOW - H},
    })
    monkeypatch.setattr(sys, "argv", ["automation_watchdog.py"])
    assert wd.main() == 1
    capsys.readouterr()


@pytest.mark.parametrize("workflow", sorted(wd.CRITICAL_SCHEDULES))
def test_critical_schedules_exist(workflow):
    from pathlib import Path

    assert (Path(wd.ROOT) / ".github" / "workflows" / workflow).is_file()
