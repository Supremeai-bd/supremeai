"""Queue auto-consolidation — Rank 1 independent, Rank 3+ fold into Rank 2, rolling base, conflict hold."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

CI = Path(__file__).resolve().parents[2] / "ops" / "ci"
sys.path.insert(0, str(CI))
import pr_queue_consolidation as pqc
from nightly_ops_support import nightly_workflow  # noqa: E402 — split nightly workflow loader
from queue_lock_support import active_lock  # noqa: E402
from workflow_split_support import unified_workflow  # noqa: E402 — unified umbrella + _ci-*.yml অংশ (একই রান)

_spec = importlib.util.spec_from_file_location("sync_pr_queue_labels_for_fold", CI / "sync_pr_queue_labels.py")
labels_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(labels_mod)


def _entries(*prs: int, repo: str = "supremeai") -> list[dict]:
    return [{"pr": pr, "repo": repo, "status": "open"} for pr in prs]


def _meta(size: int = 1000, **extra) -> dict:
    return {"head": extra.pop("head", "feat/x"), "fork": False, "draft": False, "author": "agent",
            "labels": [], "size": size, "mergeable": "MERGEABLE", "ci": "ok", "state": "OPEN", "base": "main", **extra}


def test_rank1_independent_and_followers_fold_into_rank2():
    meta = {pr: _meta() for pr in (1, 2, 3, 4)}
    assert pqc.plan_consolidation(_entries(1, 2, 3, 4), "supremeai", meta) == [(2, 3), (2, 4)]


def test_forks_dependabot_drafts_mirror_and_holds_are_excluded():
    meta = {
        1: _meta(), 2: _meta(),
        3: _meta(fork=True), 4: _meta(author="app/dependabot"), 5: _meta(head="dependabot/npm/x"),
        6: _meta(draft=True), 7: _meta(head="mirror/private-to-public"), 8: _meta(labels=["queue:no-consolidate"]),
        9: _meta(labels=["hold:needs-fix"]), 10: _meta(labels=["queue:needs-fix"]), 11: _meta(),
    }
    entries = _entries(*range(1, 12))
    entries.insert(5, {"pr": 99, "repo": "supremeai-public", "status": "open"})  # other repo ignored
    assert pqc.plan_consolidation(entries, "supremeai", meta) == [(2, 11)]


def test_rolling_base_switches_near_budget_and_conflicted_pr_never_becomes_base():
    meta = {1: _meta(), 2: _meta(60_000), 3: _meta(35_000), 4: _meta(10_000), 5: _meta(4_000),
            6: _meta(labels=["hold:fold-conflict", "queue:needs-fix"]), 7: _meta(size=None)}
    plan = pqc.plan_consolidation(_entries(1, 2, 3, 4, 5, 6, 7), "supremeai", meta)
    # বাংলা: 2(60k)+3(35k)=95k; +4(10k)>=100k → 4 নতুন host; অজানা size বাদ।
    assert plan == [(2, 3), (4, 5)]


def test_consolidate_closes_on_success_and_holds_on_conflict(monkeypatch):
    calls: list[tuple] = []
    monkeypatch.setattr(pqc, "_api", lambda method, path, payload=None: calls.append((method, path, payload)))
    meta = {1: _meta(), 2: _meta(head="feat/base"), 3: _meta(labels=["queue:rank-3", "bug"]), 4: _meta(labels=["queue:rank-4"])}
    results = {3: "merged", 4: "conflict"}
    report = pqc.consolidate(
        _entries(1, 2, 3, 4), "supremeai",
        collector=lambda _r, prs: {p: meta[p] for p in prs},
        folder=lambda _r, head, pr, _t: (head == "feat/base") and results[pr],
    )
    assert report == {"folded": ["supremeai#3→#2"], "conflict": ["supremeai#4→#2"], "error": []}
    put = {path: payload["labels"] for method, path, payload in calls if method == "PUT"}
    assert put["repos/Supremeai-bd/supremeai/issues/3/labels"] == ["bug", "queue:consolidated"]
    assert put["repos/Supremeai-bd/supremeai/issues/4/labels"] == ["hold:fold-conflict", "hold:needs-fix"]  # #2049 ক্যানন
    assert ("PATCH", "repos/Supremeai-bd/supremeai/pulls/3", {"state": "closed"}) in calls
    assert not any(path.endswith("pulls/4") for _, path, _ in calls)  # conflict → কখনো বন্ধ নয়


def test_label_plan_drops_rank_for_fold_conflict_marker():
    entries = _entries(1, 2, 3)
    plan = labels_mod.build_label_plan(entries, {
        ("supremeai", 3): ["hold:fold-conflict", "hold:needs-fix"],
        ("supremeai", 2): [],
    })
    assert ("supremeai", 3) not in plan["set"]  # already exact: needs-fix + marker, no rank
    assert plan["set"][("supremeai", 2)] == ["queue:rank-2"]
    assert "hold:fold-conflict" in labels_mod.HOLD_LABELS


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


def test_fold_branch_real_git_merge_noop_and_conflict(tmp_path):
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    (work / "a.txt").write_text("base\n")
    _git(work, "add", "."), _git(work, "commit", "-qm", "root")
    root = _git(work, "rev-parse", "HEAD")
    _git(work, "push", "-q", str(remote), "HEAD:refs/heads/main")

    def branch(name: str, ref: str, files: dict[str, str]) -> None:
        _git(work, "checkout", "-q", "-B", name, root)
        for rel, text in files.items():
            (work / rel).write_text(text)
        _git(work, "add", "."), _git(work, "commit", "-qm", name)
        _git(work, "push", "-q", str(remote), f"HEAD:{ref}")

    branch("base", "refs/heads/feat/base", {"b.txt": "b\n"})
    branch("ok", "refs/pull/3/head", {"c.txt": "c\n"})
    branch("clash", "refs/pull/4/head", {"b.txt": "other\n"})
    url = str(remote)
    assert pqc.fold_branch("supremeai", "feat/base", 3, "", remote=url) == "merged"
    assert pqc.fold_branch("supremeai", "feat/base", 3, "", remote=url) == "noop"
    assert pqc.fold_branch("supremeai", "feat/base", 4, "", remote=url) == "conflict"
    files = subprocess.run(["git", "--git-dir", url, "ls-tree", "--name-only", "feat/base"],
                           check=True, capture_output=True, text=True).stdout.split()
    assert files == ["a.txt", "b.txt", "c.txt"]


def test_ci_state_classifies_rollup():
    assert pqc.ci_state([{"status": "COMPLETED", "conclusion": "SUCCESS"},
                         {"status": "COMPLETED", "conclusion": "SKIPPED"}]) == "ok"
    assert pqc.ci_state([{"status": "IN_PROGRESS", "conclusion": None}]) == "pending"
    assert pqc.ci_state([{"status": "COMPLETED", "conclusion": "CANCELLED"}]) == "failed"
    assert pqc.ci_state([{"status": "IN_PROGRESS"}, {"status": "COMPLETED", "conclusion": "FAILURE"}]) == "failed"
    assert pqc.ci_state(None) == "unknown"


def test_failed_hosts_are_skipped_under_owner_rolling_bundle_policy():
    """বাংলা: লাল/অ-সবুজ host নয় (owner lane নীতি ২০২৬-১২-১১ — pending host-ও নয়, #2129 ঘটনা)।"""
    meta = {1: _meta(), 2: _meta(ci="failed"), 3: _meta(ci="pending"), 4: _meta(), 5: _meta(ci="failed"),
            6: _meta(), 7: _meta(ci="stale")}
    # বাংলা: 2/5 failed, 3 pending, 7 stale বাদ; প্রথম সবুজ 4 host, 6 follower।
    assert pqc.plan_consolidation(_entries(1, 2, 3, 4, 5, 6, 7), "supremeai", meta) == [(4, 6)]
    meta = {1: _meta(), 2: _meta(), 3: _meta(ci="pending"), 4: _meta(ci="failed")}
    assert pqc.plan_consolidation(_entries(1, 2, 3, 4), "supremeai", meta) == []


def test_old_red_host_example_now_waits_without_poisoning_healthy_pr():
    """বাংলা: 13:05Z-এর বাস্তব অবস্থা — #1457 লাল, #1458 লাল, #1459 লাল, #1460 সবুজ → আগে plan [] ছিল।"""
    meta = {0: _meta(), 1457: _meta(ci="failed"), 1458: _meta(ci="failed"), 1459: _meta(ci="failed"),
            1460: _meta()}
    assert pqc.plan_consolidation(_entries(0, 1457, 1458, 1459, 1460), "supremeai", meta) == []


def test_ci_state_separates_stale_red_from_fresh_red():
    """বাংলা: fail হওয়া সব check বর্তমান main-এর আগে শুরু → stale; একটিও পরে/সময় অজানা → failed (fail-safe)।"""
    from datetime import UTC, datetime

    main_since = datetime(2026, 12, 3, 12, 42, tzinfo=UTC)
    old = {"status": "COMPLETED", "conclusion": "FAILURE", "startedAt": "2026-12-03T12:39:32Z"}
    new = {"status": "COMPLETED", "conclusion": "FAILURE", "startedAt": "2026-12-03T12:50:00Z"}
    untimed = {"status": "COMPLETED", "conclusion": "FAILURE"}
    ok = {"status": "COMPLETED", "conclusion": "SUCCESS", "startedAt": "2026-12-03T12:55:00Z"}
    assert pqc.ci_state([old, ok], main_since) == "stale"
    assert pqc.ci_state([old, new], main_since) == "failed"
    assert pqc.ci_state([old, untimed], main_since) == "failed"
    assert pqc.ci_state([old]) == "failed"  # main সময় অজানা → stale দাবি নয়


def test_stale_red_prs_are_not_updated_outside_rank1(monkeypatch):
    """বাংলা (মালিকের নিয়ম, ২০২৬-১২-০৩): consolidation কখনো অ-Rank-1 PR-এর branch update করে না —
    stale-red PR fold-ও হয় না, update-ও নয়; নিজের পালায় Rank-1 updater সারায়।"""
    calls = []
    monkeypatch.setattr(pqc, "_api", lambda *args, **kwargs: calls.append(args))
    meta = {1: _meta(ci="stale"), 2: _meta(head="feat/base", ci="stale", head_sha="b2"),
            3: _meta(ci="stale", head_sha="s3"), 4: _meta(ci="failed"), 5: _meta()}
    folds = []
    report = pqc.consolidate(
        _entries(*range(1, 6)), "supremeai",
        collector=lambda _r, prs: {p: meta[p] for p in prs},
        folder=lambda _r, head, pr, _t: folds.append((head, pr)) or "merged",
    )
    assert folds == []  # বাংলা: stale/failed host বাদ; 5 একাই নতুন healthy host।
    assert set(report) == {"folded", "conflict", "error"}
    assert not any("update-branch" in str(c) for c in calls)
    assert not hasattr(pqc, "plan_refresh") and not hasattr(pqc, "update_branch")


def test_fold_regenerates_stale_generated_index(tmp_path):
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    gen = work / "ops" / "ops" / "generate_script_index.py"
    gen.parent.mkdir(parents=True)
    gen.write_text(
        "from pathlib import Path\n"
        "names = sorted(p.name for p in Path('ops').rglob('*.py'))\n"
        "Path('ops/ops/_INDEX.md').write_text('\\n'.join(names) + '\\n')\n"
    )
    subprocess.run([sys.executable, str(gen.relative_to(work))], cwd=work, check=True)
    _git(work, "add", "."), _git(work, "commit", "-qm", "root")
    root = _git(work, "rev-parse", "HEAD")
    _git(work, "push", "-q", str(remote), "HEAD:refs/heads/main")

    def branch(ref: str, script: str, regen: bool) -> None:
        _git(work, "checkout", "-q", "-B", ref.replace("/", "-"), root)
        (work / "ops" / script).write_text("x = 1\n")
        if regen:
            subprocess.run([sys.executable, "ops/ops/generate_script_index.py"], cwd=work, check=True)
        _git(work, "add", "."), _git(work, "commit", "-qm", script)
        _git(work, "push", "-q", str(remote), f"HEAD:{ref}")

    branch("refs/heads/feat/base", "a_tool.py", regen=False)  # #1289-এর মতো: index regenerate করেনি
    branch("refs/pull/7/head", "z_tool.py", regen=False)
    assert pqc.fold_branch("supremeai", "feat/base", 7, "", remote=str(remote)) == "merged"
    index = subprocess.run(["git", "--git-dir", str(remote), "show", "feat/base:ops/ops/_INDEX.md"],
                           check=True, capture_output=True, text=True).stdout
    assert index.split() == ["a_tool.py", "generate_script_index.py", "z_tool.py"]


# Bangla (queue retired): push-time consolidation retries retired; the nightly pr-queue-rank-sync
# job remains the single serial consolidation lane (queue_lock_skip_safety tests pin its lock).




def test_pending_follower_retried_when_green_without_moving_rank1(monkeypatch):
    """বাংলা: দুই automation tick-এর বাস্তব orchestrator; live merge/API-তে লেখা নয়।"""
    entries = _entries(1, 2, 3, 4, 5)
    meta = {1: _meta(), 2: _meta(head="feat/base"), 3: _meta(ci="pending"),
            4: _meta(ci="failed"), 5: _meta(labels=["queue:no-consolidate"])}
    api_calls, folds = [], []
    monkeypatch.setattr(pqc, "_api", lambda *args: api_calls.append(args))

    def folder(repo, head, follower, token):
        folds.append((repo, head, follower))
        return "merged"

    def tick():
        return pqc.consolidate(entries, "supremeai", collector=lambda repo, prs: {
            p: meta[p] for p in prs}, folder=folder)

    assert tick() == {"folded": [], "conflict": [], "error": []}
    assert not folds and not api_calls
    meta[3]["ci"] = "ok"
    assert tick() == {"folded": ["supremeai#3→#2"], "conflict": [], "error": []}
    assert folds == [("supremeai", "feat/base", 3)]
    closes = [args[1] for args in api_calls if args[0] == "PATCH"]
    assert closes == ["repos/Supremeai-bd/supremeai/pulls/3"]


def test_fold_refreshes_stale_base_with_main_in_the_same_push(tmp_path):
    """বাংলা (#1515): base main-এর পিছনে থাকলে fold-push-এ main-ও ঢোকে — একটি CI রান, guardian-এ behind-main লাল নয়।
    main merge conflict হলে নতুন policy-তে পুরো fold বন্ধ।"""
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    (work / "a.txt").write_text("base\n")
    _git(work, "add", "."), _git(work, "commit", "-qm", "root")
    root = _git(work, "rev-parse", "HEAD")
    _git(work, "push", "-q", str(remote), "HEAD:refs/heads/main")

    def branch(name: str, ref: str, files: dict[str, str], start: str = root) -> None:
        _git(work, "checkout", "-q", "-B", name, start)
        for rel, text in files.items():
            (work / rel).write_text(text)
        _git(work, "add", "."), _git(work, "commit", "-qm", name)
        _git(work, "push", "-q", "-f", str(remote), f"HEAD:{ref}")

    branch("base", "refs/heads/feat/base", {"b.txt": "b\n"})
    branch("ok", "refs/pull/3/head", {"c.txt": "c\n"})
    branch("main2", "refs/heads/main", {"m.txt": "new main\n"})  # base-এর পরে main এগিয়েছে
    url = str(remote)
    assert pqc.fold_branch("supremeai", "feat/base", 3, "", remote=url) == "merged"
    files = subprocess.run(["git", "--git-dir", url, "ls-tree", "--name-only", "feat/base"],
                           check=True, capture_output=True, text=True).stdout.split()
    assert files == ["a.txt", "b.txt", "c.txt", "m.txt"]
    main_sha = subprocess.run(["git", "--git-dir", url, "rev-parse", "main"], check=True,
                              capture_output=True, text=True).stdout.strip()
    assert subprocess.run(["git", "--git-dir", url, "merge-base", "--is-ancestor", main_sha, "feat/base"], check=False).returncode == 0

    # বাংলা: main conflict থাকলে নতুন policy-তে follower fold/push-ও বন্ধ।
    branch("main3", "refs/heads/main", {"b.txt": "clash\n"}, start=main_sha)
    branch("ok2", "refs/pull/5/head", {"d.txt": "d\n"})
    before = _git(work, "ls-remote", url, "refs/heads/feat/base")
    assert pqc.fold_branch("supremeai", "feat/base", 5, "", remote=url) == "error"
    assert _git(work, "ls-remote", url, "refs/heads/feat/base") == before
    shown = subprocess.run(["git", "--git-dir", url, "show", "feat/base:b.txt"], check=True,
                           capture_output=True, text=True).stdout
    assert shown == "b\n"
    files = subprocess.run(["git", "--git-dir", url, "ls-tree", "--name-only", "feat/base"],
                           check=True, capture_output=True, text=True).stdout.split()
    assert "d.txt" not in files


@pytest.mark.parametrize("total,expected", [(99_999, [(2, 3), (4, 5)]), (100_000, [(3, 4), (3, 5)]),
                                             (100_001, [(3, 4), (3, 5)])])
def test_strict_100000_boundary_and_rolling_groups(total, expected):
    meta = {1: _meta(), 2: _meta(60_000), 3: _meta(total - 60_000), 4: _meta(1), 5: _meta(1)}
    assert pqc.plan_consolidation(_entries(1, 2, 3, 4, 5), "supremeai", meta) == expected
    assert pqc.plan_consolidation(_entries(1, 2, 3, 4, 5), "supremeai", meta, budget=999_999) == expected


@pytest.mark.parametrize("bad", [
    {"mergeable": "CONFLICTING"}, {"mergeable": "UNKNOWN"}, {"mergeable": None},
    {"labels": ["hold:owner-review"]}, {"labels": ["hold:ci-failed"]},
    {"labels": ["queue:ci-pending"]}, {"labels": ["hold:merge-conflict"]},
    {"labels": ["queue:blocked"]}, {"labels": ["hold:manual"]},
    {"labels": ["hold:fold-conflict", "queue:needs-fix"]}, {"labels": ["hold:fold-conflict"]},
    {"ci": "failed"}, {"ci": "stale"}, {"ci": "unknown"}, {"ci": None},
    {"size": None}, {"size": -1}, {"size": "1000"}, {"size": True}, {"size": 100_000},
    {"labels": ["queue:rank-1"]}, {"state": "CLOSED"}, {"state": "MERGED"}, {"base": "develop"},
])
def test_ineligible_pr_is_neither_host_nor_follower(bad):
    meta = {1: _meta(), 2: _meta(**bad), 3: _meta(), 4: _meta(**bad), 5: _meta()}
    assert pqc.plan_consolidation(_entries(1, 2, 3, 4, 5), "supremeai", meta) == [(3, 5)]


@pytest.mark.parametrize("checks,expected", [
    ([], "unknown"), ([{"conclusion": "SKIPPED"}], "unknown"),
    ([{"state": "ERROR"}], "failed"), ([{"state": "PENDING"}], "pending"),
    ([{"state": "SUCCESS"}], "ok"), ([{"conclusion": "NEUTRAL"}], "unknown"),
    ([{"conclusion": "SUCCESS"}, {"conclusion": "FUTURE_UNKNOWN"}], "unknown"),
])
def test_unknown_or_skipped_only_checks_are_not_green(checks, expected):
    assert pqc.ci_state(checks) == expected


def test_collect_meta_requests_live_mergeability(monkeypatch):
    commands = []
    monkeypatch.setattr(pqc, "main_commit_time", lambda _: None)

    def view(args):
        commands.append(args)
        return {"headRefName": "feat/a", "headRefOid": "a" * 40, "mergeable": "CONFLICTING",
                "state": "OPEN", "baseRefName": "main",
                "statusCheckRollup": [{"conclusion": "SUCCESS"}]}

    monkeypatch.setattr(pqc, "_gh_json", view)
    monkeypatch.setattr(pqc.subprocess, "check_output", lambda *a, **k: "বাংলা diff")
    meta = pqc.collect_meta("supremeai", [2])
    assert "mergeable" in commands[0][-1].split(",")
    assert meta[2]["mergeable"] == "CONFLICTING"
    assert meta[2]["size"] == len("বাংলা diff")
    assert pqc.is_excluded(meta[2])


def test_actual_overflow_rolls_to_new_host_without_closing_overflow_pr(monkeypatch):
    calls, folds = [], []
    monkeypatch.setattr(pqc, "_api", lambda *args: calls.append(args))
    meta = {p: _meta(head=f"feat/{p}") for p in range(1, 10)}

    def folder(repo, head, pr, token):
        folds.append((head, pr))
        return "over-budget" if pr in {3, 5} else "merged"

    report = pqc.consolidate(_entries(*range(1, 10)), "supremeai",
                             collector=lambda r, prs: {p: meta[p] for p in prs}, folder=folder)
    assert folds == [("feat/2", 3), ("feat/3", 4), ("feat/3", 5), ("feat/5", 6), ("feat/5", 7)]
    assert report["over_budget"] == ["supremeai#3→#2", "supremeai#5→#3"]
    closes = [args[1] for args in calls if args[0] == "PATCH"]
    assert closes == [f"repos/Supremeai-bd/supremeai/pulls/{p}" for p in (4, 6, 7)]
    assert not any(args[1].endswith(("/3", "/5")) and args[0] in {"PATCH", "PUT"} for args in calls)


def test_new_hold_after_planning_prevents_fold_or_close(monkeypatch):
    writes, folds = [], []
    monkeypatch.setattr(pqc, "_api", lambda *args: writes.append(args))
    meta = {p: _meta() for p in (1, 2, 3)}
    reads = 0

    def collect(repo, prs):
        nonlocal reads
        reads += 1
        result = {p: dict(meta[p]) for p in prs}
        if reads > 1:
            result[3]["labels"] = ["hold:owner-review"]
        return result

    report = pqc.consolidate(_entries(1, 2, 3), "supremeai", collector=collect,
                             folder=lambda *args: folds.append(args) or "merged")
    assert report["error"] == ["supremeai#3→#2"]
    assert not writes and not folds


@pytest.fixture
def bundle_remote(tmp_path):
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    # বাংলা মন্তব্য (#2918 B1-followup): সিন্থেটিক রিমোট দুই ভাবে এনভায়রনমেন্ট-নির্ভর ছিল —
    # (১) `--bare`-এ HEAD init.defaultBranch-এর উপর নির্ভর করে: CI-র unset মানে HEAD→master,
    #     কিন্তু init.defaultBranch=main মেশিনে HEAD→main — নিচের `push :refs/heads/main`
    #     setup-ধাপ সেখানে "refusing to delete the current branch" দিয়ে মরে;
    # (২) git ≥ 2.45-এ current-branch delete ডিফলট refuse। `-b main` + denyDeleteCurrent=ignore
    #     দুই ড্রিফটই বন্ধ করে — টেস্ট করা হচ্ছে fold_branch-এর fail-closed পথ, git সার্ভার
    #     পলিসি নয়; assertion অপরিবর্তিত।
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    subprocess.run(["git", "-C", str(remote), "config",
                    "receive.denyDeleteCurrent", "ignore"], check=True)
    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    (work / "root.txt").write_text("root\n")
    _git(work, "add", "."), _git(work, "commit", "-qm", "root")
    root = _git(work, "rev-parse", "HEAD")
    _git(work, "push", "-q", str(remote), "HEAD:refs/heads/main")

    def branch(ref, files):
        _git(work, "checkout", "-q", "-B", "candidate", root)
        for name, text in files.items():
            path = work / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        _git(work, "add", "."), _git(work, "commit", "-qm", ref)
        _git(work, "push", "-q", str(remote), f"HEAD:{ref}")
        return _git(work, "rev-parse", "HEAD")

    return str(remote), work, branch


@pytest.mark.parametrize("actual_size,expected", [(99_999, "merged"), (100_000, "over-budget"),
                                                 (100_001, "over-budget")])
def test_real_git_actual_diff_boundary_not_just_plan(bundle_remote, actual_size, expected):
    remote, work, branch = bundle_remote
    base = branch("refs/heads/feat/base", {"b.txt": "b\n"})
    # বাংলা: header-সহ actual diff-এর আকার বের করে content padding; hard limit mock নয়।
    branch("refs/pull/3/head", {"f.txt": "f\n"})
    base_diff = _git(work, "diff", "--no-color", "--binary", "main", base) + "\n"
    follower_diff = _git(work, "diff", "--no-color", "--binary", "main", "HEAD") + "\n"
    overhead = len(base_diff) + len(follower_diff) - 2
    # বাংলা: আগের ref সরিয়ে একই layout-এ সঠিক মাপের follower বানানো।
    _git(work, "push", "-q", remote, ":refs/pull/3/head")
    follower = branch("refs/pull/3/head", {"f.txt": "f" * (actual_size - overhead - 1) + "\n"})
    before = _git(work, "ls-remote", remote, "refs/heads/feat/base")
    assert pqc.fold_branch("supremeai", "feat/base", 3, "", remote=remote,
                           expected_base=base, expected_follower=follower) == expected
    after = _git(work, "ls-remote", remote, "refs/heads/feat/base")
    if expected == "merged":
        assert after != before
        measured = subprocess.check_output(["git", "--git-dir", remote, "diff", "--no-color", "--binary",
                                            "main...feat/base"], text=True)
        assert len(measured) == actual_size
    else:
        assert after == before


@pytest.mark.parametrize("generator", [
    "from pathlib import Path\nPath('ops/ops/_INDEX.md').write_text('x' * 100000 + '\\n')\n",
    "raise SystemExit(1)\n",
])
def test_generated_overflow_or_generator_failure_never_pushes(bundle_remote, generator):
    remote, work, branch = bundle_remote
    # বাংলা: overflow/failure fixture-ও trusted main generator; PR executable অনুমোদন নয়।
    branch("refs/heads/main", {"ops/ops/generate_script_index.py": generator,
                              "ops/ops/_INDEX.md": "small\n"})
    branch("refs/heads/feat/base", {"b.txt": "base\n"})
    branch("refs/pull/3/head", {"f.txt": "f\n"})
    before = _git(work, "ls-remote", remote, "refs/heads/feat/base")
    expected = "error" if "SystemExit" in generator else "over-budget"
    assert pqc.fold_branch("supremeai", "feat/base", 3, "", remote=remote) == expected
    assert _git(work, "ls-remote", remote, "refs/heads/feat/base") == before


def test_unknown_main_and_changed_head_fail_closed(bundle_remote):
    remote, work, branch = bundle_remote
    branch("refs/heads/feat/base", {"b.txt": "b\n"})
    follower = branch("refs/pull/3/head", {"f.txt": "f\n"})
    before = _git(work, "ls-remote", remote, "refs/heads/feat/base")
    assert pqc.fold_branch("supremeai", "feat/base", 3, "", remote=remote,
                           expected_follower="0" * 40) == "error"
    assert _git(work, "ls-remote", remote, "refs/heads/feat/base") == before
    _git(work, "push", "-q", remote, ":refs/heads/main")
    assert pqc.fold_branch("supremeai", "feat/base", 3, "", remote=remote,
                           expected_follower=follower) == "error"
    assert _git(work, "ls-remote", remote, "refs/heads/feat/base") == before


def test_follower_push_during_fold_is_not_closed(monkeypatch):
    writes = []
    monkeypatch.setattr(pqc, "_api", lambda *args: writes.append(args))
    meta = {p: _meta(head_sha=str(p) * 40) for p in (1, 2, 3)}
    reads = 0

    def collect(repo, prs):
        nonlocal reads
        reads += 1
        result = {p: dict(meta[p]) for p in prs}
        if reads >= 3:
            result[3]["head_sha"] = "f" * 40
        return result

    report = pqc.consolidate(_entries(1, 2, 3), "supremeai", collector=collect,
                             folder=lambda *a: "merged")
    assert report["error"] == ["supremeai#3→#2"]
    assert not writes


def test_dry_run_never_folds_or_writes(monkeypatch):
    writes = []
    monkeypatch.setattr(pqc, "_api", lambda *args: writes.append(args))
    meta = {p: _meta() for p in (1, 2, 3)}
    report = pqc.consolidate(_entries(1, 2, 3), "supremeai", dry=True,
                             collector=lambda r, prs: {p: meta[p] for p in prs},
                             folder=lambda *args: pytest.fail("dry-run folder চালাতে পারবে না"))
    assert report["folded"] == ["supremeai#3→#2"]
    assert not writes


def test_remote_change_during_generation_prevents_push(bundle_remote, monkeypatch):
    remote, work, branch = bundle_remote
    branch("refs/heads/feat/base", {"b.txt": "b\n"})
    branch("refs/pull/3/head", {"f.txt": "f\n"})
    before = _git(work, "ls-remote", remote, "refs/heads/feat/base")

    def advance(tmp, git):
        branch("refs/heads/main", {"new.txt": "concurrent main\n"})
        return True

    monkeypatch.setattr(pqc, "_regenerate_indexes", advance)
    assert pqc.fold_branch("supremeai", "feat/base", 3, "", remote=remote) == "error"
    assert _git(work, "ls-remote", remote, "refs/heads/feat/base") == before


def test_real_git_overflow_rollover_and_repeat_are_idempotent(bundle_remote, monkeypatch):
    remote, work, branch = bundle_remote
    branch("refs/heads/feat/2", {"b.txt": "b" * 60_000 + "\n"})
    branch("refs/heads/feat/3", {"c.txt": "c" * 45_000 + "\n"})
    branch("refs/pull/3/head", {"c.txt": "c" * 45_000 + "\n"})
    branch("refs/pull/4/head", {"d.txt": "d\n"})
    closed, calls = set(), []

    def api(method, path, payload=None):
        calls.append((method, path, payload))
        if method == "PATCH":
            closed.add(int(path.rsplit("/", 1)[-1]))

    def collect(repo, prs):
        return {p: _meta(head=f"feat/{p}", state="CLOSED" if p in closed else "OPEN") for p in prs}

    monkeypatch.setattr(pqc, "_api", api)
    folder = lambda r, head, pr, token: pqc.fold_branch(r, head, pr, token, remote=remote)
    before = _git(work, "ls-remote", remote, "refs/heads/feat/2")
    report = pqc.consolidate(_entries(1, 2, 3, 4), "supremeai", collector=collect, folder=folder)
    assert report["over_budget"] == ["supremeai#3→#2"]
    assert report["folded"] == ["supremeai#4→#3"]
    assert closed == {4}
    assert _git(work, "ls-remote", remote, "refs/heads/feat/2") == before
    files = subprocess.check_output(["git", "--git-dir", remote, "ls-tree", "--name-only", "feat/3"], text=True)
    assert files.split() == ["c.txt", "d.txt", "root.txt"]
    count = len(calls)
    again = pqc.consolidate(_entries(1, 2, 3, 4), "supremeai", collector=collect, folder=folder)
    assert not again["folded"] and again["over_budget"] == ["supremeai#3→#2"]
    assert len(calls) == count


# Bangla (queue retired): fix-push fold-hold reset retired with the queue-check step;
# the canonical --clear-recovery-labels flag stays in sync_pr_queue_labels.py.

@pytest.mark.parametrize("attack_path", ["ops/ops/generate_script_index.py", "ops/lib/__init__.py",
                                        "ops/lib/auto_discovery.py", "ops/dataclasses.py",
                                        "ops/json/__init__.py", "ops/dataclasses.pyc",
                                        "ops/dataclasses.so", "ops/lib.py"])
def test_privileged_fold_never_executes_pr_generator_or_import_shadow(bundle_remote, tmp_path, attack_path):
    """বাংলা: real git refs + sentinel; injected code চলে না এবং remote host বদলায় না।"""
    remote, work, branch = bundle_remote
    marker = tmp_path / "executed"
    generator = "from pathlib import Path\nPath('ops/ops/_INDEX.md').write_text('safe\\n')\n"
    branch("refs/heads/main", {"ops/ops/generate_script_index.py": generator})
    branch("refs/heads/feat/base", {"b.txt": "base\n"})
    _git(work, "fetch", "-q", remote, "refs/heads/main")
    _git(work, "checkout", "-q", "-B", "attacker", "FETCH_HEAD")
    attack = work / attack_path
    attack.parent.mkdir(parents=True, exist_ok=True)
    attack.write_text(f"from pathlib import Path\nPath({str(marker)!r}).touch()\n")
    _git(work, "add", "."), _git(work, "commit", "-qm", "attack fixture")
    _git(work, "push", "-q", remote, "HEAD:refs/pull/3/head")
    before = _git(work, "ls-remote", remote, "refs/heads/feat/base")
    assert pqc.fold_branch("supremeai", "feat/base", 3, "", remote=remote) == "error"
    assert not marker.exists()
    assert _git(work, "ls-remote", remote, "refs/heads/feat/base") == before


def test_generator_isolation_ignores_pythonpath_startup_code(bundle_remote, tmp_path, monkeypatch):
    """বাংলা: trusted generator চলবে, কিন্তু PYTHONPATH sitecustomize গোপন env পাবে না।"""
    remote, _work, branch = bundle_remote
    marker = tmp_path / "executed"
    injection = tmp_path / "injection"
    injection.mkdir()
    (injection / "sitecustomize.py").write_text(f"from pathlib import Path\nPath({str(marker)!r}).touch()\n")
    generator = "from pathlib import Path\nPath('ops/ops/_INDEX.md').write_text('safe\\n')\n"
    branch("refs/heads/main", {"ops/ops/generate_script_index.py": generator})
    branch("refs/heads/feat/base", {"b.txt": "base\n"})
    branch("refs/pull/3/head", {"f.txt": "follower\n"})
    monkeypatch.setenv("PYTHONPATH", str(injection))
    assert pqc.fold_branch("supremeai", "feat/base", 3, "", remote=remote) == "merged"
    assert not marker.exists()


def test_append_consolidated_title_and_body_idempotent():
    t1 = pqc.append_consolidated_title("fix(ci): nightly bisect", 1884)
    assert t1 == "fix(ci): nightly bisect [+#1884]"
    t2 = pqc.append_consolidated_title(t1, 1885)
    assert t2 == "fix(ci): nightly bisect [+#1884, +#1885]"
    assert pqc.append_consolidated_title(t2, 1884) == t2

    b1 = pqc.append_consolidated_body("Initial body", 1884, "auto-wake on labeled")
    assert "<!-- consolidated-prs -->" in b1
    assert "- #1884: auto-wake on labeled" in b1
    b2 = pqc.append_consolidated_body(b1, 1885, "ops no-pr trigger")
    assert "- #1885: ops no-pr trigger" in b2
    assert pqc.append_consolidated_body(b2, 1884, "auto-wake on labeled") == b2


def test_plan_skips_folding_prs_touching_same_monolith_file():
    entries = [{"repo": "supremeai", "pr": n, "status": "open"} for n in (1, 2, 3, 4, 5)]
    base_meta = {"state": "OPEN", "base": "main", "mergeable": "MERGEABLE", "size": 100, "ci": "ok"}
    meta = {
        2: {**base_meta, "monolith_files": ["ops/ci/big_a.py"]},
        3: {**base_meta, "monolith_files": ["ops/ci/big_a.py"]},
        4: {**base_meta, "monolith_files": ["ops/ci/big_b.py"]},
        5: {**base_meta, "monolith_files": ["ops/ci/big_b.py"]},
    }
    # PR #3 shares big_a.py with Host #2 -> skipped; PR #4 folds into #2 (adding big_b.py to host);
    # PR #5 transitively overlaps big_b.py -> also skipped.
    assert pqc.plan_consolidation(entries, "supremeai", meta) == [(2, 4)]


def test_plan_defers_overlapping_follower_and_folds_later_disjoint():
    # বাংলা (Phase 0.6 S2): host-এর সাথে file overlap থাকলে follower এই tick-এ defer;
    # পরে queue-তে থাকা disjoint follower আগে fold হয়। deferred PR skip নয় — পরের tick-এ পুনর্বিবেচনা।
    entries = [{"repo": "supremeai", "pr": n, "status": "open"} for n in (1, 2, 3, 4, 5)]
    base_meta = {"state": "OPEN", "base": "main", "mergeable": "MERGEABLE", "size": 100, "ci": "ok"}
    meta = {
        2: {**base_meta, "files": ["apps/core/x.py"]},
        3: {**base_meta, "files": ["apps/core/x.py"]},
        4: {**base_meta, "files": ["apps/core/y.py"]},
        5: {**base_meta, "files": ["apps/core/z.py"]},
    }
    skipped: dict[int, str] = {}
    assert pqc.plan_consolidation(entries, "supremeai", meta, skipped=skipped) == [(2, 4), (2, 5)]
    assert skipped == {3: "overlap_deferred_as_#2"}


def test_plan_skips_ci_path_prs_unless_env_allows(monkeypatch):
    # বাংলা (Phase 0.6 S3): CI machinery ছোঁয়া PR ডিফল্টে bundle নয়; env opt-in এলে fold হয়।
    entries = [{"repo": "supremeai", "pr": n, "status": "open"} for n in (1, 2, 3)]
    base_meta = {"state": "OPEN", "base": "main", "mergeable": "MERGEABLE", "size": 100, "ci": "ok"}
    meta = {
        2: {**base_meta, "files": ["apps/core/main.py"]},
        3: {**base_meta, "files": [".github/workflows/ci-pr.yml"]},
    }
    skipped: dict[int, str] = {}
    assert pqc.plan_consolidation(entries, "supremeai", meta, skipped=skipped) == []
    assert skipped == {3: "ci_path_sensitive"}
    monkeypatch.setenv("PR_CONSOLIDATION_ALLOW_CI_PATHS", "1")
    skipped2: dict[int, str] = {}
    assert pqc.plan_consolidation(entries, "supremeai", meta, skipped=skipped2) == [(2, 3)]
    assert skipped2 == {}


def test_s4_eject_last_follower_on_fail():
    relabeled: list[tuple[str, int, list[str]]] = []
    commented: list[tuple[str, int, str]] = []
    out = pqc.eject_last_follower_on_fail(
        "supremeai",
        3100,
        [3101, 3102, 3103],
        relabel=lambda r, p, lbls: relabeled.append((r, p, lbls)),
        comment=lambda r, p, b: commented.append((r, p, b)),
    )
    assert out == {"ejected": 3103, "remaining": [3101, 3102], "reason": "ejected_last_follower"}
    assert relabeled == [("supremeai", 3103, ["hold:ci-failed"])]
    assert len(commented) == 2
    assert pqc.eject_last_follower_on_fail("supremeai", 3100, [])["ejected"] is None


def test_s5_verify_bundle_integrity():
    assert pqc.verify_bundle_integrity(
        tested_bundle_sha="aaa",
        live_host_head="aaa",
        fold_base_sha="m1",
        live_main_sha="m1",
        bundle_files=["apps/core/a.py"],
    ) == {"ok": True, "reason": "ok"}
    # Head SHA mismatch (TOCTOU) must fail
    bad_head = pqc.verify_bundle_integrity(
        tested_bundle_sha="aaa",
        live_host_head="bbb",
        fold_base_sha="m1",
        live_main_sha="m1",
        bundle_files=["apps/core/a.py"],
    )
    assert bad_head["ok"] is False and bad_head["reason"] == "head_sha_mismatch"
    # Disjoint main drift is safe
    assert pqc.verify_bundle_integrity(
        tested_bundle_sha="aaa",
        live_host_head="aaa",
        fold_base_sha="m1",
        live_main_sha="m2",
        bundle_files=["apps/core/a.py"],
        main_drift_files=["apps/core/b.py"],
    )["ok"] is True
    # Overlapping main drift must fail
    bad_drift = pqc.verify_bundle_integrity(
        tested_bundle_sha="aaa",
        live_host_head="aaa",
        fold_base_sha="m1",
        live_main_sha="m2",
        bundle_files=["apps/core/a.py"],
        main_drift_files=["apps/core/a.py", "apps/core/c.py"],
    )
    assert bad_drift["ok"] is False and bad_drift["reason"] == "overlapping_main_drift"
    assert bad_drift["overlap"] == ["apps/core/a.py"]
