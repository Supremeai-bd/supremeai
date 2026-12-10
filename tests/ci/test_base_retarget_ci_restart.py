"""Base retarget-এ CI-হীন head পুনরুদ্ধার (#2053) — আসল workflow step, offline gh fixture।

বাংলা: #2053-এর base main → অন্য branch → main; মাঝের force-push pipeline-এর `branches: [main]` filter
দেখেনি, আর base change শুধু `edited`। নতুন head-এ শূন্য CI → consolidation/landing কখনো নয়।
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "pr-queue-controller.yml"
HEAD = "a" * 40

FAKE_GH = """
import json, os, sys
a = sys.argv[1:]
log = open(os.environ['CALL_LOG'], 'a')
if a[:2] == ['api', '-X']:
    log.write(' '.join(a[2:4]) + (' ' + a[5] if a[2] == 'PATCH' else '') + '\\n'); sys.exit(0)
path = a[1]
if '/actions/workflows/unified-pipeline.yml/runs' in path:
    assert '&event=pull_request&' in path and 'head_sha=' + os.environ['HEAD_SHA'] in path, path
    print(os.environ['TOTAL'])
elif '/pulls/' in path:
    print(os.environ['LIVE_HEAD'])
else:
    log.write('UNEXPECTED ' + ' '.join(a) + '\\n'); sys.exit(1)
"""


def _job():
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["ci-after-base-retarget"]


def _run(tmp_path, *, total="0", live_head=HEAD, token="pat"):
    step = _job()["steps"][0]
    log = tmp_path / "calls"
    fake = tmp_path / "gh"
    fake.write_text("#!" + sys.executable + "\n" + FAKE_GH)
    fake.chmod(0o755)
    env = {**os.environ, **{k: v for k, v in step["env"].items() if not v.startswith("${{")},
           "PATH": f"{tmp_path}:{os.environ['PATH']}", "CALL_LOG": str(log), "TOTAL": total,
           "LIVE_HEAD": live_head, "REPO": "fixture/repo", "PR_NUMBER": "9", "HEAD_SHA": HEAD,
           "GH_TOKEN": token, "SETTLE_SECONDS": "0"}
    out = subprocess.run(["bash", "-c", step["run"]], env=env, capture_output=True, text=True, check=True).stdout
    return (log.read_text().split("\n")[:-1] if log.exists() else []), out


def test_head_without_any_pull_request_ci_is_reopened_to_start_real_ci(tmp_path):
    calls, out = _run(tmp_path)
    assert calls == ["PATCH repos/fixture/repo/pulls/9 state=closed", "PATCH repos/fixture/repo/pulls/9 state=open",
                     "POST repos/fixture/repo/issues/9/comments"]
    assert "reopened" in out


@pytest.mark.parametrize("kwargs", [{"total": "1"}, {"live_head": "b" * 40}, {"live_head": ""}, {"token": ""}])
def test_never_touches_a_pr_that_has_ci_moved_on_or_lacks_a_push_token(tmp_path, kwargs):
    calls, _ = _run(tmp_path, **kwargs)
    assert calls == []


def test_only_base_retargets_to_main_on_same_repo_open_prs_trigger_it():
    job = _job()
    for clause in ("github.event.action == 'edited'", "github.event.changes.base",
                   "github.event.pull_request.base.ref == 'main'", "!github.event.pull_request.draft",
                   "github.event.pull_request.head.repo.full_name == github.repository",
                   "github.event.pull_request.state == 'open'"):
        assert clause in job["if"]
    assert job["permissions"] == {"contents": "read", "actions": "read"}
    assert "github.token" not in job["steps"][0]["env"]["GH_TOKEN"]  # বাংলা: GITHUB_TOKEN reopen CI চালায় না


def test_plain_title_edits_run_nothing_else():
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert workflow[True]["pull_request"]["types"] == ["labeled", "edited"]
    jobs = workflow["jobs"]
    assert "github.event.label.name == 'queue:rank-1'" in jobs["wake-rank1-on-labeled"]["if"]
    assert "pull_request_review" in jobs["release-owner-hold"]["if"]
    assert "workflow_run" in jobs["wake-rank1-if-skipped"]["if"]
    summary = jobs["warning-summary"]
    assert "github.event.action != 'edited'" in summary["if"] and "ci-after-base-retarget" in summary["needs"]
    assert json.dumps(summary["if"]).startswith('"always() && ')
