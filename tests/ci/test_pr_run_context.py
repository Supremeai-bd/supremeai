"""বাংলা (#2220 ধাপ ৪): unified-pipeline-এর PR context একক উৎস — pull_request ও Rank-1 dispatch একই output।

চুক্তি: dispatch-এ live PR open, head == input == run SHA, run PR branch-এ, base main, একই repo, mergeable +
merge commit — যেকোনো অমিলে ContextError (run লাল, অনুমান নয়)। workflow-এ কোনো job আর event payload পড়ে না।
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "ci"))

import pr_run_context as ctx

REPO = "Supremeai-bd/supremeai"
HEAD, BASE, MERGE = "a" * 40, "b" * 40, "c" * 40
WORKFLOW = ROOT / ".github" / "workflows" / "unified-pipeline.yml"


@pytest.fixture(autouse=True)
def _no_real_sleep(monkeypatch):
    monkeypatch.setattr(ctx.time, "sleep", lambda seconds: None)  # বাংলা: merge-commit polling offline-এ তাৎক্ষণিক


def _pr(**over):
    pr = {"number": 7, "state": "open", "draft": False, "mergeable": True, "merge_commit_sha": MERGE,
          "head": {"sha": HEAD, "ref": "feat/x", "repo": {"full_name": REPO}},
          "base": {"sha": BASE, "ref": "main"}, "labels": [{"name": "queue:rank-1"}, {"name": "x"}]}
    pr.update(over)
    return pr


def test_pull_request_payload_is_used_verbatim(tmp_path):
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"action": "synchronize", "pull_request": _pr()}))
    out = ctx.resolve({"GITHUB_EVENT_NAME": "pull_request", "GITHUB_EVENT_PATH": str(event),
                       "GITHUB_REPOSITORY": REPO, "GITHUB_SHA": MERGE}, api=lambda p: pytest.fail("no API"))
    assert out == {"is_pr": "true", "pr_number": "7", "pr_head_sha": HEAD, "pr_base_sha": BASE,
                   "pr_head_ref": "feat/x", "pr_base_ref": "main", "pr_same_repo": "true", "pr_draft": "false",
                   "pr_labels": "queue:rank-1,x", "pr_action": "synchronize", "tested_sha": MERGE}


def _live(pr, parents=(BASE, HEAD), live_base=BASE):
    """বাংলা: fake API — PR, base branch-এর live ref, আর test merge commit-এর parent।

    ২০২৬-১২-১২: `_merge_parents_current` এখন live base ref পড়ে (`base.sha` নয়),
    কারণ landing live main tip-এ merge করে আর GitHub-এর `base.sha` পুরোনো
    merge-base-ই থেকে যায় (#2235-এ প্রমাণিত)।
    """
    commit = {"parents": [{"sha": sha} for sha in parents]}
    ref = {"object": {"sha": live_base}}

    def api(path):
        if f"/commits/{MERGE}" in path:
            return commit
        if path.endswith("/git/ref/heads/main"):
            return ref
        return pr
    return api


def _dispatch(pr, *, number="7", head=HEAD, sha=HEAD, ref="refs/heads/feat/x", parents=(BASE, HEAD),
              live_base=BASE):
    return ctx.resolve({"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REPOSITORY": REPO, "GITHUB_SHA": sha,
                        "GITHUB_REF": ref, "INPUT_PR_NUMBER": number, "INPUT_PR_HEAD_SHA": head},
                       api=_live(pr, parents, live_base))


def test_dispatch_tests_the_live_merge_commit():
    out = _dispatch(_pr())
    assert out["is_pr"] == "true" and out["pr_action"] == "dispatch" and out["tested_sha"] == MERGE
    assert out["pr_head_sha"] == HEAD and out["pr_base_sha"] == BASE and out["pr_number"] == "7"


def test_stale_pr_base_sha_does_not_block_a_current_merge_commit():
    """বাংলা (২০২৬-১২-১২, #2235): GitHub-এর `base.sha` পুরোনো merge-base, কিন্তু
    merge commit ইতিমধ্যেই **live main tip**-এর উপর তৈরি — আগের কোড `base.sha`
    ধরায় প্রতিটি dispatch `merge_commit_stale`-এ মরত (PR কখনো CI চালাতে পারত না)।"""
    live_main = "d" * 40
    pr = _pr(base={"sha": BASE, "ref": "main"})  # base.sha = পুরোনো merge-base
    out = _dispatch(pr, parents=(live_main, HEAD), live_base=live_main)
    assert out["tested_sha"] == MERGE


def test_merge_commit_on_an_older_base_still_fails_closed():
    # বাংলা: সুরক্ষা-নেট অটুট — merge commit সত্যিই পুরোনো main-এ হলে লাল।
    live_main = "d" * 40
    with pytest.raises(ctx.ContextError, match="merge_commit_stale"):
        _dispatch(_pr(), parents=(BASE, HEAD), live_base=live_main)


@pytest.mark.parametrize(("pr", "kwargs", "reason"), [
    (_pr(state="closed"), {}, "pr_not_open"),
    (_pr(head={"sha": "d" * 40, "ref": "feat/x", "repo": {"full_name": REPO}}), {}, "head_moved"),
    (_pr(), {"sha": "e" * 40}, "run_not_on_pr_head"),
    (_pr(), {"ref": "refs/heads/main"}, "run_not_on_pr_branch"),
    (_pr(base={"sha": BASE, "ref": "release"}), {}, "not_targeting_main"),
    (_pr(head={"sha": HEAD, "ref": "feat/x", "repo": {"full_name": "fork/supremeai"}}), {}, "not_same_repo"),
    (_pr(mergeable=False), {}, "not_mergeable"),
    (_pr(merge_commit_sha=None), {}, "not_mergeable"),
    # বাংলা: GitHub merge commit এখনো পুরনো base-এ (main সরেছে) — polling শেষেও বাসি হলে লাল, পুরনো tree test নয়
    (_pr(), {"parents": ("d" * 40, HEAD)}, "merge_commit_stale"),
    (_pr(), {"parents": (BASE,)}, "merge_commit_stale"),
])
def test_dispatch_mismatch_fails_closed(pr, kwargs, reason):
    with pytest.raises(ctx.ContextError, match=reason):
        _dispatch(pr, **kwargs)


@pytest.mark.parametrize("kwargs", [{"number": "7; rm"}, {"head": "short"}])
def test_dispatch_inputs_are_validated(kwargs):
    with pytest.raises(ctx.ContextError, match="invalid"):
        _dispatch(_pr(), **kwargs)


def test_unknown_mergeable_is_polled_then_fails_closed():
    calls = []
    with pytest.raises(ctx.ContextError, match="not_mergeable"):
        ctx.dispatch_context(REPO, "7", HEAD, HEAD, "refs/heads/feat/x", sleep=calls.append, polls=3,
                             api=lambda p: _pr(mergeable=None))
    assert calls == [2, 2, 2]


@pytest.mark.parametrize("event", ["push", "schedule", "workflow_dispatch"])
def test_non_pr_runs(event):
    out = ctx.resolve({"GITHUB_EVENT_NAME": event, "GITHUB_SHA": MERGE, "INPUT_PR_NUMBER": ""})
    assert out["is_pr"] == "false" and out["tested_sha"] == MERGE and out["pr_number"] == ""


def test_main_writes_every_field(tmp_path, monkeypatch, capsys):
    out = tmp_path / "out"
    monkeypatch.setattr(ctx, "_gh_api", _live(_pr()))
    for key, value in {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REPOSITORY": REPO, "GITHUB_SHA": HEAD,
                       "GITHUB_REF": "refs/heads/feat/x", "INPUT_PR_NUMBER": "7", "INPUT_PR_HEAD_SHA": HEAD,
                       "GITHUB_OUTPUT": str(out)}.items():
        monkeypatch.setenv(key, value)
    assert ctx.main() == 0
    assert [line.split("=", 1)[0] for line in out.read_text().splitlines()] == list(ctx.FIELDS)
    # বাংলা: dispatch run-এর `pull_requests` খালি — tested base এই notice থেকে (`pr_ci_runs.tested_base`)
    assert f"::notice title=PR CI context::pr=7 head={HEAD} base={BASE} merge={MERGE}" in capsys.readouterr().out
    monkeypatch.setattr(ctx, "_gh_api", _live(_pr(state="closed")))
    assert ctx.main() == 1 and "::error::PR run context unverified" in capsys.readouterr().out


def test_workflow_jobs_read_only_the_normalized_context():
    text = WORKFLOW.read_text(encoding="utf-8")
    jobs = text.split("\njobs:\n", 1)[1]
    assert "github.event.pull_request" not in jobs and "github.base_ref" not in jobs and "github.head_ref" not in jobs
    wf = yaml.safe_load(text)
    tier = wf["jobs"]["resolve-execution-tier"]
    assert set(ctx.FIELDS) <= set(tier["outputs"])
    steps = tier["steps"]
    ids = [s.get("id") for s in steps]
    assert ids.index("pr-ctx") < min(i for i, s in enumerate(steps) if "steps.pr-ctx" in json.dumps(s))
    # বাংলা: PR mode (PR-mode dispatch) trusted main checkout — PR code privileged job-এ নয়
    assert steps[0]["with"]["ref"] == "${{ inputs.pr_number && 'main' || github.sha }}"
    inputs = wf[True]["workflow_dispatch"]["inputs"]
    assert inputs["pr_number"]["default"] == "" and inputs["pr_head_sha"]["default"] == ""
    for name, job in wf["jobs"].items():
        for step in job.get("steps") or []:
            if "actions/checkout" in str(step.get("uses")) and name != "render-heavy-gate":
                assert (step.get("with") or {}).get("ref"), f"{name}: dispatch would test the branch head, not the merge"


def test_manual_only_lanes_exclude_pr_mode_dispatch():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert not re.search(r"matrix\.shard == 'guards' && \(github\.event_name == 'schedule' \|\| "
                         r"github\.event_name == 'workflow_dispatch'\)", text)
    ops = (ROOT / ".github" / "workflows" / "_ci-ops-sync.yml").read_text(encoding="utf-8")
    assert "(github.event_name != 'pull_request' && inputs.is_pr != 'true')" in ops
