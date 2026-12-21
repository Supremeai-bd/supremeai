"""Every CI job that runs the guard roster must install the roster's tool deps.

বাংলা মন্তব্য: import_contract_guard (#1874) import-linter ছাড়া fail-closed (exit 2)। PR রোস্টার
(unified-pipeline) এটা install করত, কিন্তু nightly ops-maintenance রোস্টার করত না — ফলে লোকালে
১৩৩/১৩৩ সবুজ অথচ nightly লাল। এই টেস্ট দুই রোস্টার-জবের ডিপেন্ডেন্সি একই রাখে, pin
requirements-dev.txt থেকে নেয়।
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.y*ml"))
sys.path.insert(0, str(ROOT / "tests" / "ci"))
from nightly_ops_support import nightly_files  # noqa: E402 — split nightly workflow loader

ROSTER_RE = re.compile(r"scripts/ci/run_all_guards\.py\s+--(?:full|fast)")
# বাংলা: `--early only` পুরো roster নয় — শুধু run_guards.EARLY_CHECKS (fatal-gate)। নিচের টেস্ট নিশ্চিত করে
# সেই সেটে import-linter-নির্ভর guard কখনো ঢোকে না; ঢুকলে এই ছাড় বাতিল হয়ে টেস্ট লাল হবে।
EARLY_ONLY_RE = re.compile(r"scripts/ci/run_all_guards\.py\s+--fast\s+--early\s+only\b")


def _pin(package: str) -> str:
    text = (ROOT / "requirements-dev.txt").read_text(encoding="utf-8")
    match = re.search(rf"^{re.escape(package)}==([^\s#]+)", text, re.MULTILINE)
    assert match, f"{package} must stay pinned in requirements-dev.txt"
    return f"{package}=={match.group(1)}"


def _installs_roster_tools(scripts: str) -> bool:
    """বাংলা: হয় সরাসরি pin, নয়তো requirements-dev.lock (যেটি সেই pin-ই ধরে)।

    #2336 থেকে ci-pr.yml:checks রোস্টার চালায় ও `pip install -r requirements-dev.lock` করে;
    # lock-এ import-linter pin আছে কি না এখানেই যাচাই হয়, তাই দুটো পথই সমান শক্ত।
    """
    if _pin("import-linter") in scripts:
        return True
    if "requirements-dev.lock" not in scripts:
        return False
    lock = (ROOT / "requirements-dev.lock").read_text(encoding="utf-8")
    return _pin("import-linter") in lock


def roster_jobs():
    for path in WORKFLOWS:
        workflow = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for job_id, job in (workflow.get("jobs") or {}).items():
            scripts = [s.get("run") for s in job.get("steps") or [] if isinstance(s.get("run"), str)]
            lines = [ln for script in scripts for ln in script.splitlines()]
            if any(ROSTER_RE.search(ln) and not EARLY_ONLY_RE.search(ln) for ln in lines):
                yield f"{path.name}:{job_id}", "\n".join(scripts)


def test_there_are_roster_jobs_to_check():
    names = [name for name, _ in roster_jobs()]
    nightly = {path.name for path in nightly_files()}  # umbrella + its `_nightly-*.yml` parts
    assert any(n.split(":", 1)[0] in nightly for n in names), names
    # বাংলা (#2436): PR roster এখন ci-pr.yml-এর `checks` job-এ চলে —
    # unified-pipeline-এর পুরনো লোকেশন সরিয়ে ফেলা হয়েছে (gate লেন #2519/#2436)।
    assert any(n.startswith("ci-pr.yml:") for n in names), names


@pytest.mark.parametrize("name,scripts", list(roster_jobs()), ids=lambda v: v if ":" in str(v) else "")
def test_roster_job_installs_import_linter_pin(name, scripts):
    assert _installs_roster_tools(scripts), f"{name} runs the guard roster without installing import-linter"


def test_early_only_lane_needs_no_roster_tool_deps():
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    from run_guards import EARLY_CHECKS

    assert EARLY_CHECKS and not any("import_contract_guard" in check for check in EARLY_CHECKS)
