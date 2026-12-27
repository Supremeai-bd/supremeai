"""Contract for the split "🔧 Nightly Ops & Maintenance" workflow.

বাংলা: `ops-maintenance.yml` = umbrella (একমাত্র trigger); আর্ম-গুলো `_nightly-*.yml`-এ (on: workflow_call)।
এই টেস্টগুলো সেই ভুলগুলো ধরে যেগুলো লোকাল YAML-parse-এ ধরা পড়ে না কিন্তু রাতের রানকে শুরুতেই
(startup_failure) বা নীরবে (job কখনো না চলা) ভাঙে: অনাহূত/অনাথ ফাইল, caller-এর চেয়ে বেশি permission,
undeclared input, অন্য ফাইলের job-এ `needs.*`, tier gate হারানো, summary-র needs থেকে বাদ পড়া।
"""

from __future__ import annotations

import re

import pytest
import yaml
from nightly_ops_support import LOCAL_CALL, UMBRELLA, WORKFLOWS, called_files, nightly_workflow

LEVEL = {"none": 0, "read": 1, "write": 2}
TIER = "resolve-execution-tier"
TIER_INPUTS = {"execution_tier", "is_local_online"}
MAX_PART_LINES = 800  # বাংলা: split-এর উদ্দেশ্য — প্রতিটি অংশ ছোট ও পর্যালোচনাযোগ্য থাকুক


def _load(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


UMB = _load(UMBRELLA)
DISPATCH = UMB[True]["workflow_dispatch"]["inputs"]
CALLERS = {jid: job for jid, job in UMB["jobs"].items() if str(job.get("uses", "")).startswith(LOCAL_CALL)}
PARTS = {jid: WORKFLOWS / job["uses"][len(LOCAL_CALL):] for jid, job in CALLERS.items()}


def test_umbrella_is_the_only_trigger_and_every_part_is_called_exactly_once():
    on_disk = sorted(p.name for p in WORKFLOWS.glob("_nightly-*.yml"))
    called = sorted(p.name for p in called_files())
    assert called == on_disk, "every _nightly-*.yml must be called by ops-maintenance.yml, exactly once"
    assert len(set(called)) == len(called)
    for path in PARTS.values():
        assert list(_load(path)[True]) == ["workflow_call"], f"{path.name} must not have its own triggers"
    assert set(UMB[True]) == {"schedule", "workflow_dispatch"}


@pytest.mark.parametrize("caller_id", sorted(CALLERS))
def test_caller_passes_exactly_the_declared_inputs_with_matching_types(caller_id):
    caller, part = CALLERS[caller_id], _load(PARTS[caller_id])
    declared = part[True]["workflow_call"].get("inputs") or {}
    passed = caller.get("with") or {}
    assert set(passed) == set(declared), PARTS[caller_id].name
    needs = caller.get("needs") or []
    for name, value in passed.items():
        if name in TIER_INPUTS:
            assert TIER in needs, f"{caller_id}: tier output passed without needs: [{TIER}]"
            assert value == f"${{{{ needs.{TIER}.outputs.{name} }}}}"
            assert declared[name]["type"] == "string"
            continue
        # বাংলা মন্তব্য: GitHub workflow_dispatch-এ সর্বোচ্চ ২৫টি input সীমা; shared reusable-এর
        # non-dispatch input-এ caller যদি তার declared default-ই স্থিরভাবে পাঠায় (যেমন rollback_service='none'), তা বৈধ।
        if name not in DISPATCH and "default" in declared[name] and value == declared[name]["default"]:
            continue
        assert name in DISPATCH, f"{caller_id}: {name} is neither a tier output nor a dispatch input"
        assert declared[name]["type"] == DISPATCH[name]["type"]
        # বাংলা: একই নামে pass-through — schedule-এ null→false/'' (যেকোনো `== true`/`format()` শর্তে অভিন্ন)
        want = (f"${{{{ inputs.{name} == true }}}}" if DISPATCH[name]["type"] == "boolean"
                else f"${{{{ inputs.{name} || '' }}}}")
        assert value == want, f"{caller_id}.{name}"
    assert caller.get("secrets") == "inherit"


@pytest.mark.parametrize("caller_id", sorted(CALLERS))
def test_part_only_reads_its_own_inputs_and_its_own_jobs(caller_id):
    path = PARTS[caller_id]
    part, text = _load(path), path.read_text(encoding="utf-8")
    declared = set(part[True]["workflow_call"].get("inputs") or {})
    assert set(re.findall(r"\binputs\.(\w+)", text)) <= declared, path.name
    local = set(part["jobs"])
    for job_id, job in part["jobs"].items():
        needs = job.get("needs") or []
        assert set([needs] if isinstance(needs, str) else needs) <= local, f"{path.name}:{job_id}"
    assert set(re.findall(r"\bneeds\.([\w-]+)\.", text)) <= local, f"{path.name}: cross-file needs.* reference"


@pytest.mark.parametrize("caller_id", sorted(CALLERS))
def test_called_jobs_never_ask_for_more_than_the_caller_grants(caller_id):
    # বাংলা: বেশি চাইলে GitHub পুরো nightly রান শুরুই করে না (startup_failure)।
    granted = CALLERS[caller_id].get("permissions") or UMB["permissions"]
    part = _load(PARTS[caller_id])
    for job_id, job in part["jobs"].items():
        for scope, level in (job.get("permissions") or part["permissions"]).items():
            assert LEVEL[level] <= LEVEL[granted.get(scope, "none")], f"{PARTS[caller_id].name}:{job_id} {scope}"


def test_parts_keep_the_umbrella_env_and_stay_short():
    for path in PARTS.values():
        assert _load(path).get("env") == UMB["env"], path.name
        assert len(path.read_text(encoding="utf-8").splitlines()) <= MAX_PART_LINES, path.name


def test_tier_dependent_jobs_stay_behind_the_preflight():
    # বাংলা: tier output পড়ে এমন প্রতিটি job কার্যকরভাবে preflight-এর পরে চলে (caller needs-এর মাধ্যমে)।
    for job_id, job in nightly_workflow()["jobs"].items():
        if f"needs.{TIER}.outputs." in str(job):
            assert TIER in (job.get("needs") or []), job_id


def test_warning_summary_waits_for_every_part():
    # 2026-12-16 fix (born-broken pointer): the warning observer lives in
    # unified-pipeline.yml and must wait for EVERY other unified job before summarizing.
    from workflow_split_support import unified_jobs
    jobs = unified_jobs()
    needs = set(jobs["warning-summary"]["needs"])
    assert needs == set(jobs) - {"warning-summary"}
