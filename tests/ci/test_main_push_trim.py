"""tests/ci/test_main_push_trim.py — main push-এ যা আর চলে না, আর merge job-এর সততা (#2220 অডিট)।

মাপা (`f8c25c2` main push run `49026535723`): প্রতি push-এ advisory liveness report, merged PR-এর
knowledge `--dry-run` যাচাই, দুই repo-র log cleanup (~২০০s করে, eligible ০–৩) আর self-heal দুই job
(`hold:ci-failed` PR না থাকলেও) চলত। এখানে লক: এগুলো আর push-এ নয় (বা কাজ না থাকলে skip), কিন্তু
nightly/dispatch পথ অক্ষত — কোনো নিরাপত্তা/retention কাজ হারায় না।
"""
from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WF = ROOT / ".github" / "workflows"


def _jobs(name: str) -> dict:
    return yaml.safe_load((WF / name).read_text(encoding="utf-8"))["jobs"]


def _cond(job: dict) -> str:
    return " ".join(str(job.get("if", "")).split())


def test_liveness_report_and_log_cleanup_are_nightly_not_per_push() -> None:
    jobs = _jobs("_ci-ops-sync.yml")
    for name in ("service-health", "cleanup-pipeline-logs"):
        cond = _cond(jobs[name])
        assert "'push'" not in cond, f"{name} আবার প্রতি main push-এ"
        assert "github.event_name == 'schedule'" in cond, f"{name}: nightly পথ হারিয়েছে"
        assert "workflow_dispatch" in cond, f"{name}: manual পথ হারিয়েছে"


def test_collective_knowledge_validation_is_dispatch_only() -> None:
    cond = _cond(_jobs("_ci-mirror-sync.yml")["sync-collective-ai-knowledge"])
    assert "'push'" not in cond
    assert cond.startswith("github.event_name == 'workflow_dispatch'")
    assert "inputs.ai_knowledge_json != ''" in cond and "inputs.ai_knowledge_issue != ''" in cond


def test_self_heal_runs_only_when_a_ci_failed_pr_exists_and_fails_open() -> None:
    jobs = _jobs("_ci-queue-ops.yml")
    plan, apply = jobs["self-heal-plan"], jobs["self-heal-apply"]
    count = plan["steps"][0]
    assert count["id"] == "count" and "--label hold:ci-failed" in count["run"]
    # বাংলা: গোনা ব্যর্থ হলে খালি output → `!= '0'` সত্য → আগের মতো চলে (fail-open)
    assert '|| n=""' in count["run"]
    assert plan["outputs"]["failed_prs"] == "${{ steps.count.outputs.failed_prs }}"
    for step in plan["steps"][1:]:
        assert step.get("if") == "steps.count.outputs.failed_prs != '0'", step.get("name") or step.get("uses")
    assert "needs.self-heal-plan.outputs.failed_prs != '0'" in _cond(apply)


def test_merge_job_says_plainly_when_github_did_not_merge() -> None:
    steps = _jobs("unified-pipeline.yml")["merge-verified-pr"]["steps"]
    run = next(s for s in steps if s.get("name") == "Recheck the candidate and squash merge")["run"]
    merge_at = run.index("gh pr merge")
    tail = run[merge_at:]
    assert "--json state,mergeStateStatus,reviewDecision" in tail
    assert "::warning title=Not merged yet::" in tail and "GITHUB_STEP_SUMMARY" in tail
    # বাংলা: শুধু রিপোর্ট — job লাল নয় (লাল হলে hold:ci-failed-এ যেত, অথচ auto-merge সত্যিই চালু)
    assert "exit 1" not in tail
