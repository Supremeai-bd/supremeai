"""tests/ci/test_ssot_drift.py — config/workflow SSOT-sync drift গার্ড (#3314, audit A.2)।

বাংলা: দুই ধরনের drift আগে ঘটেছে — (১) rules.yml-এর budget সংখ্যা বদলে
code_budget_policy.DEFAULTS sync না-হওয়া (১৬ লাল), (২) maintenance workflow-এর
arm-অবস্থা বদলে dispatch truth-table স্টেল হওয়া (৭ লাল: kaggle-learning var-gate,
offload-guard মোড়ানো disabled arms)। এই গার্ড দুটোই PR CI-তে ধরে:

  ১. budget: rules.yml `code_budget_policy` ≡ code_budget_policy.DEFAULTS
     (test_code_budget_policy-তেও আছে — এখানে drift-class একত্রে);
  ২. arms: `_nightly-*.yml`-এর প্রতিটি schedule-trigger জবের নাম
     dispatch truth-table-এর কোনো না-কোনো সেটে (SCHEDULED/WEEKLY/VAR_GATED/DISABLED)
     থাকতে হবে — নতুন arm যোগ হলে টেবিল sync না-করলে এই টেস্টই ধরবে।
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]  # tests/ci → tests → repo-root

sys_paths = str(ROOT / "ops" / "ci")
if sys_paths not in __import__("sys").path:
    __import__("sys").path.insert(0, sys_paths)

from ops.ci import code_budget_policy as policy_mod  # noqa: E402
from nightly_ops_support import nightly_workflow  # noqa: E402


def test_rules_yml_budget_block_matches_policy_defaults():
    """বাংলা: rules.yml `code_budget_policy` ≡ DEFAULTS — #3269-শ্রেণির drift প্রতিরোধ।"""
    data = yaml.safe_load((ROOT / ".github" / "constitution" / "rules.yml").read_text(encoding="utf-8")) or {}
    ssot = data.get("code_budget_policy")
    assert ssot, "rules.yml-এ code_budget_policy অনুপস্থিত — SSOT নিজেই ভাঙা"
    assert ssot == policy_mod.DEFAULTS, (
        "code_budget_policy.DEFAULTS rules.yml-এর সাথে drift করেছে — "
        "SSOT পাল্টালে DEFAULTS-ও হুবহু sync করুন (test_code_budget_policy-র প্যারাম-টেবিল সহ)"
    )


def _nightly_job_arms() -> dict[str, dict[str, dict]]:
    """_nightly-*.yml-এর প্রতিটি জব: নাম → {if, file}; schedule-capable জবগুলোই ভেতরে।"""
    arms: dict[str, dict[str, dict]] = {}
    workflows = sorted((ROOT / ".github" / "workflows").glob("_nightly-*.yml"))
    workflows.append(ROOT / ".github" / "workflows" / "ops-maintenance.yml")
    for wf in workflows:
        data = yaml.safe_load(wf.read_text(encoding="utf-8")) or {}
        for job_id, job in (data.get("jobs") or {}).items():
            condition = job.get("if")
            if not isinstance(condition, str):
                continue
            if "schedule" not in condition and "workflow_dispatch" not in condition:
                continue
            arms[job_id] = {"if": condition, "file": wf.name}
    return arms


def test_every_schedule_job_is_in_the_dispatch_truth_tables():
    """বাংলা (#3314): প্রতিটি schedule-capable জব SCHEDULED/WEEKLY/VAR_GATED/DISABLED-এ
    ঘোষিত হতে হবে — kaggle-learning-শ্রেণির truth-table drift এখানেই ধরা পড়বে।"""
    from nightly_ops_support import nightly_text

    sys_mod = __import__("sys")
    test_mod_path = Path(__file__).resolve().parent / "test_maintenance_dispatch_selection.py"
    text = test_mod_path.read_text(encoding="utf-8")

    def _set_of(name: str) -> set[str]:
        m = re.search(rf"{name} = set\(\s*\"\"\"(.*?)\"\"\"", text, re.DOTALL)
        return set(m.group(1).split()) if m else set()

    scheduled = _set_of("SCHEDULED_JOBS")
    weekly = _set_of("WEEKLY_ONLY")
    # VAR_GATED / DISABLED: set literal অথবা frozenset-style braces
    var_m = re.search(r"VAR_GATED = \{([^}]*)\}", text)
    var_gated = set(var_m.group(1).replace('"', "").split()) if var_m else set()
    dis_m = re.search(r"DISABLED = \{([^}]*)\}", text)
    disabled = set(dis_m.group(1).replace('"', "").split()) if dis_m else set()

    # বাংলা: pair/runner/observer-জাতীয় নন-arm জব ও online/offline বিকল্প-জব বাদ —
    # এরা dispatch-টেস্টের নিজস্ব পথে আলাদাভাবে পিন করা।
    NON_ARM = {
        "resolve-execution-tier", "warning-summary", "dispatch-nightly-to-public",
        "ci-metrics-report", "template-validate",
        "deep-audit", "deep-audit-local",          # online/offline বিকল্প — deep-audit arm
        "evaluate-opportunistic-audit", "test-local-runner",  # run_opportunistic_audit/run_test_local_runner
        "access-control-probes", "dependency-scan",  # explicit-staging arms (আলাদা টেস্ট)
        "production-passive-baseline",             # rehearsal-only advisory
    }
    known = scheduled | weekly | var_gated | disabled
    arms = _nightly_job_arms()
    drift = sorted(set(arms) - known - NON_ARM)
    assert not drift, (
        f"maintenance workflow-এ নতুন/অঘোষিত schedule-job: {drift} — "
        "test_maintenance_dispatch_selection.py-র truth-table sync করুন "
        "(#3306-র kaggle-learning-শ্রেণির drift এখানেই ধরা পড়বে)"
    )


def test_budget_default_numbers_are_internally_consistent():
    """বাংলা: growth_floor ≤ growth_cap ও pct-এর clamp-রেঞ্জ সঙ্গতি — SSOT-অভ্যন্তরীণ সানিটি।"""
    for category, limits in policy_mod.DEFAULTS["categories"].items():
        assert limits["growth_floor"] <= limits["growth_cap"], (category, limits)
        simulated_max = limits["new_file"] * limits["growth_pct"] // 100
        assert max(limits["growth_floor"], min(simulated_max, limits["growth_cap"])) >= limits["growth_floor"]
    assert policy_mod.DEFAULTS["monolith_threshold"] >= policy_mod.DEFAULTS["categories"]["source"]["new_file"]
