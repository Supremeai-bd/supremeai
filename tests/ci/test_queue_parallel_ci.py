"""বাংলা (#2046): Rank-1 নয় এমন PR-এ hold, fail নয় — সব সুস্থ PR parallel CI পায়, merge শুধু Rank 1-এ।

চুক্তি: `--parallel-ci` দিলে সুস্থ non-Rank-1 PR exit 3 (full CI), অসুস্থ/held PR exit 1 (WAITING);
অপেক্ষা কখনো `::error::` নয়। merge-এর live Rank-1 যাচাই আলাদা, concurrency-মুক্ত `Rank-1 Landing Gate`
job-এ — Rank 1 না হলে সবুজ hold; queue wake Rank 1 হলে শুধু সেই gate job rerun করে (dependent merge-সহ)।
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "ci" / "sync_pr_queue_labels.py"
sys.path.insert(0, str(Path(__file__).resolve().parent))
from workflow_split_support import unified_jobs  # noqa: E402 — unified umbrella + _ci-*.yml অংশ (একই রান)

HEALTHY = (set(), "MERGEABLE", False)


def _module():
    spec = importlib.util.spec_from_file_location("sync_pr_queue_labels", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("sync_pr_queue_labels", module)
    spec.loader.exec_module(module)
    return module


def _cli(monkeypatch, entries, *args, meta=None, labels=None):
    m = _module()
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--live-queue", "--no-labels", *args])
    monkeypatch.setattr(m, "load_live_queue", lambda: [dict(e) for e in entries])
    live = {"supremeai": {int(e["pr"]) for e in entries}, "supremeai-public": set()}

    def collect(repo):
        return ({(repo, pr): list((labels or {}).get(pr, [])) for pr in live[repo]},
                {(repo, pr): "" for pr in live[repo]})

    monkeypatch.setattr(m, "_collect_open_prs", collect)
    monkeypatch.setattr(m, "_pr_live_meta", lambda repo, pr: (meta or {}).get(pr, HEALTHY))
    monkeypatch.setattr(m, "_stale_base_only", lambda repo, pr: False)
    return m


QUEUE = [{"repo": "supremeai", "pr": 9}, {"repo": "supremeai", "pr": 7}]


def test_healthy_lower_rank_pr_gets_parallel_ci_and_rank1_stays_eligible(monkeypatch, capsys):
    m = _cli(monkeypatch, QUEUE, "--parallel-ci", "--check-pr", "7")
    assert m.main() == m.PARALLEL_CI_EXIT == 3
    out = capsys.readouterr().out
    assert "::notice::" in out and "parallel CI" in out and "supremeai#9" in out
    assert "::error::" not in out
    m = _cli(monkeypatch, QUEUE, "--parallel-ci", "--check-pr", "9")
    assert m.main() == 0


def test_without_the_flag_the_old_waiting_verdict_is_kept_but_never_red(monkeypatch, capsys):
    # বাংলা: trusted base-এ পুরনো workflow / kill switch (QUEUE_PARALLEL_CI=off) → আগের মতো WAITING (1)
    m = _cli(monkeypatch, QUEUE, "--check-pr", "7")
    assert m.main() == 1
    out = capsys.readouterr().out
    assert "queue-তে অপেক্ষমাণ" in out and out.startswith("::notice::") and "::error::" not in out


@pytest.mark.parametrize("case", ["conflict", "red-ci", "needs-fix", "owner-hold", "blocked", "draft", "unknown-pr"])
def test_unhealthy_or_held_prs_stay_triage_only(monkeypatch, case):
    entries, meta, labels, pr = [dict(e) for e in QUEUE], {}, {}, 7
    if case == "conflict":
        meta[7] = (set(), "CONFLICTING", False)
    elif case == "red-ci":
        meta[7] = (set(), "MERGEABLE", True)
    elif case == "needs-fix":
        labels[7] = ["queue:needs-fix"]
    elif case == "owner-hold":
        labels[7] = ["hold:owner-review"]
    elif case == "blocked":
        entries[0]["status"] = "blocked"
    elif case == "draft":
        m = _cli(monkeypatch, entries, "--parallel-ci", "--check-pr", "7")
        monkeypatch.setattr(m, "LIVE_DRAFTS", {("supremeai", 7)})
        assert m.main() == 1
        return
    else:
        pr = 99  # বাংলা: queue-তে নেই (বন্ধ/অজানা) — অনুমান করে CI নয়
    m = _cli(monkeypatch, entries, "--parallel-ci", "--check-pr", str(pr), meta=meta, labels=labels)
    assert m.main() == 1


def test_stale_base_red_is_not_a_real_failure_for_parallel_ci(monkeypatch):
    m = _cli(monkeypatch, QUEUE, "--parallel-ci", "--check-pr", "7", meta={7: (set(), "MERGEABLE", True)})
    monkeypatch.setattr(m, "_stale_base_only", lambda repo, pr: True)
    assert m.main() == 3


def test_unknown_mergeable_does_not_block_parallel_ci(monkeypatch):
    # বাংলা: নতুন push-এ GitHub mergeable এখনো UNKNOWN — conflict প্রমাণ নয়, CI-ই ধরবে
    m = _cli(monkeypatch, QUEUE, "--parallel-ci", "--check-pr", "7", meta={7: (None, "UNKNOWN", False)})
    assert m.main() == 3


URL = "https://github.com/Supremeai-bd/supremeai/actions/runs/{run}/job/{job}"


def _checks(gate="SUCCESS", merge="SKIPPED", verify="SUCCESS", landing="SUCCESS", url=None):
    return [
        {"name": "PR Verification", "status": "COMPLETED", "conclusion": verify},
        {"name": "PR Landing Decision", "status": "COMPLETED", "conclusion": landing},
        {"name": "Rank-1 Landing Gate", "status": "COMPLETED", "conclusion": gate,
         "detailsUrl": url or URL.format(run=555, job=777)},
        {"name": "Merge Verified PR", "status": "COMPLETED", "conclusion": merge},
    ]


def _wake(monkeypatch, state, checks):
    m = _module()
    monkeypatch.setattr(m, "_pr_live_meta", lambda repo, pr: HEALTHY)
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **kw: json.dumps(
        {"headRefOid": "f" * 40, "isDraft": False, "mergeStateStatus": state, "statusCheckRollup": checks}))
    monkeypatch.setattr(m, "_gh", lambda args: json.dumps({"workflow_runs": [{"id": 4242}]}))
    calls: list[list[str]] = []
    monkeypatch.setattr(subprocess, "check_call", lambda cmd, **kw: calls.append(cmd) or 0)
    return m.wake_waiting_eligible_prs([{"repo": "supremeai", "pr": 7}], "supremeai"), calls


@pytest.mark.parametrize("merge", ["SKIPPED", "SUCCESS"])
def test_wake_reruns_only_the_held_landing_gate_when_a_green_pr_reaches_rank1(monkeypatch, merge):
    woken, calls = _wake(monkeypatch, "CLEAN", _checks(merge=merge))
    assert woken == [7]
    assert calls == [["gh", "run", "rerun", "--job", "777", "--repo", "Supremeai-bd/supremeai"]]


def test_a_behind_held_pr_is_updated_first_not_landed_on_a_stale_base(monkeypatch):
    woken, calls = _wake(monkeypatch, "BEHIND", _checks())
    assert woken == [7]
    assert calls == [["gh", "api", "-X", "PUT", "repos/Supremeai-bd/supremeai/pulls/7/update-branch",
                      "-f", "expected_head_sha=" + "f" * 40]]


@pytest.mark.parametrize("kwargs", [
    {"verify": "FAILURE"}, {"landing": "FAILURE"}, {"gate": "FAILURE"}, {"gate": "SKIPPED"},
    {"merge": "FAILURE"}, {"url": "https://example.invalid/no-job-id"},
])
def test_no_landing_rerun_without_a_green_held_gate(monkeypatch, kwargs):
    woken, calls = _wake(monkeypatch, "CLEAN", _checks(**kwargs))
    assert not any("--job" in call for call in calls)
    assert woken == []


def test_pipeline_wiring_parallel_ci_and_rank1_landing_gate():
    jobs = unified_jobs()
    check = next(s for s in jobs["resolve-execution-tier"]["steps"] if s.get("id") == "queue-check")
    run = check["run"]
    # Runtime-saving default: non-rank-1 PRs wait for rank-1 (no parallel full CI) unless explicitly opted in.
    assert check["env"]["QUEUE_PARALLEL_CI"] == "${{ vars.QUEUE_PARALLEL_CI || 'off' }}"
    assert "--parallel-ci" in run and '"${QUEUE_PARALLEL_CI:-off}" = on' in run
    three = run[run.index("\n  3)"):run.index("\n  1)")]
    assert "eligible=true" in three and "PARALLEL CI" in three

    gate = jobs["rank-landing-gate"]
    assert gate["name"] == "Rank-1 Landing Gate"
    from scripts.ci.queue_landing_hold import LANDING_GATE_CHECK  # বাংলা: wake যে check খোঁজে = আসল job নাম
    assert gate["name"] == LANDING_GATE_CHECK
    assert "concurrency" not in gate  # বাংলা: অপেক্ষমাণ PR landing group-এ ঢুকে Rank-1-এর pending cancel করবে না
    # বাংলা: AI review-এর পরে (low-value hold race), কিন্তু শুধু ai-evaluate-and-approve-এর ফলেই চলে
    assert gate["needs"] == ["resolve-execution-tier", "ai-evaluate-and-approve", "ai-pr-review"] and "ai-pr-review" not in gate["if"] and gate["if"] == jobs["merge-verified-pr"]["if"].rsplit(" &&", 1)[0]
    assert gate["permissions"] == {"contents": "read", "pull-requests": "read"}
    step = next(s for s in gate["steps"] if s.get("id") == "rank")
    assert step["working-directory"] == "_verifier-base" and "--check-pr" in step["run"]
    assert "1|3)" in step["run"] and "rank1=false" in step["run"] and 'exit "$rc"' in step["run"]

    merge = jobs["merge-verified-pr"]
    assert merge["needs"] == ["resolve-execution-tier", "ai-evaluate-and-approve", "rank-landing-gate"]
    assert merge["if"].endswith("needs.rank-landing-gate.outputs.rank1 == 'true'")
    assert merge["concurrency"]["group"] == "unified-main-landing"
    steps = merge["steps"]
    recheck = next(s for s in steps if s.get("id") == "rank-recheck")
    assert "1|3) echo 'held=true'" in recheck["run"] and 'exit "$rc"' in recheck["run"]
    land = next(s for s in steps if s.get("name") == "Recheck the candidate and squash merge")
    assert land["if"] == "steps.rank-recheck.outputs.held != 'true'"
    assert steps.index(recheck) < steps.index(land)


def test_the_gate_is_a_protected_landing_job():
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    import tiny_brain_pr_guard as guard

    assert "rank-landing-gate" in guard.LANDING_JOBS
    assert guard._LANDING_WORDS.search("rank-landing-gate")


@pytest.mark.parametrize(("meta", "expected"), [
    (HEALTHY, True), ((set(), "CONFLICTING", False), False), ((set(), "MERGEABLE", True), False),
])
def test_parallel_eligibility_itself_rejects_conflicts_and_red_ci(monkeypatch, meta, expected):
    # বাংলা: CLI-তে quarantine আগেই এদের needs-fix করে; তবু helper নিজেও নিরাপদ (defense in depth)
    m = _module()
    monkeypatch.setattr(m, "_stale_base_only", lambda repo, pr: False)
    cache = {("supremeai", 7): meta}
    assert m.parallel_ci_allowed([dict(e) for e in QUEUE], "supremeai", 7, {}, cache) is expected
