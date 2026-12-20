"""new_code_budget_guard — stop new bloat at the door (Batch 4).

বাংলা: এই গার্ডের সবচেয়ে বড় শিক্ষা — "modified function > 60L" নিয়মটা
গ্রহণ করা হয়নি, কারণ ৫৭৮টি বিদ্যমান ফাংশন ইতিমধ্যেই ≥80L; 60L দিলে মানুষ
bypass শিখত। এখানকার টেস্টগুলো সেই সিদ্ধান্তসহ exit-চুক্তি pin করে।
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "ci" / "new_code_budget_guard.py"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )


def test_self_test_passes() -> None:
    result = _run("--self-test")
    assert result.returncode == 0, (result.stdout + result.stderr)[-2000:]


def test_limits_match_the_documented_decision() -> None:
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    import new_code_budget_guard as ncb

    # বাংলা (#2034, P4): সংখ্যা SSOT rules.yml → code_budget_policy থেকে (শ্রেণিভেদে, আনুপাতিক growth)।
    assert ncb.MAX_NEW_FILE_LINES == ncb.POLICY["categories"]["source"]["new_file"] == 450
    assert ncb.MAX_NEW_FUNCTION_LINES == 120, "60L was deliberately rejected"
    assert ncb.MONOLITH_THRESHOLD == 500
    assert ncb.POLICY["categories"]["test"]["new_file"] > ncb.MAX_NEW_FILE_LINES
    assert not hasattr(ncb, "MONOLITH_GROWTH_ALLOWANCE"), "flat allowance replaced by the adaptive one"


def test_unreachable_base_ref_fails_closed_with_exit_2() -> None:
    """Exit 2 says "I could not compare"; a silent 0 would be a false green."""
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--check", "--base", "refs/heads/nope-does-not-exist"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert result.returncode == 2, (result.stdout + result.stderr)[-1000:]


def test_guard_is_wired_into_the_roster() -> None:
    roster = (ROOT / "scripts" / "ci" / "run_all_guards.py").read_text(encoding="utf-8")
    assert "new_code_budget_guard.py" in roster


def test_guard_is_wired_into_the_pull_request_lane() -> None:
    """--check needs a base ref, so it runs as its own PR step, not in the roster.

    বাংলা (queue retired, #2336/#2344): per-PR budget গেট এখন ci-pr.yml-এ (fast-preflight ও
    checks)—unified-pipeline আর PR চালায় না, তাই পুরনো ফাইলে খুঁজলে সুরক্ষা অন্ধ থাকত।
    """
    jobs = yaml.safe_load((ROOT / ".github" / "workflows" / "ci-pr.yml").read_text(encoding="utf-8"))["jobs"]
    invocations = [step["run"] for job in ("fast-preflight", "checks") for step in jobs[job]["steps"]
                   if "new_code_budget_guard.py" in step.get("run", "")]
    assert len(invocations) == 2
    assert all("--check" in command and "--hold-on-overage" in command for command in invocations)
