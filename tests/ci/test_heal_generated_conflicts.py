"""The queue heals PR conflicts that sit only in generated files, and never touches real conflicts.

2026-12-09: #1999, #2001 and #2002 all went hold:merge-conflict on scripts/ops/_INDEX.md alone (the
generated header carries a timestamp and counts). These tests run the real healer against a local bare
remote, so the git behaviour itself is what is checked.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "ci"))
from workflow_split_support import unified_workflow  # noqa: E402 — unified umbrella + _ci-*.yml অংশ (একই রান)
_spec = importlib.util.spec_from_file_location("heal_generated_conflicts", ROOT / "scripts/ci/heal_generated_conflicts.py")
heal_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(heal_mod)

INDEX = "scripts/ops/_INDEX.md"


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd,
                          check=True, capture_output=True, text=True).stdout.strip()


def _write(root: Path, rel: str, text: str) -> None:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text)


def _setup(tmp_path: Path, *, real_conflict: bool = False) -> tuple[str, Path, str]:
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    work = tmp_path / "work"
    _git(tmp_path, "clone", "-q", str(remote), str(work))
    _write(work, INDEX, "> Last generated: T0 · 10 scripts\n")
    _write(work, "app.py", "x = 1\n")
    _git(work, "add", "."), _git(work, "commit", "-qm", "base"), _git(work, "push", "-q", "origin", "HEAD:main")
    _git(work, "checkout", "-qb", "feature")
    _write(work, INDEX, "> Last generated: T1 · 11 scripts\n")
    _write(work, "feature.py", "y = 2\n")
    if real_conflict:
        _write(work, "app.py", "x = 'feature'\n")
    _git(work, "add", "."), _git(work, "commit", "-qm", "pr"), _git(work, "push", "-q", "origin", "feature")
    head = _git(work, "rev-parse", "HEAD")
    _git(work, "checkout", "-q", "main")
    _write(work, INDEX, "> Last generated: T2 · 12 scripts\n")
    _write(work, "other.py", "z = 3\n")
    if real_conflict:
        _write(work, "app.py", "x = 'main'\n")
    _git(work, "add", "."), _git(work, "commit", "-qm", "main moves"), _git(work, "push", "-q", "origin", "main")
    return str(remote), work, head


def test_generated_only_conflict_is_healed_with_mains_copy_and_pushed(tmp_path):
    url, work, head = _setup(tmp_path)
    assert heal_mod.heal(url, "feature", head) == "healed"
    _git(work, "fetch", "-q", "origin")
    new_head = _git(work, "rev-parse", "origin/feature")
    assert _git(work, "merge-base", "--is-ancestor", head, new_head) == ""  # fast-forward, no history rewrite
    assert _git(work, "merge-base", "--is-ancestor", "origin/main", new_head) == ""  # main is merged in
    assert _git(work, "show", f"{new_head}:{INDEX}") == "> Last generated: T2 · 12 scripts"  # main's copy
    assert _git(work, "show", f"{new_head}:feature.py") == "y = 2"  # the PR's own work is intact


def test_a_real_conflict_is_never_touched(tmp_path):
    url, work, head = _setup(tmp_path, real_conflict=True)
    assert heal_mod.heal(url, "feature", head) == "real-conflict"
    _git(work, "fetch", "-q", "origin")
    assert _git(work, "rev-parse", "origin/feature") == head  # nothing pushed


def test_a_real_conflict_names_the_non_generated_paths(tmp_path, capsys):
    url, _work, head = _setup(tmp_path, real_conflict=True)
    assert heal_mod.heal(url, "feature", head) == "real-conflict"
    out = capsys.readouterr().out
    assert "non-generated conflicts: app.py" in out and INDEX not in out.split("conflicts:")[1]


def test_a_merge_failure_without_conflicts_is_an_error_not_a_real_conflict(tmp_path, capsys):
    # বাংলা: 2026-12-09 — CI-তে #2001 (শুধু _INDEX.md conflict) "real-conflict" দেখাচ্ছিল; merge ব্যর্থ হয়ে
    # কোনো conflict-ফাইল না থাকলে সেটা পরিবেশ-ত্রুটি — error বলতে হবে, এবং কারণ (URL/token ছাড়া) লগে আসবে।
    url, work, head = _setup(tmp_path)

    def run(argv, **kwargs):
        if "merge" in argv and "--no-ff" in argv:  # the URL carries the token in CI — it must never be logged
            return subprocess.CompletedProcess(argv, 1, "", f"fatal: could not fetch abc from promisor remote {url}")
        return subprocess.run(argv, **kwargs)

    assert heal_mod.heal(url, "feature", head, run=run) == "error"
    out = capsys.readouterr().out
    assert "merge failed without conflicted paths" in out and "promisor remote <repo-url>" in out
    assert url not in out
    _git(work, "fetch", "-q", "origin")
    assert _git(work, "rev-parse", "origin/feature") == head  # nothing pushed


def test_a_moved_head_is_left_for_the_next_tick(tmp_path):
    url, work, _head = _setup(tmp_path)
    assert heal_mod.heal(url, "feature", "0" * 40) == "error"
    _git(work, "fetch", "-q", "origin")
    assert _git(work, "rev-parse", "origin/feature") == _head


def test_candidates_are_open_same_repo_non_draft_and_dirty_only():
    def pr(n, **kw):
        base = {"number": n, "state": "open", "draft": False, "mergeable_state": "dirty",
                "head": {"ref": f"b{n}", "sha": "a" * 40, "repo": {"full_name": "o/r"}}}
        base.update(kw)
        return base
    prs = [pr(1), pr(2, draft=True), pr(3, mergeable_state="clean"), pr(4, state="closed"),
           pr(5, head={"ref": "x", "sha": "a" * 40, "repo": {"full_name": "fork/r"}}),
           # Right after a main push GitHub reports "unknown"/null (lazy mergeability). The first live run
           # skipped every conflicted PR because of this, so these must be tried (clean merges push nothing).
           pr(6, mergeable_state="unknown"), pr(7, mergeable_state=None), pr(8, mergeable_state="blocked")]
    assert [p["number"] for p in heal_mod.candidates(prs, "o/r")] == [1, 6, 7]


def test_settled_polls_until_github_finishes_computing_mergeability(monkeypatch):
    states = iter(["unknown", None, "dirty"])
    monkeypatch.setattr(heal_mod, "_gh_json", lambda path: {"number": 9, "mergeable_state": next(states)})
    monkeypatch.setattr(heal_mod.time, "sleep", lambda s: None)
    assert heal_mod._settled("o/r", 9)["mergeable_state"] == "dirty"


def test_a_clean_merge_pushes_nothing(tmp_path):
    url, work, _head = _setup(tmp_path)
    _git(work, "checkout", "-q", "-b", "fresh2", "origin/main")
    _write(work, "solo.py", "s = 1\n")
    _git(work, "add", "."), _git(work, "commit", "-qm", "solo"), _git(work, "push", "-q", "origin", "fresh2")
    solo = _git(work, "rev-parse", "HEAD")
    assert heal_mod.heal(url, "fresh2", solo) == "clean"
    _git(work, "fetch", "-q", "origin")
    assert _git(work, "rev-parse", "origin/fresh2") == solo


def test_pr_branch_dispatch_skips_the_index_check_like_the_pr_lane():
    spec = importlib.util.spec_from_file_location("run_all_guards", ROOT / "scripts/ci/run_all_guards.py")
    rag = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rag)
    assert rag.is_pr_lane({"GITHUB_EVENT_NAME": "pull_request"})
    assert rag.is_pr_lane({"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/feat/x"})
    assert not rag.is_pr_lane({"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main"})
    assert not rag.is_pr_lane({"GITHUB_EVENT_NAME": "schedule", "GITHUB_REF": "refs/heads/main"})
    assert not rag.is_pr_lane({})


def test_the_main_push_queue_job_runs_the_healer_before_label_sync():

    wf = unified_workflow()
    names = [s.get("name", "") for s in wf["jobs"]["auto-update-open-prs"]["steps"]]
    heal_i = next(i for i, n in enumerate(names) if n.startswith("Heal generated-file-only merge conflicts"))
    sync_i = next(i for i, n in enumerate(names) if n.startswith("Reconcile PR queue"))
    assert heal_i < sync_i
