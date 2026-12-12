"""Unfixed PRs never re-enter the queue; bot branch updates always get CI (2026-12-12 audit) — offline fakes.

বাংলা — owner-এর অভিযোগ: "fix না হওয়া PR আবার auto rank-এ চলে আসে"। লাইভ প্রমাণ: #2233 `hold:ci-failed` (22:16:54)
→ bot-এর merge-main commit (22:22:57, কোড বদলায়নি) → 22:25:50 hold সরে `queue:rank-4`; #2225-ও একইভাবে rank-2।
কারণ দুটি: (১) synchronize triage যে-কোনো push-এ সব hold মুছত, (২) queue sync hold-এর স্মৃতি রাখত শুধু বর্তমান head-এর
rollup-এ — নতুন head-এ CI-ই চলেনি, তাই "লাল নেই" = "সুস্থ" ধরা হতো। আর #2236: CI চলাকালীন bot update-branch → নতুন
head-এ কোনো CI নেই (bot push-এর PR Queue Events `action_required`) → Rank 1 কারণ ছাড়াই আটকে।
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "ci"))

import pr_ci_dispatch as dispatch  # noqa: E402
import pr_ci_runs as runs  # noqa: E402
from scripts.ci import sync_pr_queue_labels as queue  # noqa: E402

REPO = "Supremeai-bd/supremeai"
OLD, NEW, MAIN = "a" * 40, "b" * 40, "c" * 40


def _run(head, conclusion="success", status="completed", run_id=5):
    return {"id": run_id, "name": "SupremeAI Unified CI/CD Pipeline", "event": "workflow_dispatch",
            "display_title": f"PR CI #7 · {head}", "head_sha": head, "status": status, "conclusion": conclusion}


class RunsApi:
    """বাংলা: PR/runs/jobs-এর ছোট fake; লেখা (-X POST) রেকর্ড হয়।"""

    def __init__(self, heads, runs_by_head=None, verification="success"):
        self.heads = list(heads)
        self.runs_by_head = runs_by_head or {}
        self.verification = verification
        self.writes = []

    def __call__(self, *args, payload=None, check=True):
        if args[0] == "-X":
            self.writes.append((args[2], payload))
            return {}
        path = args[0]
        if path.endswith("/pulls/7"):
            head = self.heads.pop(0) if len(self.heads) > 1 else self.heads[0]
            return {"state": "open", "draft": False,
                    "head": {"sha": head, "ref": "feature/x", "repo": {"full_name": REPO}}}
        if "/actions/workflows/" in path and "head_sha=" in path:
            sha = path.split("head_sha=", 1)[1].split("&", 1)[0]
            return {"workflow_runs": self.runs_by_head.get(sha, [])}
        if path.endswith("/jobs?per_page=100"):
            return {"jobs": [{"name": "PR Verification", "conclusion": self.verification}]}
        raise AssertionError(args)


# ── green evidence: only a complete green PR CI with a passed PR Verification on THIS head ──────────────

@pytest.mark.parametrize(("runs_by_head", "verification", "expected"), [
    ({}, "success", False),                                            # CI never ran on the new head
    ({NEW: [_run(NEW, "failure")]}, "success", False),                 # red run
    ({NEW: [_run(NEW, None, "in_progress")]}, "success", False),       # still running
    ({NEW: [_run(NEW)]}, "skipped", False),                            # light lane / AI-review-only run
    ({OLD: [_run(OLD)]}, "success", False),                            # green, but on an older head
    ({NEW: [_run(NEW)]}, "success", True),
])
def test_green_pr_ci_requires_a_finished_verified_run_on_the_current_head(runs_by_head, verification, expected):
    api = RunsApi([NEW], runs_by_head, verification)
    assert runs.green_pr_ci(REPO, 7, NEW, api=api) is expected


# ── bot update-branch → CI on the new head (no `action_required` stall) ─────────────────────────────────

def test_update_dispatches_ci_on_the_new_head_once_it_appears():
    api = RunsApi([OLD, OLD, NEW])  # বাংলা: GitHub-এ নতুন head কয়েক সেকেন্ড পরে দেখা দেয়
    naps = []
    assert runs.dispatch_after_update(REPO, 7, OLD, api=api, sleep=naps.append) == "dispatched"
    assert api.writes == [(f"repos/{REPO}/actions/workflows/unified-pipeline.yml/dispatches",
                           {"ref": "feature/x", "inputs": {"pr_number": "7", "pr_head_sha": NEW}})]
    assert naps == [3, 3]


def test_update_never_double_dispatches_and_never_runs_the_old_head():
    running = RunsApi([NEW], {NEW: [_run(NEW, None, "in_progress")]})
    assert runs.dispatch_after_update(REPO, 7, OLD, api=running, sleep=lambda _: None) == "skip:already_running"
    unchanged = RunsApi([OLD])
    assert runs.dispatch_after_update(REPO, 7, OLD, api=unchanged, sleep=lambda _: None, polls=2) == "skip:head_unchanged"
    assert running.writes == unchanged.writes == []


def test_main_push_rank1_update_step_dispatches_ci_after_the_update():
    text = (ROOT / ".github/workflows/_ci-queue-ops.yml").read_text(encoding="utf-8")
    step = text.split("- name: Update only selected Rank-1 PR branch with latest main", 1)[1].split("- name:", 1)[0]
    update, after = step.split('gh pr update-branch "$pr_num"', 1)
    assert 'old_head=$(printf' in update  # বাংলা: update-এর আগের head ধরা থাকে
    assert 'python3 scripts/ci/pr_ci_runs.py --repo "$REPO" --after-update "$pr_num" --old-head "$old_head"' in after


# ── synchronize triage: a base-sync merge is not a fix ──────────────────────────────────────────────────

class CommitApi:
    def __init__(self, parents, compare_status="ahead"):
        self.parents, self.compare_status, self.paths = parents, compare_status, []

    def __call__(self, path, check=True, **_):
        self.paths.append(path)
        if path.endswith(f"/commits/{NEW}"):
            return {"parents": [{"sha": sha} for sha in self.parents]}
        if path.endswith("/pulls/7"):
            return {"base": {"ref": "main"}, "labels": [{"name": "hold:ci-failed"}], "head": {"ref": "feature/x"}}
        if "/compare/" in path:
            return {"status": self.compare_status}
        raise AssertionError(path)


@pytest.mark.parametrize(("parents", "compare", "before", "expected"), [
    ([OLD, MAIN], "ahead", OLD, True),        # update-branch / "Update branch" button
    ([OLD, MAIN], "identical", OLD, True),
    ([OLD, MAIN], "diverged", OLD, False),    # merged something that is not main
    ([MAIN, OLD], "ahead", OLD, False),       # author merged locally on top of other work
    ([OLD], "ahead", OLD, False),             # plain author commit = a fix push
    ([OLD, MAIN], "ahead", "", False),        # no `before` evidence → old behaviour
])
def test_base_sync_detection(parents, compare, before, expected):
    assert dispatch.base_sync_only(REPO, 7, before, NEW, api=CommitApi(parents, compare)) is expected


def _clear_calls(before, parents, monkeypatch):
    monkeypatch.setattr(dispatch, "resolve_recovery_jobs", lambda *a, **k: {"recovery_mode": False})
    cmds = []

    def run(cmd):
        cmds.append(cmd[2:])
        return 1 if "--check-pr" in cmd else 0
    dispatch.triage(REPO, 7, NEW, "synchronize", api=CommitApi(parents), precheck=lambda *a: {"held": False},
                    run=run, before=before)
    return [c for c in cmds if c[0] == "--clear-recovery-labels"]


def test_bot_merge_main_push_keeps_the_ci_hold(monkeypatch):
    assert _clear_calls(OLD, [OLD, MAIN], monkeypatch) == [
        ["--clear-recovery-labels", "7", "--repo", "supremeai", "--conflict-only"]]


def test_author_fix_push_still_clears_every_push_hold(monkeypatch):
    assert _clear_calls(OLD, [OLD], monkeypatch) == [["--clear-recovery-labels", "7", "--repo", "supremeai"]]


def test_conflict_only_clear_touches_only_conflict_axes(monkeypatch):
    calls = []
    monkeypatch.setattr(queue, "_remove_all_variants", lambda repo, pr, name: calls.append(name) or [name])
    assert queue.clear_push_holds(7, "supremeai", conflict_only=True) == 0
    assert calls == ["hold:merge-conflict", "hold:fold-conflict"]
    assert "hold:ci-failed" not in calls and "queue:needs-fix" not in calls


def test_cli_conflict_only_flag(monkeypatch):
    seen = {}
    monkeypatch.setattr(queue, "clear_push_holds", lambda pr, repo, conflict_only=False: seen.update(
        pr=pr, conflict_only=conflict_only) or 0)
    monkeypatch.setattr(sys, "argv", ["sync", "--clear-recovery-labels", "7", "--repo", "supremeai", "--conflict-only"])
    assert queue.main() == 0 and seen == {"pr": 7, "conflict_only": True}


# ── queue sync: hold:ci-failed is sticky until a fix or green CI on the current head ────────────────────

def _quarantine(monkeypatch, *, labels, green, ci_failed=False, mergeable="MERGEABLE", status="open"):
    monkeypatch.setattr(queue, "_pr_live_meta", lambda repo, pr: (set(), mergeable, ci_failed))
    monkeypatch.setattr(queue, "_stale_base_only", lambda repo, pr: False)
    monkeypatch.setattr(queue, "_live_ci_recovery_state", lambda repo, pr: "ready")
    monkeypatch.setattr(queue, "_gh", lambda args: NEW + "\n")
    monkeypatch.setattr(queue, "green_pr_ci", lambda repo, pr, head, api: green)
    entry = {"repo": "supremeai", "pr": 2233, "status": status}
    if status == "needs-fix":
        entry["fix_note"] = queue.AUTO_CI_FIX_NOTE
    report = queue.quarantine_conflicting_entries([entry], {}, {("supremeai", 2233): labels})
    return entry, report


def test_held_pr_whose_new_head_has_no_ci_stays_held(monkeypatch):
    entry, _ = _quarantine(monkeypatch, labels=["hold:ci-failed"], green=False)
    assert entry["status"] == "needs-fix" and entry["fix_note"] == queue.AUTO_CI_FIX_NOTE
    assert queue.desired_labels(entry, 0) >= {"hold:ci-failed"}  # বাংলা: label থাকে, rank নয়


def test_held_pr_is_released_only_with_green_ci_on_the_current_head(monkeypatch):
    entry, _ = _quarantine(monkeypatch, labels=["hold:ci-failed"], green=True)
    assert entry["status"] == "open"
    entry, report = _quarantine(monkeypatch, labels=["hold:ci-failed"], green=True, status="needs-fix")
    assert entry["status"] == "open" and report["released"] == ["supremeai#2233"]


def test_auto_ci_hold_recovery_ready_without_green_ci_keeps_the_ci_label_not_an_owner_hold(monkeypatch):
    entry, report = _quarantine(monkeypatch, labels=["hold:ci-failed"], green=False, status="needs-fix")
    assert entry["status"] == "needs-fix" and report["released"] == []
    assert entry["fix_note"] == queue.AUTO_CI_FIX_NOTE  # বাংলা: hold:needs-fix (owner-hold) নয় — sync পরে নিজে ছাড়তে পারে


def test_unheld_healthy_pr_needs_no_evidence_lookup(monkeypatch):
    def no_gh(args):
        raise AssertionError("no CI-evidence read for a PR without hold:ci-failed")
    monkeypatch.setattr(queue, "_pr_live_meta", lambda repo, pr: (set(), "MERGEABLE", False))
    monkeypatch.setattr(queue, "_gh", no_gh)
    entry = {"repo": "supremeai", "pr": 2237, "status": "open"}
    queue.quarantine_conflicting_entries([entry], {}, {("supremeai", 2237): ["queue:rank-1"]})
    assert entry["status"] == "open"


def test_evidence_read_failure_keeps_the_hold(monkeypatch):
    def broken(args):
        raise subprocess.SubprocessError("api down")
    monkeypatch.setattr(queue, "_gh", broken)
    assert queue._ci_hold_sticky("supremeai", 2233, {"hold:ci-failed"}) is True


# ── main-push label writes: transient failure retried, final failure explained ──────────────────────────

def test_label_write_retries_then_reports_gh_message(monkeypatch, capsys):
    attempts = []

    def fake_run(cmd, **kwargs):
        attempts.append(json.loads(kwargs["input"]))
        return subprocess.CompletedProcess(cmd, 0 if len(attempts) == 3 else 1, stderr="HTTP 502")
    monkeypatch.setattr(queue.subprocess, "run", fake_run)
    monkeypatch.setattr(queue.time, "sleep", lambda _: None)
    queue._set_labels("supremeai", 7, ["queue:rank-1"], False)
    assert len(attempts) == 3

    attempts.clear()
    monkeypatch.setattr(queue.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stderr="HTTP 403 secondary rate limit"))
    with pytest.raises(subprocess.CalledProcessError):
        queue._set_labels("supremeai", 7, ["queue:rank-1"], False)
    assert "secondary rate limit" in capsys.readouterr().err
