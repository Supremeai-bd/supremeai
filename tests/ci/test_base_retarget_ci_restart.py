"""Base retarget-এ CI-হীন head পুনরুদ্ধার (#2053) — এখন `pr-ci-dispatch` (#2220 ধাপ ৪খ)।

বাংলা: #2053-এর base main → অন্য branch → main; মাঝের force-push pipeline-এর `branches: [main]` filter
দেখেনি, আর base change শুধু `edited`। নতুন head-এ শূন্য CI → consolidation/landing কখনো নয়। আগে এর প্রতিকার
ছিল PAT দিয়ে close→reopen; এখন retarget ও নতুন head একই dispatcher-এ যায়, যা queue triage করে dispatch করে।
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "pr-queue-events.yml"
CONTROLLER = ROOT / ".github" / "workflows" / "pr-queue-controller.yml"
HEAD = "a" * 40

def _job():
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["pr-ci-dispatch"]


def test_retarget_and_new_heads_run_only_the_trusted_main_dispatcher():
    """বাংলা (#2220 ধাপ ৪খ): আগে base retarget-এ close→reopen (PAT) লাগত, কারণ unified-pipeline-এর `pull_request`
    trigger `edited` দেখত না। এখন trigger নেই — retarget ও নতুন head একই dispatcher-এ (trusted main, PR code নয়)।"""
    job = _job()
    checkout, step = job["steps"]
    assert checkout["uses"].startswith("actions/checkout@") and checkout["with"] == {
        "ref": "main", "persist-credentials": False}
    assert "scripts/ci/pr_ci_dispatch.py" in step["run"] and "--head-sha \"$HEAD_SHA\"" in step["run"]
    # বাংলা (২০২৬-১২-১২): PAT আগে — GITHUB_TOKEN-এর dispatch run শেষে `workflow_run` হয় না (controller মৃত ছিল);
    # PAT না থাকলে (Dependabot ইত্যাদি) GITHUB_TOKEN-এও dispatch চলে।
    assert step["env"]["GH_TOKEN"] == "${{ secrets.SELF_HEAL_PAT || secrets.SYNC_PAT || github.token }}"
    assert step["env"]["BEFORE_SHA"] == "${{ github.event.before }}"
    assert '"${before_args[@]}"' in step["run"] and "grep -q -- '\"--before\"' scripts/ci/pr_ci_dispatch.py" in step["run"]
    assert "${{" not in step["run"]  # বাংলা: expression শুধু env-এ (template injection নয়)
    # বাংলা: rollout-সেতু — trusted main-এ dispatcher না থাকলে সরাসরি PR-mode dispatch (PR branch, pinned head)
    bridge = step["run"].split("python3 -m pip", 1)[0]
    assert "[ ! -f scripts/ci/pr_ci_dispatch.py ]" in bridge and "exit 0" in bridge
    assert '--ref "$HEAD_REF"' in bridge and '-f pr_number="$PR_NUMBER" -f pr_head_sha="$HEAD_SHA"' in bridge
    assert step["env"]["HEAD_REF"] == "${{ github.event.pull_request.head.ref }}"


@pytest.mark.parametrize("clause", [
    "github.event.pull_request.state == 'open'", "!github.event.pull_request.draft",
    "github.event.pull_request.base.ref == 'main'",
    "github.event.pull_request.head.repo.full_name == github.repository",
])
def test_never_dispatches_for_closed_draft_fork_or_non_main_prs(clause):
    assert clause in _job()["if"]


def test_only_base_retargets_and_new_heads_trigger_it():
    job = _job()
    assert "(github.event.action == 'edited' && github.event.changes.base)" in job["if"]
    assert '["opened","synchronize","reopened","ready_for_review"]' in job["if"]
    assert job["permissions"] == {"contents": "read", "actions": "write", "pull-requests": "write", "issues": "write"}
    assert job["concurrency"] == {"group": "pr-ci-dispatch-${{ github.event.pull_request.number }}",
                                  "cancel-in-progress": True}


def test_plain_title_edits_run_nothing_else():
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert workflow[True]["pull_request"]["types"] == [
        "opened", "synchronize", "reopened", "ready_for_review", "labeled", "edited"]
    jobs = workflow["jobs"]
    # বাংলা: PR-event workflow-এ শুধু ২টি job; title/body edit বা অন্য label-এ দুটোই skip।
    assert set(jobs) == {"wake-rank1-on-labeled", "pr-ci-dispatch"}
    assert "github.event.label.name == 'queue:rank-1'" in jobs["wake-rank1-on-labeled"]["if"]
    assert "github.event.action == 'edited' &&" in jobs["pr-ci-dispatch"]["if"]
    unified = yaml.safe_load((ROOT / ".github" / "workflows" / "unified-pipeline.yml").read_text(encoding="utf-8"))
    assert "pull_request" not in unified[True]  # বাংলা: unified CI শুধু dispatch (Rank-1/Rank-2/admin hold)
    controller = yaml.safe_load(CONTROLLER.read_text(encoding="utf-8"))
    assert "pull_request" not in controller[True]
    assert "pull_request_review" in controller["jobs"]["release-owner-hold"]["if"]
    assert "workflow_run" in controller["jobs"]["wake-rank1-if-skipped"]["if"]
    # বাংলা: high-frequency controller-এ standalone warning-summary নেই (Step 2 consolidation; runbook L1).
    assert "warning-summary" not in controller["jobs"]


COMPLETION_FAKE = """
import json, os, sys
a = sys.argv[1:]
log = open(os.environ['CALL_LOG'], 'a')
if a[:2] == ['api', '-X']:
    log.write('POST ' + a[3] + '\\n'); sys.exit(0)
if a[:1] == ['api']:
    print('1'); sys.exit(0)
if a[:2] == ['run', 'view']:
    import subprocess  # real jq over the fixture jobs: the workflow's own filter is exercised
    jq = a[a.index('--jq') + 1]
    out = subprocess.run(['jq', '-r', jq], input=json.dumps({'jobs': json.loads(os.environ['JOBS'])}),
                         capture_output=True, text=True, check=True).stdout
    sys.stdout.write(out); sys.exit(0)
if a[:2] == ['pr', 'list']:
    print(os.environ['RANK_SHA']); sys.exit(0)
if a[:2] == ['run', 'rerun']:
    log.write('FULL\\n'); sys.exit(0)
log.write('UNEXPECTED ' + ' '.join(a) + '\\n')
"""


def _completion(tmp_path, jobs, rank_sha=HEAD):
    # বাংলা: jq GitHub runner-এ preinstalled; না থাকলে লাল (skip নয় — test_guard_gate নতুন skip নিষেধ করে)।
    assert shutil.which("jq"), "jq is required: the workflow's own jq filter is what this test exercises"
    job = yaml.safe_load(CONTROLLER.read_text(encoding="utf-8"))["jobs"]["wake-rank1-if-skipped"]
    fake = tmp_path / "gh"
    fake.write_text("#!" + sys.executable + "\n" + COMPLETION_FAKE)
    fake.chmod(0o755)
    log = tmp_path / "calls"
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "CALL_LOG": str(log), "RUN_ATTEMPT": "1",
           "RUN_ID": "7", "HEAD_SHA": HEAD, "RANK_SHA": rank_sha, "REPO": "fixture/repo",
           "JOBS": json.dumps(jobs), "CAN_CONSOLIDATE": "false"}
    subprocess.run(["bash", "-euo", "pipefail", "-c", job["steps"][0]["run"]], env=env, check=True,
                   capture_output=True, text=True, timeout=10)
    return log.read_text().split("\n")[:-1] if log.exists() else []


def _jobs(verify="success", landing="success", merge="skipped"):
    jobs = [{"name": "PR Verification", "conclusion": verify, "databaseId": 1},
            {"name": "PR Landing Decision", "conclusion": landing, "databaseId": 42}]
    return jobs + ([{"name": "Merge Verified PR", "conclusion": merge, "databaseId": 3}] if merge else [])


def test_completed_green_rank1_run_with_skipped_merge_reruns_only_landing(tmp_path):
    """বাংলা: hold-এর আগেই Approve (hold হয়নি) বা gate-এর সময় Rank-1 ছিল না — শুধু landing, full নয়।"""
    assert _completion(tmp_path, _jobs()) == ["POST repos/fixture/repo/actions/jobs/42/rerun"]


@pytest.mark.parametrize("jobs,rank_sha", [
    (_jobs(), "b" * 40), (_jobs(), ""), (_jobs(merge="success"), HEAD), (_jobs(merge=None), HEAD), (_jobs(landing="failure"), HEAD),
    (_jobs(verify="failure", landing="skipped"), HEAD),
])
def test_completion_waker_leaves_non_rank1_merged_or_red_runs_alone(tmp_path, jobs, rank_sha):
    assert _completion(tmp_path, jobs, rank_sha) == []
