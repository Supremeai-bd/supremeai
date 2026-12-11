"""Unit tests for the 3-layer bounded self-heal scripts (স্তর ২ ও ৩).

বাংলা: deterministic_pr_fixer (স্তর ২) ও bounded_ai_fixer (স্তর ৩)-এর সিদ্ধান্ত-লজিক টেস্ট —
কোনো network/LLM/git call নয়; শুধু pure function যাচাই (৩-স্তর ভেরিফিকেশন-সম্মত)।
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (str(ROOT / "scripts" / "ci"),):
    if p not in sys.path:
        sys.path.insert(0, p)

from deterministic_pr_fixer import fix_count, fix_kind_for, plan_fixes  # noqa: E402
from bounded_ai_fixer import attempts_used, candidates, patch_is_safe  # noqa: E402


# ---------------------------- স্তর ২: deterministic fixer ----------------------------

def test_fix_kind_maps_failed_jobs() -> None:
    assert fix_kind_for(["Prettier on PR-changed code files (incremental format gate)"]) == "prettier"
    assert fix_kind_for([".env.example drift"]) == "env_example"
    assert fix_kind_for(["Tier 1: pytest battery"]) is None  # বাংলা: এটা স্তর ৩-এর কাজ


def test_fix_count_parses_marker() -> None:
    sha = "abcdef1234567890"
    assert fix_count([], sha) == 0
    assert fix_count(["<!-- bounded-ci-fix:abcdef123456:1 -->"], sha) == 1
    assert fix_count(["<!-- bounded-ci-fix:000000000000:3 -->"], sha) == 0


def test_plan_fixes_skips_cap_and_non_fixable() -> None:
    prs = [
        {"number": 10, "isDraft": False, "headRefOid": "a" * 40, "repo": "o/r", "head_repo": "o/r",
         "labels": ["hold:ci-failed"], "comments": [],
         "latest_run": {"failed_jobs": ["Prettier on PR-changed code files"]}},
        {"number": 11, "isDraft": False, "headRefOid": "b" * 40, "repo": "o/r", "head_repo": "o/r",
         "labels": ["hold:ci-failed"], "comments": ["<!-- bounded-ci-fix:bbbbbbbbbbbb:1 -->"],
         "latest_run": {"failed_jobs": ["Prettier on PR-changed code files"]}},
        {"number": 12, "isDraft": False, "headRefOid": "c" * 40, "repo": "o/r", "head_repo": "o/r",
         "labels": ["hold:ci-failed"], "comments": [],
         "latest_run": {"failed_jobs": ["Heavy Test Battery"]}},
    ]
    plan = plan_fixes(prs, max_fixes_per_sha=1)
    assert [p["number"] for p in plan["planned"]] == [10]
    assert plan["skipped_cap"] == [11]
    assert 12 not in [p["number"] for p in plan["planned"]]


def test_plan_fixes_skips_fork_prs() -> None:
    prs = [{"number": 20, "isDraft": False, "headRefOid": "d" * 40, "repo": "o/r", "head_repo": "fork/r",
            "labels": ["hold:ci-failed"], "comments": [],
            "latest_run": {"failed_jobs": [".env.example drift"]}}]
    plan = plan_fixes(prs)
    assert plan["planned"] == []  # বাংলা: fork-এ push token যাবে না


# ---------------------------- স্তর ৩: bounded AI fixer ----------------------------

def test_ai_fixer_attempt_cap() -> None:
    sha = "1" * 40
    assert attempts_used([], sha) == 0
    assert attempts_used([f"<!-- bounded-ai-fix:{sha[:12]}:2 -->"], sha) == 2


def _held(num: int, sha: str, comments=(), failed=("Tier 1: Heavy Test Battery",)) -> dict:
    return {"number": num, "isDraft": False, "labels": ["hold:ci-failed"], "headRefOid": sha,
            "head_ref": "agent/1-x", "head_repo": "o/r", "repo": "o/r",
            "comments": list(comments), "latest_run": {"failed_jobs": list(failed)}}


def test_ai_fixer_candidates_filters_cap_and_job_kind() -> None:
    sha = "2" * 40
    prs = [
        _held(30, sha),
        _held(31, sha, comments=[f"<!-- bounded-ai-fix:{sha[:12]}:2 -->"]),       # cap শেষ
        _held(32, "3" * 40, failed=["Tier 1: Guardian review"]),                  # fixable job নয়
        _held(33, "4" * 40, failed=[]),                                           # কোনো failed job নেই
        _held(34, "5" * 40, failed=["Tier 1: line_budget_guard"]),                # fixable
    ]
    todo = candidates(prs, max_attempts=2)
    assert [p["number"] for p in todo] == [30, 34]


def test_ai_fixer_candidates_skips_draft() -> None:
    pr = _held(35, "6" * 40)
    pr["isDraft"] = True
    assert candidates([pr]) == []


def test_patch_is_safe_allows_normal_source_fix() -> None:
    ok, _ = patch_is_safe("diff --git a/core/api/routes/x.py b/core/api/routes/x.py\n+ok = 1\n")
    assert ok is True


def test_patch_is_safe_blocks_forbidden_paths_and_test_manipulation() -> None:
    # বাংলা: `patch_is_safe` forbidden path ধরলে (False, 'forbidden path: …') ফেরত দেয় —
    # টেস্টের দাবি: এই ধরনের patch অনুমোদিত নয়, অর্থাৎ bad=True নয় বরং "অনুমোদিত হবে না"।
    bad, why = patch_is_safe("diff --git a/.github/workflows/ci.yml b/.github/workflows/ci.yml\n+on: pull_request_target\n")
    assert (not bad) and "forbidden" in why
    bad_h, why_h = patch_is_safe("--- a/.github/workflows/ci.yml\n+++ b/.github/workflows/ci.yml\n+on: pull_request_target\n")
    assert (not bad_h) and "forbidden" in why_h
    manipulation = "pytest" + ".mark." + "skip"
    bad2, why2 = patch_is_safe(
        f"diff --git a/tests/t.py b/tests/t.py\n@@ -1,2 +1,3 @@\n"
        f"-assert True\n+{manipulation}\n"
    )
    assert (not bad2) and why2 == "test-manipulation pattern"


def test_patch_is_safe_blocks_secret_patterns() -> None:
    # বাংলা: AI patch-এ hardcoded key — deterministic scan এটাও আটকায় (semantic gate-এর একই রুল)।
    # চুক্তি: `patch_is_safe` False + 'secret-pattern' মানে এই patch push হবে না।
    bad, why = patch_is_safe(
        "diff --git a/core/x.py b/core/x.py\n+api_key = \"a1b2c3d4e5f6g7h8i9j0k1l2m3n4o5p6\"\n")
    assert (not bad) and "secret" in why
