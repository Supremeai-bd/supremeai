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


# Bangla (queue retired, continuation of #2336): the push-time self-heal plan/apply retired
# with _ci-queue-ops.yml - hold:ci-failed PRs rerun CI naturally via ci-pr.yml on new pushes.



# Bangla (queue retired): merge-verified-pr retired - GitHub native auto-merge in ci-pr.yml
# reports its own blocked/armed states on the PR page (no custom summary needed).

