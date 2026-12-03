"""Queue auto-consolidation — Rank 1 independent, Rank 3+ fold into Rank 2, rolling base, conflict hold."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

CI = Path(__file__).resolve().parents[2] / "scripts" / "ci"
sys.path.insert(0, str(CI))
import pr_queue_consolidation as pqc

_spec = importlib.util.spec_from_file_location("sync_pr_queue_labels_for_fold", CI / "sync_pr_queue_labels.py")
labels_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(labels_mod)


def _entries(*prs: int, repo: str = "supremeai") -> list[dict]:
    return [{"pr": pr, "repo": repo, "status": "open"} for pr in prs]


def _meta(size: int = 1000, **extra) -> dict:
    return {"head": extra.pop("head", "feat/x"), "fork": False, "draft": False, "author": "agent",
            "labels": [], "size": size, **extra}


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
    meta = {1: _meta(), 2: _meta(60_000), 3: _meta(25_000), 4: _meta(10_000), 5: _meta(4_000),
            6: _meta(labels=["queue:fold-conflict", "queue:needs-fix"]), 7: _meta(size=None)}
    plan = pqc.plan_consolidation(_entries(1, 2, 3, 4, 5, 6, 7), "supremeai", meta)
    # 2(60k)+3(25k)=85k ✓; +4(10k)>90k → 4 নতুন base; 5,6 → 4-এ; 7 (diff অজানা) → নিজেই base
    assert plan == [(2, 3), (4, 5), (4, 6)]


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
    assert report == {"folded": ["supremeai#3→#2"], "conflict": ["supremeai#4→#2"], "error": [], "refreshed": []}
    put = {path: payload["labels"] for method, path, payload in calls if method == "PUT"}
    assert put["repos/Supremeai-bd/supremeai/issues/3/labels"] == ["bug", "queue:consolidated"]
    assert put["repos/Supremeai-bd/supremeai/issues/4/labels"] == ["queue:fold-conflict", "queue:needs-fix"]
    assert ("PATCH", "repos/Supremeai-bd/supremeai/pulls/3", {"state": "closed"}) in calls
    assert not any(path.endswith("pulls/4") for _, path, _ in calls)  # conflict → কখনো বন্ধ নয়


def test_label_plan_drops_rank_for_fold_conflict_marker():
    entries = _entries(1, 2, 3)
    plan = labels_mod.build_label_plan(entries, {
        ("supremeai", 3): ["queue:fold-conflict", "queue:needs-fix"],
        ("supremeai", 2): [],
    })
    assert ("supremeai", 3) not in plan["set"]  # already exact: needs-fix + marker, no rank
    assert plan["set"][("supremeai", 2)] == ["queue:rank-2"]
    assert "queue:fold-conflict" in labels_mod.HOLD_LABELS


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
    assert pqc.ci_state([{"status": "COMPLETED", "conclusion": "CANCELLED"}]) == "ok"
    assert pqc.ci_state([{"status": "IN_PROGRESS"}, {"status": "COMPLETED", "conclusion": "FAILURE"}]) == "failed"
    assert pqc.ci_state(None) == "ok"


def test_red_followers_never_fold_but_red_rank2_stays_base():
    """বাংলা (#1293 + #1369 মালিকের সিদ্ধান্ত): লাল/pending/stale follower fold নয়; কিন্তু Rank 2 লাল হলেও base —
    নিচের সবুজ PR base-এ লাফ দেয় না (ক্রমিক queue-তে লাফ শুধু ক্রম ভাঙে)।"""
    meta = {1: _meta(), 2: _meta(ci="failed"), 3: _meta(ci="pending"), 4: _meta(), 5: _meta(ci="failed"),
            6: _meta(), 7: _meta(ci="stale")}
    # 2 লাল কিন্তু Rank 2 → base; 4,6 সবুজ → fold; 3 pending, 5 লাল, 7 stale → এই রানে নয়
    assert pqc.plan_consolidation(_entries(1, 2, 3, 4, 5, 6, 7), "supremeai", meta) == [(2, 4), (2, 6)]
    meta = {1: _meta(), 2: _meta(), 3: _meta(ci="pending"), 4: _meta(ci="failed")}
    assert pqc.plan_consolidation(_entries(1, 2, 3, 4), "supremeai", meta) == []


def test_live_1369_shape_red_rank2_with_green_rank4_folds_in_order():
    """বাংলা: 13:05Z-এর বাস্তব অবস্থা — #1457 লাল, #1458 লাল, #1459 লাল, #1460 সবুজ → আগে plan [] ছিল।"""
    meta = {0: _meta(), 1457: _meta(ci="failed"), 1458: _meta(ci="failed"), 1459: _meta(ci="failed"),
            1460: _meta()}
    assert pqc.plan_consolidation(_entries(0, 1457, 1458, 1459, 1460), "supremeai", meta) == [(1457, 1460)]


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


def test_stale_red_prs_get_branch_refresh_not_fold(monkeypatch):
    """বাংলা: stale-red (base বা follower) → update-branch; fresh red / Rank 1 / hold → নয়; এই রানের fold-base নয়।"""
    monkeypatch.setattr(pqc, "_api", lambda *args, **kwargs: None)
    meta = {1: _meta(ci="stale"), 2: _meta(head="feat/base", ci="stale", head_sha="b2"),
            3: _meta(ci="stale", head_sha="s3"), 4: _meta(ci="failed"), 5: _meta(),
            6: _meta(ci="stale", labels=["queue:no-consolidate"]), 7: _meta(ci="stale", head_sha="s7")}
    assert pqc.plan_refresh(_entries(*range(1, 8)), "supremeai", meta) == [2, 3, 7]
    assert pqc.plan_refresh(_entries(*range(1, 8)), "supremeai", meta, limit=1) == [2]
    refreshed, folds = [], []
    report = pqc.consolidate(
        _entries(*range(1, 8)), "supremeai",
        collector=lambda _r, prs: {p: meta[p] for p in prs},
        folder=lambda _r, head, pr, _t: folds.append((head, pr)) or "merged",
        refresher=lambda _r, pr, sha: refreshed.append((pr, sha)) or True,
    )
    assert folds == [("feat/base", 5)]
    # 2 এই রানে fold-base (push → CI এমনিতেই নতুন main-এ) → আলাদা update নয়
    assert refreshed == [(3, "s3"), (7, "s7")]
    assert report["refreshed"] == ["supremeai#3", "supremeai#7"]


def test_update_branch_is_race_safe_and_reports_failure(monkeypatch):
    calls = []

    class Res:
        def __init__(self, rc):
            self.returncode, self.stdout, self.stderr = rc, "", "merge conflict"

    monkeypatch.setattr(pqc.subprocess, "run", lambda cmd, **kw: calls.append(cmd) or Res(0))
    assert pqc.update_branch("supremeai", 9, "abc") is True
    assert calls[-1][-2:] == ["-f", "expected_head_sha=abc"] and "pulls/9/update-branch" in calls[-1][4]
    monkeypatch.setattr(pqc.subprocess, "run", lambda cmd, **kw: Res(1))
    assert pqc.update_branch("supremeai", 9, "abc") is False


def test_fold_regenerates_stale_generated_index(tmp_path):
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    gen = work / "scripts" / "ops" / "generate_script_index.py"
    gen.parent.mkdir(parents=True)
    gen.write_text(
        "from pathlib import Path\n"
        "names = sorted(p.name for p in Path('scripts').rglob('*.py'))\n"
        "Path('scripts/ops/_INDEX.md').write_text('\\n'.join(names) + '\\n')\n"
    )
    subprocess.run([sys.executable, str(gen.relative_to(work))], cwd=work, check=True)
    _git(work, "add", "."), _git(work, "commit", "-qm", "root")
    root = _git(work, "rev-parse", "HEAD")

    def branch(ref: str, script: str, regen: bool) -> None:
        _git(work, "checkout", "-q", "-B", ref.replace("/", "-"), root)
        (work / "scripts" / script).write_text("x = 1\n")
        if regen:
            subprocess.run([sys.executable, "scripts/ops/generate_script_index.py"], cwd=work, check=True)
        _git(work, "add", "."), _git(work, "commit", "-qm", script)
        _git(work, "push", "-q", str(remote), f"HEAD:{ref}")

    branch("refs/heads/feat/base", "a_tool.py", regen=False)  # #1289-এর মতো: index regenerate করেনি
    branch("refs/pull/7/head", "z_tool.py", regen=False)
    assert pqc.fold_branch("supremeai", "feat/base", 7, "", remote=str(remote)) == "merged"
    index = subprocess.run(["git", "--git-dir", str(remote), "show", "feat/base:scripts/ops/_INDEX.md"],
                           check=True, capture_output=True, text=True).stdout
    assert index.split() == ["a_tool.py", "generate_script_index.py", "z_tool.py"]


def test_nightly_retries_consolidation_from_live_queue_with_shared_lock():
    """বাংলা (#1369): push-এ pending follower nightly-তে নতুন main push ছাড়াই ফের চেষ্টা পায়।"""
    import shlex
    import yaml

    workflows = CI.parents[1] / ".github" / "workflows"
    ops = yaml.safe_load((workflows / "ops-maintenance.yml").read_text())
    unified = yaml.safe_load((workflows / "unified-pipeline.yml").read_text())
    job = ops["jobs"]["pr-queue-rank-sync"]
    assert "github.event_name == 'schedule'" in job["if"]
    commands = [shlex.split(s["run"]) for s in job["steps"]
                if "scripts/ci/sync_pr_queue_labels.py" in s.get("run", "")]
    assert len(commands) == 1
    assert {"--live-queue", "--consolidate"} <= set(commands[0])
    assert "--dry-run" not in commands[0]
    # বাংলা: push/nightly একই branch-এ একসঙ্গে fold বা labels লিখবে না।
    assert job["concurrency"] == unified["jobs"]["auto-update-open-prs"]["concurrency"]
    checkout = next(s for s in job["steps"] if s.get("uses", "").startswith("actions/checkout@"))
    assert checkout["with"]["ref"] == "main"
    assert checkout["with"]["persist-credentials"] is False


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

    assert tick() == {"folded": [], "conflict": [], "error": [], "refreshed": []}
    assert not folds and not api_calls
    meta[3]["ci"] = "ok"
    assert tick() == {"folded": ["supremeai#3→#2"], "conflict": [], "error": [], "refreshed": []}
    assert folds == [("supremeai", "feat/base", 3)]
    closes = [args[1] for args in api_calls if args[0] == "PATCH"]
    assert closes == ["repos/Supremeai-bd/supremeai/pulls/3"]


def test_fold_refreshes_stale_base_with_main_in_the_same_push(tmp_path):
    """বাংলা (#1515): base main-এর পিছনে থাকলে fold-push-এ main-ও ঢোকে — একটি CI রান, guardian-এ behind-main লাল নয়।
    main merge conflict করলে আগের মতো শুধু follower fold।"""
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    (work / "a.txt").write_text("base\n")
    _git(work, "add", "."), _git(work, "commit", "-qm", "root")
    root = _git(work, "rev-parse", "HEAD")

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

    # main base-এর সাথে conflict করলে main বাদ, follower তবুও fold
    branch("main3", "refs/heads/main", {"b.txt": "clash\n"}, start=main_sha)
    branch("ok2", "refs/pull/5/head", {"d.txt": "d\n"})
    assert pqc.fold_branch("supremeai", "feat/base", 5, "", remote=url) == "merged"
    shown = subprocess.run(["git", "--git-dir", url, "show", "feat/base:b.txt"], check=True,
                           capture_output=True, text=True).stdout
    assert shown == "b\n"
    files = subprocess.run(["git", "--git-dir", url, "ls-tree", "--name-only", "feat/base"],
                           check=True, capture_output=True, text=True).stdout.split()
    assert "d.txt" in files
