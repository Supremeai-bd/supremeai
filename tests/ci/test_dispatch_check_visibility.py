"""PR CI dispatch runs are invisible to GitHub's PR rollup (#2220 phase 4b gap) — offline fakes.

বাংলা: ২০২৬-১২-১২ মাপা — #2225-এর PR CI (dispatch) তিনবার Tier-1-এ লাল, অথচ PR-এর `statusCheckRollup`-এ শুধু
queue-event check; queue লাল দেখেনি, `hold:ci-failed` তুলে দিয়ে PR-টিকে Rank 1-এ বসিয়ে রেখেছিল (পুরো queue থামা)।
আর #2232-এ তিনটি required check run-এ সবুজ, তবু PR `BLOCKED` — dispatch check required হিসেবে গোনা হয় না।
দুই সমাধান: (১) queue head-এর dispatch run-এর job rollup-এ জোড়ে; (২) `required-checks-bridge` job ফলগুলো commit
status হিসেবে PR head-এ লেখে।
"""

from __future__ import annotations

import json
from pathlib import Path
import sys

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "ci"))

import pr_ci_runs as runs  # noqa: E402
from scripts.ci import sync_pr_queue_labels as queue  # noqa: E402
from scripts.ci.pr_github_status_labels import ci_failure_state  # noqa: E402

REPO = "Supremeai-bd/supremeai"
HEAD = "a" * 40
REQUIRED = ("Tier 1: Cheap fatal syntax & workflow checks", "PR Verification", "PR Landing Decision")


def _fake_api(run_event="workflow_dispatch", fatal="failure"):
    run = {"id": 9, "event": run_event, "head_sha": HEAD, "status": "completed",
           "display_title": runs.run_name(2225, HEAD) if run_event == "workflow_dispatch" else "x"}
    jobs = [{"name": REQUIRED[0], "status": "completed", "conclusion": fatal,
             "html_url": f"https://github.com/{REPO}/actions/runs/9/job/1"},
            {"name": "Analyze (python)", "status": "in_progress", "conclusion": None, "html_url": ""}]

    def api(endpoint, **_):
        if "/actions/workflows/" in endpoint:
            return {"workflow_runs": [run]}
        if endpoint.endswith("/jobs?per_page=100"):
            return {"jobs": jobs}
        raise AssertionError(endpoint)
    return api


def test_dispatch_jobs_become_rollup_rows():
    rows = runs.dispatch_check_rows(REPO, 2225, HEAD, api=_fake_api())
    assert rows[0] == {"name": REQUIRED[0], "status": "COMPLETED", "conclusion": "FAILURE",
                       "detailsUrl": f"https://github.com/{REPO}/actions/runs/9/job/1"}
    assert rows[1]["status"] == "IN_PROGRESS" and rows[1]["conclusion"] == ""
    # বাংলা: পুরনো pull_request run আগে থেকেই rollup-এ — দ্বিগুণ নয়
    assert runs.dispatch_check_rows(REPO, 2225, HEAD, api=_fake_api(run_event="pull_request")) == []


def test_red_dispatch_run_is_a_real_ci_failure_for_the_queue(monkeypatch):
    calls = []

    def gh(args, **_):
        calls.append(args)
        return json.dumps(_fake_api()(args[1]))
    monkeypatch.setattr(queue, "_gh", gh)
    rollup = [{"name": "Queue triage & dispatch PR CI", "status": "COMPLETED", "conclusion": "SUCCESS"}]
    # বাংলা: GitHub-এর rollup একা — লাল দেখা যায় না (আগের বাগ)
    assert ci_failure_state(rollup) == (False, False)
    info = queue._with_dispatch_jobs("supremeai", 2225, {"headRefOid": HEAD, "statusCheckRollup": rollup})
    assert ci_failure_state(info["statusCheckRollup"]) == (True, True)
    # বাংলা: recovery কখনো "ready" নয় যখন dispatch job লাল — hold বহাল থাকে
    assert queue.ci_recovery_state({**info, "isDraft": False, "mergeable": "MERGEABLE"}) == "failed"
    assert all(c[0] == "api" for c in calls)


def test_unreadable_dispatch_jobs_keep_the_rollup_unchanged(monkeypatch):
    def broken(args, **_):
        raise RuntimeError("gh down")
    monkeypatch.setattr(queue, "_gh", broken)
    info = {"headRefOid": HEAD, "statusCheckRollup": []}
    assert queue._with_dispatch_jobs("supremeai", 1, info) is info
    assert queue._with_dispatch_jobs("supremeai", 1, {"statusCheckRollup": []}) == {"statusCheckRollup": []}


def test_required_checks_bridge_mirrors_exactly_the_required_results():
    wf = yaml.safe_load((ROOT / ".github/workflows/unified-pipeline.yml").read_text(encoding="utf-8"))
    job = wf["jobs"]["required-checks-bridge"]
    assert job["needs"] == ["resolve-execution-tier", "fatal-gate", "verify-pr", "ai-evaluate-and-approve"]
    assert job["if"].startswith("always() && github.event_name == 'workflow_dispatch'")
    assert job["permissions"] == {"statuses": "write"}
    step = job["steps"][0]
    run = step["run"]
    for name in REQUIRED:
        assert f'post "{name}"' in run
    assert step["env"]["FATAL"] == "${{ needs.fatal-gate.result }}"
    assert step["env"]["VERIFY"] == "${{ needs.verify-pr.result }}"
    assert step["env"]["LANDING"] == "${{ needs.ai-evaluate-and-approve.result }}"
    # বাংলা (২০২৬-১২-১২): চুক্তি — skipped (WAITING/hold) কখনো success নয়।
    # #2260-এর পরিবর্তনে skipped ⇒ `pending` (stale error মুছবে, merge তবু আটকাবে)।
    # তাই assertion এখন আচরণভিত্তিক, ওই স্ট্রিংয়ের অনুপস্থিতি-ভিত্তিক নয়।
    case_block = run.split("case")[1].split("esac")[0]
    success_line = [ln for ln in case_block.splitlines() if ln.strip().startswith("success)")][0]
    assert "state=pending" not in success_line
    if "skipped)" in case_block:
        skipped_line = [ln for ln in case_block.splitlines() if ln.strip().startswith("skipped)")][0]
        assert "state=success" not in skipped_line, "skipped কখনো success হিসেবে লেখা যাবে না"
        assert "state=pending" in skipped_line
    assert "required-checks-bridge" in wf["jobs"]["warning-summary"]["needs"]


def test_bridge_written_verification_status_never_looks_like_real_ci_failure():
    """বাংলা (২০২৬-১২-১২, #2235 deadlock): bridge `PR Verification` ও
    `PR Landing Decision` — দুটোই নিজে লেখে। run cancelled হলে সেগুলো `error`
    হয়; queue যদি সেগুলোকে "আসল লাল CI" ভাবে, তবে সে নিজের verdict খেয়ে
    চিরকাল needs-fix-এ থাকে (rank-1 নয় → verify-pr/landing আবার skipped →
    আবার error)। merge তবুও আটকাবে (`any_failed` True), শুধু code-failure নয়।"""
    for context in ("PR Verification", "PR Landing Decision"):
        rollup = [{"name": context, "status": "COMPLETED", "conclusion": "FAILURE",
                   "detailsUrl": ""}]
        any_failed, real_failed = ci_failure_state(rollup)
        assert any_failed is True, context
        assert real_failed is False, f"{context} কে আসল CI-ব্যর্থতা ধরা যাবে না"


def test_real_code_failure_still_counts_as_real():
    # বাংলা: সুরক্ষা-নেট যেন ঢিলা না হয় — সত্যিকারের টেস্ট/analyze ব্যর্থতা আগের মতোই।
    rollup = [{"name": "Analyze (python)", "status": "COMPLETED", "conclusion": "FAILURE"}]
    assert ci_failure_state(rollup) == (True, True)
