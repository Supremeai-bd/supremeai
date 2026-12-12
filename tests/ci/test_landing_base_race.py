"""বাংলা (#2100): landing-এর শেষ মুহূর্তে main এগোলে (`pr_base_changed`) merge job লাল হয়ে PR hold:ci-failed-এ
যেত — auto-update থেকে বাদ, rank-1 আটকে। এখন BEHIND-পথের মতো branch update, job সবুজ। বাকি সব block লাল।

টেস্টগুলো workflow-এর আসল step script চালায় (fake guard + fake gh), তাই YAML আর আচরণ একসাথে লক থাকে।
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
PIPELINE = ROOT / ".github" / "workflows" / "unified-pipeline.yml"
HELPER = ROOT / "scripts" / "ci" / "landing_block_reason.py"


def _step() -> dict:
    jobs = yaml.safe_load(PIPELINE.read_text(encoding="utf-8"))["jobs"]
    return next(s for s in jobs["merge-verified-pr"]["steps"]
                if s.get("name") == "Recheck the candidate and squash merge")


def _run(tmp_path: Path, guard_lines: list[str], guard_rc: int, *, merge_state: str = "BLOCKED",
         with_helper: bool = True, update_fails: bool = False) -> tuple[subprocess.CompletedProcess, list[str]]:
    base = tmp_path / "_verifier-base"
    (base / "scripts" / "ci").mkdir(parents=True)
    if with_helper:
        shutil.copy(HELPER, base / "scripts" / "ci")
    body = "".join(f"print({line!r})\n" for line in guard_lines)
    (base / "scripts" / "ci" / "tiny_brain_pr_guard.py").write_text(
        f"import sys\n{body}sys.exit({guard_rc})\n", encoding="utf-8")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "gh.log"
    (bindir / "gh").write_text(
        "#!/bin/sh\n"
        'printf "%s\\n" "$*" >> "$GH_LOG"\n'
        'case "$*" in\n'
        '  *".state"*) echo OPEN ;;\n'
        f'  *".mergeStateStatus"*) echo {merge_state} ;;\n'
        + ('  "pr update-branch"*) exit 1 ;;\n' if update_fails else "")
        +        "esac\n", encoding="utf-8")
    (bindir / "gh").chmod(0o755)
    (bindir / "python3").symlink_to(sys.executable)
    script = _step()["run"].replace("${{ runner.temp }}", str(tmp_path))
    env = dict(os.environ, PATH=f"{bindir}{os.pathsep}{os.environ['PATH']}", GH_LOG=str(log),
               PR_NUMBER="2100", EXPECTED_HEAD_SHA="a" * 40, EXPECTED_BASE_SHA="b" * 40,
               TESTED_MERGE_SHA="c" * 40, GITHUB_REPOSITORY="Supremeai-bd/supremeai")
    # বাংলা: GitHub-এর `shell: bash` = `bash --noprofile --norc -eo pipefail {0}`
    result = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script], cwd=base,
                            env=env, capture_output=True, text=True, timeout=30)
    calls = log.read_text().splitlines() if log.exists() else []
    return result, calls


def _verdict(reason: str, decision: str = "BLOCKED") -> str:
    return json.dumps({"decision": decision, "reason": reason})


def test_base_race_updates_branch_and_stays_green(tmp_path):
    result, calls = _run(tmp_path, ["::notice::rechecking", _verdict("pr_base_changed")], 1)
    assert result.returncode == 0, result.stderr
    assert any(c.startswith("pr update-branch 2100") for c in calls)
    assert not any(c.startswith("pr merge") for c in calls), "stale base-এ কখনো merge নয়"
    assert "not a CI failure" in result.stdout


@pytest.mark.parametrize("reason", ["ci_failed", "reuse_evidence_invalid", "pr_head_changed", ""])
def test_every_other_block_stays_red_without_update_or_merge(tmp_path, reason):
    result, calls = _run(tmp_path, [_verdict(reason)], 1)
    assert result.returncode == 1
    assert not any(c.startswith(("pr update-branch", "pr merge")) for c in calls)


def test_free_text_mention_cannot_spoof_the_reason(tmp_path):
    """বাংলা: শুধু guard-এর JSON গণ্য — অন্য লাইনে `pr_base_changed` লেখা থাকলেও আসল কারণই সিদ্ধান্ত।"""
    lines = ['"reason": "pr_base_changed"', "{not json pr_base_changed", _verdict("ci_failed")]
    result, calls = _run(tmp_path, lines, 1)
    assert result.returncode == 1
    assert not any(c.startswith("pr update-branch") for c in calls)


def test_update_branch_failure_still_never_merges(tmp_path):
    result, calls = _run(tmp_path, [_verdict("pr_base_changed")], 1, update_fails=True)
    assert result.returncode == 0, "stale base ci_failed নয় — main-push auto-update আবার চেষ্টা করে"
    assert any(c.startswith("pr update-branch") for c in calls)
    assert not any(c.startswith("pr merge") for c in calls)
    assert "update-branch failed" in result.stdout


def test_rollout_without_helper_on_trusted_base_keeps_old_red_behaviour(tmp_path):
    """বাংলা: helper trusted base-এ পৌঁছানোর আগে (এই PR-এর নিজের landing) — আগের মতো লাল, নতুন কিছু নয়।"""
    result, calls = _run(tmp_path, [_verdict("pr_base_changed")], 1, with_helper=False)
    assert result.returncode == 1
    assert not any(c.startswith(("pr update-branch", "pr merge")) for c in calls)


def test_passing_recheck_still_merges_with_head_pin(tmp_path):
    result, calls = _run(tmp_path, [_verdict("all_gates_green", decision="AUTO_MERGE")], 0)
    assert result.returncode == 0, result.stderr
    merges = [c for c in calls if c.startswith("pr merge 2100")]
    assert merges and "--match-head-commit " + "a" * 40 in merges[0]
    assert not any(c.startswith("pr update-branch") for c in calls)


def test_behind_path_unchanged(tmp_path):
    result, calls = _run(tmp_path, [_verdict("pr_base_changed")], 1, merge_state="BEHIND")
    assert result.returncode == 0
    assert any(c.startswith("pr update-branch") for c in calls)
    assert not any("--recheck-candidate" in c for c in calls)


def test_helper_reads_last_guard_json_only():
    sys.path.insert(0, str(HELPER.parent))
    from landing_block_reason import block_reason, main

    assert block_reason(["x", _verdict("a"), '{"other": 1}', _verdict("b"), "tail"]) == "b"
    assert block_reason(["{broken", "", "pr_base_changed"]) == ""
    assert main([]) == 2
    assert main(["/nonexistent/log"]) == 0
