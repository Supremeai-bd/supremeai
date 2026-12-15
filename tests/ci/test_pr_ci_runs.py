"""PR CI run definition + Rank-1 dispatch (#2220 phase 4b) — offline fake GitHub.

বাংলা: `unified-pipeline.yml`-এ `pull_request` trigger নেই; PR CI = PR branch-এ PR-mode `workflow_dispatch`, run-name
`PR CI #<n> · <head>`। wake/reuse/landing/superseded/verified-tree সবাই `pr_ci_runs`-এর একই সংজ্ঞা নেয়।
"""

from __future__ import annotations

from pathlib import Path
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "ci"))

import pr_ci_runs as runs  # noqa: E402

REPO = "Supremeai-bd/supremeai"
HEAD, BASE, OTHER = "a" * 40, "b" * 40, "c" * 40


def _dispatch_run(number=7, head=HEAD, title=None, **over):
    return {"id": 50, "event": "workflow_dispatch", "head_sha": head,
            "display_title": title if title is not None else runs.run_name(number, head), **over}


def test_workflow_run_name_is_the_python_definition():
    # Bangla (queue retired): PR-mode dispatch retired - the unified run-name is the
    # push message (or workflow name); runs.run_name stays the SSOT for wake tooling.
    wf = yaml.safe_load((ROOT / ".github/workflows/unified-pipeline.yml").read_text(encoding="utf-8"))
    assert wf["run-name"] == "${{ github.event.head_commit.message || github.workflow }}"
    assert runs.run_name(7, HEAD) == f"PR CI #7 · {HEAD}"
    assert "pull_request" not in wf[True]
    assert "pr_number" not in str(wf[True]["workflow_dispatch"].get("inputs", {}))


@pytest.mark.parametrize(("run", "number", "expected"), [
    ({"event": "pull_request", "head_sha": HEAD}, None, True),
    ({"event": "pull_request", "pull_requests": [{"number": 7}]}, 7, True),
    ({"event": "pull_request", "pull_requests": [{"number": 8}]}, 7, False),
    (_dispatch_run(), 7, True),
    (_dispatch_run(), None, True),
    (_dispatch_run(number=8), 7, False),
    (_dispatch_run(title="manual run"), None, False),  # বাংলা: হাতে-চালানো dispatch PR CI নয়
    (_dispatch_run(title=f"PR CI #7 · {OTHER}"), 7, False),  # বাংলা: নামের head ≠ run-এর head
    ({"event": "push", "head_sha": HEAD, "display_title": runs.run_name(7, HEAD)}, None, False),
    ("not a run", None, False),
])
def test_is_pr_run(run, number, expected):
    assert runs.is_pr_run(run, number) is expected


def test_pr_runs_filters_client_side_and_keeps_order():
    payload = {"workflow_runs": [{"id": 1, "event": "push", "head_sha": HEAD}, _dispatch_run(id=2),
                                 {"id": 3, "event": "pull_request", "head_sha": OTHER},
                                 {"id": 4, "event": "pull_request", "head_sha": HEAD}]}
    assert [r["id"] for r in runs.pr_runs(payload)] == [2, 3, 4]
    assert [r["id"] for r in runs.pr_runs(payload, 7, HEAD)] == [2, 4]
    assert runs.pr_runs(None) == runs.pr_runs({"workflow_runs": None}) == []


def test_runs_path_has_no_event_filter():
    path = runs.runs_path(REPO, head_sha=HEAD, branch="feature/x", status="completed", per_page=3)
    assert path == (f"repos/{REPO}/actions/workflows/unified-pipeline.yml/runs?head_sha={HEAD}"
                    "&branch=feature%2Fx&status=completed&per_page=3")
    assert "event=" not in path


class Api:
    def __init__(self, pr=None, workflow_runs=(), refuse=False, annotations=()):
        self.pr = {"state": "open", "draft": False,
                   "head": {"sha": HEAD, "ref": "feature/x", "repo": {"full_name": REPO}}} if pr is None else pr
        self.workflow_runs, self.refuse, self.annotations, self.writes = list(workflow_runs), refuse, annotations, []

    def __call__(self, *args, payload=None, check=True):
        if args[0] == "-X":
            self.writes.append((args[1], args[2], payload))
            return None if self.refuse else {}
        if args[0].endswith("/pulls/7"):
            return self.pr
        if "/runs?" in args[0]:
            return {"workflow_runs": self.workflow_runs}
        if "/annotations" in args[0]:
            return list(self.annotations)
        raise AssertionError(args)


def test_dispatch_targets_the_pr_branch_with_pr_inputs():
    api = Api()
    assert runs.dispatch_pr_ci(REPO, 7, api=api, expected_head=HEAD) == "dispatched"
    assert api.writes == [("POST", f"repos/{REPO}/actions/workflows/unified-pipeline.yml/dispatches",
                           {"ref": "feature/x", "inputs": {"pr_number": "7", "pr_head_sha": HEAD}})]


@pytest.mark.parametrize(("pr", "kwargs", "expected"), [
    ({"state": "closed"}, {}, "skip:not_open_or_draft"),
    ({"draft": True}, {}, "skip:not_open_or_draft"),
    ({"head": {"sha": HEAD, "ref": "x", "repo": {"full_name": "fork/supremeai"}}}, {}, "skip:fork"),
    ({}, {"expected_head": OTHER}, "skip:head_moved"),
    ({"head": {"sha": "short", "ref": "x", "repo": {"full_name": REPO}}}, {}, "skip:head_moved"),
    ({}, {"dry": True}, "dry:dispatch"),
])
def test_dispatch_never_runs_for_unsafe_or_moved_prs(pr, kwargs, expected):
    api = Api()
    api.pr = {**api.pr, **pr}
    assert runs.dispatch_pr_ci(REPO, 7, api=api, **kwargs) == expected
    assert api.writes == []


def test_refused_dispatch_is_reported_not_hidden():
    assert runs.dispatch_pr_ci(REPO, 7, api=Api(refuse=True)) == "dispatch_refused"


@pytest.mark.parametrize("status", ["in_progress", "queued", "pending", "waiting", "requested"])
def test_dispatch_skips_when_same_head_run_is_already_active(status):
    api = Api(workflow_runs=[_dispatch_run(status=status)])
    assert runs.dispatch_pr_ci(REPO, 7, api=api, expected_head=HEAD) == "skip:already_running"
    assert api.writes == []


def test_dispatch_allows_when_same_head_run_is_completed():
    api = Api(workflow_runs=[_dispatch_run(status="completed", conclusion="failure")])
    assert runs.dispatch_pr_ci(REPO, 7, api=api, expected_head=HEAD) == "dispatched"
    assert len(api.writes) == 1


@pytest.mark.parametrize(("workflow_runs", "expected", "writes"), [
    ([], "dispatched", 1),
    ([_dispatch_run(status="in_progress")], "running", 0),
    ([_dispatch_run(status="completed")], "rerun_full", 1),
    ([_dispatch_run(title="manual", status="completed")], "dispatched", 1),
])
def test_wake_reruns_a_finished_pr_run_or_dispatches_a_missing_one(workflow_runs, expected, writes):
    api = Api(workflow_runs=workflow_runs)
    assert runs.wake_pr_ci(REPO, 7, HEAD, api=api) == expected
    assert len(api.writes) == writes
    if expected == "rerun_full":
        assert api.writes[0][1] == f"repos/{REPO}/actions/runs/50/rerun"


TIER = {"id": 9, "name": "Tier 1: 4-Level Runner Hierarchy Preflight (<10s)"}


def test_tested_base_reads_pull_request_payload_or_the_dispatch_notice():
    legacy = {"event": "pull_request", "head_sha": HEAD, "pull_requests": [{"number": 7, "base": {"sha": BASE}}]}
    assert runs.tested_base(REPO, legacy, [], 7, api=Api()) == BASE
    notice = runs.context_notice("7", HEAD, BASE, OTHER)
    assert notice == f"::notice title=PR CI context::pr=7 head={HEAD} base={BASE} merge={OTHER}"
    api = Api(annotations=[{"message": "unrelated"}, {"message": notice.split("::", 2)[2]}])
    assert runs.tested_base(REPO, _dispatch_run(), [TIER], 7, api=api) == BASE


@pytest.mark.parametrize(("run", "jobs", "annotations"), [
    (_dispatch_run(), [], []),  # বাংলা: tier job নেই
    (_dispatch_run(), [TIER], []),  # বাংলা: notice নেই
    (_dispatch_run(), [TIER], [{"message": f"pr=8 head={HEAD} base={BASE} merge={OTHER}"}]),
    (_dispatch_run(), [TIER], [{"message": f"pr=7 head={OTHER} base={BASE} merge={OTHER}"}]),
    (_dispatch_run(title="manual"), [TIER], [{"message": f"pr=7 head={HEAD} base={BASE} merge={OTHER}"}]),
])
def test_unknown_tested_base_is_never_guessed(run, jobs, annotations):
    assert runs.tested_base(REPO, run, jobs, 7, api=Api(annotations=annotations)) is None
