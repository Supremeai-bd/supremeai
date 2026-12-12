"""Rank-1 labeled waker touches only landable (pull_request) runs — and never re-runs full CI needlessly.

বাংলা (#2024): শুধু pull_request-event unified run land করে। labeled waker আগে event-নির্বিশেষে সর্বশেষ
run দেখত — চলমান workflow_dispatch-কে "already running" ধরত, তার rerun করত, বা নতুন dispatch করত;
কোনোটাই merge করে না। মালিকের নিয়ম (২০২৬-১২-১০): branch update না হলে full rerun নয় — একই head-এ
full CI সবুজ থাকলে শুধু `PR Landing Decision` job। আসল workflow step চালানো হয়, gh সম্পূর্ণ offline fixture।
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
WORKFLOWS = ROOT / ".github" / "workflows"
MAIN = "m" * 40
HEAD = "a" * 40
GREEN = [{"id": 71, "name": "PR Verification", "status": "completed", "conclusion": "success"},
         {"id": 72, "name": "PR Landing Decision", "status": "completed", "conclusion": "success"}]
WAITING = [{"id": 71, "name": "PR Verification", "status": "completed", "conclusion": "skipped"},
           {"id": 72, "name": "PR Landing Decision", "status": "completed", "conclusion": "skipped"}]
RED = [{"id": 71, "name": "PR Verification", "status": "completed", "conclusion": "failure"},
       {"id": 72, "name": "PR Landing Decision", "status": "completed", "conclusion": "skipped"}]

FAKE_GH = """
import json, os, sys
a = [x for x in sys.argv[1:] if x != '--include']  # বাংলা: owner_api status-এর জন্য --include দেয়
log = open(os.environ['CALL_LOG'], 'a')
if a[:3] == ['api', '-X', 'POST']:
    log.write('POST ' + a[3] + '\\n'); print('{}'); sys.exit(0)
if a[:3] == ['api', '-X', 'PUT']:
    body = json.loads(sys.stdin.read() or '{}') if '--input' in a else {}
    log.write('PUT ' + a[3] + ' ' + json.dumps(body, sort_keys=True) + '\\n'); print('{}'); sys.exit(0)
if a[:1] != ['api']:
    log.write('UNEXPECTED ' + ' '.join(a) + '\\n'); sys.exit(1)
path = a[1]
if '/actions/workflows/' in path:
    assert 'event=' not in path, path  # বাংলা (#2220 ধাপ ৪খ): client-side `pr_ci_runs` filter
    runs = [{'event': 'pull_request', 'head_sha': os.environ['HEAD_SHA'], **r} for r in json.loads(os.environ['RUNS'])]
    print(json.dumps({'workflow_runs': runs}))
elif path.endswith('/jobs?per_page=100'):
    print(json.dumps({'jobs': json.loads(os.environ['JOBS'])}))
elif path.endswith('/git/ref/heads/main'):
    print(json.dumps({'object': {'sha': os.environ['MAIN']}}))
elif '/pulls/' in path:
    print(json.dumps({'state': 'open', 'draft': False, 'base': {'sha': os.environ['BASE']},
                      'head': {'sha': os.environ['LIVE_HEAD'], 'ref': 'feature/x', 'repo': {'full_name': 'fixture/repo'}},
                      'mergeable_state': os.environ['STATE']}))
else:
    log.write('UNEXPECTED ' + path + '\\n'); sys.exit(1)
"""


def _run_step(tmp_path, runs, jobs=(), *, base=MAIN, state="clean", live_head=HEAD):
    job = yaml.safe_load((WORKFLOWS / "pr-queue-events.yml").read_text())["jobs"]["wake-rank1-on-labeled"]
    step = next(s for s in job["steps"] if s.get("name") == "Rerun or dispatch unified-pipeline for newly ranked-1 PR")
    assert set(step["env"]) == {"GH_TOKEN", "REPO", "PR_NUMBER", "HEAD_SHA"}
    log = tmp_path / "calls"
    fake = tmp_path / "gh"
    fake.write_text("#!" + sys.executable + "\n" + FAKE_GH)
    fake.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "CALL_LOG": str(log),
           "RUNS": json.dumps(runs), "JOBS": json.dumps(list(jobs)), "MAIN": MAIN, "BASE": base,
           "STATE": state, "LIVE_HEAD": live_head, "REPO": "fixture/repo", "PR_NUMBER": "9",
           "HEAD_SHA": HEAD, "GH_TOKEN": "x"}
    out = subprocess.run(["bash", "-c", step["run"]], env=env, capture_output=True, text=True,
                         check=True, cwd=ROOT).stdout
    return (log.read_text().split("\n")[:-1] if log.exists() else []), out


@pytest.mark.parametrize("runs,jobs,expected", [
    # বাংলা (#2220 ধাপ ৪খ): non-Rank-1 head আর WAITING run পায় না — Rank-1 label-এর মুহূর্তেই PR-mode dispatch
    ([], [], ["POST repos/fixture/repo/actions/workflows/unified-pipeline.yml/dispatches"]),
    # বাংলা: PR-mode dispatch run (`PR CI #9 · <head>`) — pull_request run-এর মতোই land করে
    ([{"id": 55, "event": "workflow_dispatch", "display_title": f"PR CI #9 · {HEAD}", "status": "completed",
       "conclusion": "success"}], GREEN, ["POST repos/fixture/repo/actions/jobs/72/rerun"]),
    # বাংলা: হাতে-চালানো (PR CI নামহীন) dispatch run PR CI নয় → dispatch
    ([{"id": 56, "event": "workflow_dispatch", "display_title": "manual", "status": "completed",
       "conclusion": "success"}], GREEN, ["POST repos/fixture/repo/actions/workflows/unified-pipeline.yml/dispatches"]),
    # বাংলা: একই head-এ full CI সবুজ → পুরো run নয়, শুধু landing job (+dependents)
    ([{"id": 51, "status": "completed", "conclusion": "success"}], GREEN,
     ["POST repos/fixture/repo/actions/jobs/72/rerun"]),
    # বাংলা: head কেবল WAITING run পেয়েছিল — full CI কখনো চলেনি, তাই পুরো run সত্যিই দরকার
    ([{"id": 51, "status": "completed", "conclusion": "success"}], WAITING,
     ["POST repos/fixture/repo/actions/runs/51/rerun"]),
    # বাংলা: আসল CI চলছে (landing এখনো চলেনি) — সেই run নিজেই land করবে, অপেক্ষাও নয়
    ([{"id": 52, "status": "in_progress", "conclusion": None}],
     [dict(GREEN[0], status="in_progress", conclusion=None), dict(GREEN[1], status="queued", conclusion=None)], []),
    ([{"id": 53, "status": "completed", "conclusion": "failure"}], RED, []),
    # বাংলা (#2024): verification সবুজ কিন্তু run লাল (landing ব্যর্থ) — নতুন commit/approval ছাড়া auto-rerun নয়
    ([{"id": 54, "status": "completed", "conclusion": "failure"}],
     [GREEN[0], dict(GREEN[1], conclusion="failure")], []),
])
def test_labeled_waker_only_touches_pull_request_runs_and_prefers_landing_only(tmp_path, runs, jobs, expected):
    calls, _ = _run_step(tmp_path, runs, jobs)
    assert calls == expected


@pytest.mark.parametrize("base,state", [("o" * 40, "clean"), (MAIN, "behind")])
@pytest.mark.parametrize("jobs", [GREEN, WAITING])
def test_stale_base_updates_the_branch_and_never_reruns_the_stale_run(tmp_path, base, state, jobs):
    """বাংলা (২০২৬-১২-১০, #2061): base পুরোনো হলে landing-only rerun `pr_base_changed`-এ লাল হতো, আর পুরো
    run-এর rerun-ও পুরনো event payload (পুরনো base) নিয়েই চলে — guardian-এ নিশ্চিত লাল, সব job নষ্ট।
    একমাত্র অর্থবহ কাজ update-branch (নতুন head → নতুন run; disjoint হলে base-refresh reuse)।"""
    calls, _ = _run_step(tmp_path, [{"id": 51, "status": "completed", "conclusion": "success"}], jobs,
                         base=base, state=state)
    assert calls == ["PUT repos/fixture/repo/pulls/9/update-branch " + json.dumps({"expected_head_sha": HEAD})]


def test_moved_head_is_left_to_its_own_push_ci(tmp_path):
    calls, out = _run_step(tmp_path, [{"id": 51, "status": "completed", "conclusion": "success"}], GREEN,
                           live_head="b" * 40)
    assert calls == [] and "head moved" in out


def test_waker_runs_the_trusted_main_checkout():
    job = yaml.safe_load((WORKFLOWS / "pr-queue-events.yml").read_text())["jobs"]["wake-rank1-on-labeled"]
    checkout = job["steps"][0]
    assert checkout["uses"].startswith("actions/checkout@") and checkout["with"]["ref"] == "main"
    assert checkout["with"]["persist-credentials"] is False
