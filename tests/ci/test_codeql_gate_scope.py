"""The CodeQL HIGH/CRITICAL gate must judge a PR by the files that PR changed, on every trigger.

2026-12-09 (#2002): the queue's Rank-1 wake re-runs the pipeline on the PR branch via
workflow_dispatch. That path had no changed-file scope, so about 50 pre-existing repo-wide findings
in files the PR never touched turned the gate red. These tests pin the scoping, and the fail-closed
diff, by running the job's real shell steps against a throwaway git repo.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def _codeql_steps() -> dict[str, dict]:
    wf = yaml.safe_load((ROOT / ".github/workflows/unified-pipeline.yml").read_text(encoding="utf-8"))
    return {step.get("name", ""): step for step in wf["jobs"]["codeql"]["steps"]}


def _repo(tmp_path: Path) -> Path:
    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    tmp_path.mkdir(parents=True, exist_ok=True)
    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@t"), git("config", "user.name", "t")
    (tmp_path / "old.py").write_text("x = 1\n")
    git("add", "."), git("commit", "-qm", "base")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    git("checkout", "-qb", "feature")
    (tmp_path / "new.py").write_text("y = 2\n")
    git("add", "."), git("commit", "-qm", "pr")
    return tmp_path


def _run_filter(repo: Path, tmp_path: Path, **env: str) -> dict[str, str]:
    out = tmp_path / "gh_output"
    out.write_text("")
    script = _codeql_steps()["Check if language files changed"]["run"].replace("${{ matrix.language }}", "python")
    subprocess.run(["bash", "-e", "-c", script], cwd=repo, check=True,
                   env={**os.environ, "GITHUB_OUTPUT": str(out), "DEFAULT_BRANCH": "main", "PR_BASE": "", **env})
    return dict(line.split("=", 1) for line in out.read_text().splitlines() if "=" in line)


def test_pr_branch_dispatch_is_scoped_like_a_pull_request(tmp_path):
    repo = _repo(tmp_path / "r")
    dispatch = _run_filter(repo, tmp_path, EVENT="workflow_dispatch", REF="refs/heads/feature")
    pull = _run_filter(repo, tmp_path, EVENT="pull_request", REF="refs/pull/7/merge", PR_BASE="main")
    assert dispatch == pull == {"scope_base": "main", "should_run": "true"}


def test_default_branch_dispatch_and_schedule_keep_the_full_scan(tmp_path):
    repo = _repo(tmp_path / "r")
    for event, ref in (("workflow_dispatch", "refs/heads/main"), ("schedule", "refs/heads/main")):
        assert _run_filter(repo, tmp_path, EVENT=event, REF=ref) == {"scope_base": "", "should_run": "true"}


def test_gate_scopes_by_the_filter_base_and_fails_closed_when_the_diff_fails():
    step = _codeql_steps()["Fail closed on HIGH or CRITICAL CodeQL findings"]
    assert step["env"]["SCOPE_BASE"] == "${{ steps.lang_filter.outputs.scope_base }}"
    run = step["run"]
    assert 'if [ -n "$SCOPE_BASE" ]' in run and "--changed-files-file" in run
    diff_line = next(line for line in run.splitlines() if "git diff" in line)
    assert "|| true" not in diff_line  # an empty list would silently block nothing


def test_new_code_budget_also_runs_on_the_queue_pr_branch_dispatch():
    wf = yaml.safe_load((ROOT / ".github/workflows/unified-pipeline.yml").read_text(encoding="utf-8"))
    # বাংলা (2026-12-10): budget প্রথম ঢেউয়ে (fatal-gate) সরেছে — governance-এ দ্বিতীয় কপি নেই
    job = next(j for j in wf["jobs"].values() if j.get("name") == "Tier 1: Cheap fatal syntax & workflow checks")
    gov = next(j for j in wf["jobs"].values() if j.get("name") == "Tier 1: Scoped governance & contracts")
    assert not any("new_code_budget_guard.py --check" in str(s.get("run", "")) for s in gov["steps"])
    assert job["steps"][0]["with"]["fetch-depth"] == 0  # merge-base চাই; না পেলে guard exit 2
    step = next(s for s in job["steps"] if s.get("name", "").startswith("New-code budget"))
    cond = step["if"]
    assert "needs.resolve-execution-tier.outputs.is_pr == 'true'" in cond
    assert "workflow_dispatch" in cond and "github.event.repository.default_branch" in cond  # not on main itself
    assert step["env"]["GITHUB_BASE_REF"] == "${{ needs.resolve-execution-tier.outputs.pr_base_ref || github.event.repository.default_branch }}"
