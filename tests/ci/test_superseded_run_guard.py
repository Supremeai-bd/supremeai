"""Step-0 waste fixes: cancel superseded runs before heavy tests; check the PR head before any rerun.

বাংলা: পুরনো head-এর rerun একই concurrency group-এ নতুন head-এর run বাতিল করে আর নিজে বাসি head পরীক্ষা করে —
guard তাকে Heavy-র আগে থামায় আর বাতিল হওয়া run ফিরিয়ে আনে; rerun-কারীরা rerun-এর ঠিক আগে live head দেখে।
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from scripts.ci import bounded_pr_recovery as bounded
from scripts.ci import queue_landing_hold as qlh
from scripts.ci import superseded_run_guard as guard

REPO = "Supremeai-bd/supremeai"
OLD, NEW = "o" * 40, "n" * 40
ROOT = Path(__file__).resolve().parents[2]
STARTED = "2026-12-11T01:00:00Z"


class Api:
    def __init__(self, pr=None, runs=(), ours=None):
        self.pr = {"state": "open", "head": {"sha": NEW}} if pr is None else pr
        self.runs, self.ours, self.writes = list(runs), ours or {"run_started_at": STARTED}, []

    def __call__(self, *args, payload=None, check=True):
        if args[0] == "-X":
            self.writes.append((args[1], args[2]))
            return {}
        if args[0].endswith("/pulls/7"):
            return self.pr
        if "/runs?head_sha=" in args[0]:
            return {"workflow_runs": self.runs}
        if args[0].endswith("/actions/runs/100"):
            return self.ours
        raise AssertionError(args)


def _run(rid=200, status="in_progress", conclusion=None, updated=STARTED):
    return {"id": rid, "event": "pull_request", "head_sha": NEW, "status": status, "conclusion": conclusion, "updated_at": updated}


def _go(api, head=OLD):
    return guard.apply(REPO, 100, guard.decide(REPO, 7, head, 100, api=api), api=api)


def test_current_head_run_is_kept_without_writes():
    api = Api()
    assert _go(api, head=NEW)["action"] == "keep" and api.writes == []


def test_closed_pr_run_is_cancelled():
    api = Api(pr={"state": "closed", "head": {"sha": OLD}})
    assert _go(api)["reason"] == "pr_closed"
    assert api.writes == [("POST", f"repos/{REPO}/actions/runs/100/cancel")]


def test_superseded_run_is_cancelled_when_the_new_head_has_its_own_run():
    api = Api(runs=[_run()])
    assert _go(api)["reason"] == "superseded"
    assert api.writes == [("POST", f"repos/{REPO}/actions/runs/100/cancel")]


def test_never_cancels_when_the_new_head_has_no_run_so_the_pr_keeps_ci():
    api = Api(runs=[])
    assert _go(api)["reason"] == "live_head_has_no_run" and api.writes == []


def test_stale_rerun_restores_the_current_run_it_cancelled_then_cancels_itself():
    api = Api(runs=[_run(status="completed", conclusion="cancelled", updated="2026-12-11T01:00:20Z")])
    out = _go(api)
    assert out["reason"] == "stale_rerun_cancelled_current" and out["restored"] is True
    assert api.writes == [("POST", f"repos/{REPO}/actions/runs/200/rerun"),
                          ("POST", f"repos/{REPO}/actions/runs/100/cancel")]


def test_an_old_unrelated_cancellation_is_never_restored():
    # বাংলা: Tier-1 fail-fast নিজেই cancel করেছিল (অনেক আগে) — সেটি ফিরিয়ে আনা নিষ্ফল খরচ।
    api = Api(runs=[_run(status="completed", conclusion="cancelled", updated="2026-12-11T00:20:00Z")])
    assert _go(api)["action"] == "cancel"
    assert api.writes == [("POST", f"repos/{REPO}/actions/runs/100/cancel")]


def test_cli_is_fail_open(monkeypatch, capsys):
    import scripts.ci.gh_transport as transport

    def boom(*a, **k):
        raise RuntimeError("503")

    monkeypatch.setattr(transport, "owner_api", boom)
    monkeypatch.setitem(__import__("sys").modules, "gh_transport", transport)
    assert guard.main(["--pr", "7", "--head-sha", OLD, "--run-id", "100"]) == 0
    assert "guard skipped (RuntimeError)" in capsys.readouterr().out


def test_guard_runs_in_resolve_execution_tier_before_heavy_with_a_rollout_bridge():
    jobs = yaml.safe_load((ROOT / ".github/workflows/unified-pipeline.yml").read_text(encoding="utf-8"))["jobs"]
    steps = jobs["resolve-execution-tier"]["steps"]
    names = [s.get("name", "") for s in steps]
    idx = next(i for i, n in enumerate(names) if "Cancel a superseded run" in n)
    step = steps[idx]
    assert idx < names.index("Tier 1 — Admin-approval precheck (API diff only, no PR code)")
    assert step["continue-on-error"] is True and "is_pr == 'true'" in step["if"]
    assert "[ -f scripts/ci/superseded_run_guard.py ]" in step["run"] and "$GITHUB_RUN_ID" in step["run"]
    assert "resolve-execution-tier" in jobs["render-heavy-gate-fallback"]["needs"]


# ── check the PR head before any rerun ───────────────────────────────────────────────────────


class WakeApi:
    def __init__(self, live_head):
        self.live_head, self.writes, self.polls = live_head, [], 0

    def __call__(self, *args, payload=None, check=True):
        if args[0] == "-X":
            self.writes.append((args[1], args[2]))
            return {}
        if "/runs?head_sha=" in args[0]:
            return {"workflow_runs": [{"id": 41, "event": "pull_request", "head_sha": OLD, "status": "in_progress"}]}
        if args[0].endswith("/actions/runs/41"):
            self.polls += 1
            return {"id": 41, "status": "completed", "conclusion": "success"}
        if args[0].endswith("/pulls/7"):
            return {"head": {"sha": self.live_head}}
        return {"jobs": [{"name": "PR Landing Decision", "status": "completed", "conclusion": "success", "id": 42},
                         {"name": "PR Verification", "status": "completed", "conclusion": "success"}]}


@pytest.mark.parametrize("live,expected", [(NEW, "head_moved"), (OLD, "rerun_landing")])
def test_wake_rechecks_the_head_after_waiting_before_any_rerun(live, expected):
    api = WakeApi(live)
    ticks = iter(range(100))
    action = qlh.wake_landing(REPO, OLD, api=api, wait_s=60, poll_s=1, sleep=lambda s: None,
                              clock=lambda: next(ticks), pr_number=7)
    assert action == expected and api.polls == 1
    assert api.writes == ([] if expected == "head_moved" else [("POST", f"repos/{REPO}/actions/jobs/42/rerun")])


def test_bounded_recovery_skips_a_rerun_when_the_head_moved_after_planning(monkeypatch):
    calls = []
    monkeypatch.setattr(bounded, "_gh_run", lambda args, dry_run: calls.append(args))
    heads = {1: "1" * 40, 2: "x" * 40}
    monkeypatch.setattr(bounded, "_live_head", lambda repo, num: heads[num])
    plan = {"unhold_conflict": [], "unhold_ci": [], "reruns": [
        {"number": n, "run_id": n * 10, "short_sha": str(n) * 12, "next_count": 1, "action": "rerun_failed",
         "head_sha": str(n) * 40} for n in (1, 2)]}
    assert bounded._apply_plan(REPO, plan, dry_run=False) == []
    assert ["run", "rerun", "10", "--repo", REPO, "--failed"] in calls
    assert not any(c[:3] == ["run", "rerun", "20"] for c in calls)
    assert sum(c[:2] == ["pr", "comment"] for c in calls) == 1  # বাংলা: skip হওয়া PR-এ বিভ্রান্তিকর comment নয়


def test_live_head_unknown_means_no_rerun(monkeypatch):
    def fail(args):
        raise bounded.subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(bounded, "_gh_json", fail)
    assert bounded._live_head(REPO, 1) == ""
