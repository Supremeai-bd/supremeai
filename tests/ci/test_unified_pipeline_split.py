"""Contract for the split "SupremeAI Unified CI/CD Pipeline" workflow.

বাংলা: `unified-pipeline.yml` = umbrella (একমাত্র trigger + গেট/queue/CD কেন্দ্র); ops/mirror/queue-ops
job-গুলো `_ci-*.yml`-এ (on: workflow_call, একই রান)। reusable অংশের job-এর check নাম হয়
`Caller / Job` — তাই required check আর যে job-কে script নাম ধরে খোঁজে সেগুলো umbrella-তেই থাকতে হবে।
এই টেস্টগুলো সেই ভুল ধরে যা লোকাল YAML-parse-এ ধরা পড়ে না: অনাহূত/অনাথ অংশ, caller-এর চেয়ে বেশি
permission (startup_failure), undeclared input, অন্য ফাইলের job-এ `needs.*`, check-নাম বদলে
required/recovery/timing ম্যাচ ভেঙে যাওয়া, summary-র needs থেকে বাদ পড়া।
"""

from __future__ import annotations

import re

import pytest
import yaml
from workflow_split_support import LOCAL_CALL, UNIFIED, UNIFIED_PREFIX, WORKFLOWS, called_files, unified_jobs

from scripts.ci import analyze_pipeline_timing, owner_approval, pr_recovery_gate, sync_pr_queue_labels

LEVEL = {"none": 0, "read": 1, "write": 2}
TIER = "resolve-execution-tier"
MAX_PART_LINES = 800
# বাংলা: main-এর branch protection-এর required checks (gh api …/branches/main → protection)।
REQUIRED_CHECKS = {"PR Landing Decision", "PR Verification", "Tier 1: Cheap fatal syntax & workflow checks"}


def _load(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


UMB = _load(WORKFLOWS / UNIFIED)
DISPATCH = UMB[True]["workflow_dispatch"]["inputs"]
CALLERS = {jid: job for jid, job in UMB["jobs"].items() if str(job.get("uses", "")).startswith(LOCAL_CALL + UNIFIED_PREFIX)}
PARTS = {jid: WORKFLOWS / job["uses"][len(LOCAL_CALL):] for jid, job in CALLERS.items()}
TOP_NAMES = {job["name"] for job in UMB["jobs"].values() if "uses" not in job}  # বাংলা: শুধু এরাই নিজ নামে check
MOVED_NAMES = {job["name"] for path in PARTS.values() for job in _load(path)["jobs"].values()}


def test_umbrella_is_the_only_trigger_and_every_part_is_called_exactly_once():
    on_disk = sorted(p.name for p in WORKFLOWS.glob(UNIFIED_PREFIX + "*.yml"))
    called = sorted(p.name for p in called_files(UNIFIED, UNIFIED_PREFIX))
    assert called == on_disk and len(set(called)) == len(called) >= 1
    for path in PARTS.values():
        assert list(_load(path)[True]) == ["workflow_call"], f"{path.name} must not have its own triggers"
    assert {"push", "schedule", "workflow_dispatch"} <= set(UMB[True])
    assert "pull_request" not in UMB[True]  # বাংলা (#2220 ধাপ ৪খ): PR CI = PR-mode dispatch (pr-queue-events)


@pytest.mark.parametrize("caller_id", sorted(CALLERS))
def test_caller_passes_exactly_the_declared_inputs_with_matching_types(caller_id):
    caller, part = CALLERS[caller_id], _load(PARTS[caller_id])
    declared = (part[True]["workflow_call"] or {}).get("inputs") or {}
    passed = caller.get("with") or {}
    assert set(passed) == set(declared), PARTS[caller_id].name
    for name, value in passed.items():
        assert declared[name]["type"] == "string" and declared[name]["default"] == ""
        if value == f"${{{{ needs.{TIER}.outputs.{name} }}}}":
            assert TIER in (caller.get("needs") or []), f"{caller_id}: tier output passed without needs"
            continue
        assert name in DISPATCH and DISPATCH[name]["type"] in {"string", "choice"}, f"{caller_id}.{name}"
        assert value == f"${{{{ inputs.{name} || '' }}}}", f"{caller_id}.{name}"  # বাংলা: একই নামে pass-through
    assert caller.get("secrets") == "inherit"


@pytest.mark.parametrize("caller_id", sorted(CALLERS))
def test_part_only_reads_its_own_inputs_and_its_own_jobs(caller_id):
    path = PARTS[caller_id]
    part, text = _load(path), path.read_text(encoding="utf-8")
    declared = set((part[True]["workflow_call"] or {}).get("inputs") or {})
    assert set(re.findall(r"\binputs\.(\w+)", text)) <= declared, path.name
    assert "github.event.inputs" not in text, f"{path.name}: dispatch inputs arrive via `inputs.*`"
    local = set(part["jobs"])
    for job_id, job in part["jobs"].items():
        needs = job.get("needs") or []
        assert set([needs] if isinstance(needs, str) else needs) <= local, f"{path.name}:{job_id}"
    assert set(re.findall(r"\bneeds\.([\w-]+)\.", text)) <= local, f"{path.name}: cross-file needs.* reference"


@pytest.mark.parametrize("caller_id", sorted(CALLERS))
def test_called_jobs_never_ask_for_more_than_the_caller_grants(caller_id):
    # বাংলা: বেশি চাইলে GitHub পুরো pipeline রান শুরুই করে না (startup_failure) — প্রতি PR/push-এ।
    granted = CALLERS[caller_id]["permissions"]
    part = _load(PARTS[caller_id])
    assert part["permissions"] == UMB["permissions"], PARTS[caller_id].name
    for job_id, job in part["jobs"].items():
        for scope, level in (job.get("permissions") or part["permissions"]).items():
            assert LEVEL[level] <= LEVEL[granted.get(scope, "none")], f"{PARTS[caller_id].name}:{job_id} {scope}"


def test_parts_carry_no_env_and_stay_short():
    assert "env" not in UMB, "umbrella env would not reach the parts — pass it explicitly"
    for path in PARTS.values():
        assert "env" not in _load(path), path.name
        assert len(path.read_text(encoding="utf-8").splitlines()) <= MAX_PART_LINES, path.name


def test_required_and_name_matched_checks_stay_top_level():
    # Bangla (queue retired): the PR-lane required checks (PR Verification / PR Landing
    # Decision / Guardian) retired with the PR-queue lane - ci-pr.yml's own job names are
    # the PR required checks now. The unified umbrella keeps its main-lane checks top-level.
    exact = {"Tier 1: Cheap fatal syntax & workflow checks"}
    assert exact <= TOP_NAMES
    alive = {(m, j) for m, j in pr_recovery_gate.JOB_NAME_MAP if j in UMB["jobs"]}
    for marker, job_id in alive:  # বাংলা: না মিললে mixed failure-এ ওই gate পুনর্যাচাই ছাড়াই skip
        assert UMB["jobs"][job_id].get("uses") is None, job_id
        assert pr_recovery_gate.map_job_name(UMB["jobs"][job_id]["name"]) == job_id, marker
    # Bangla (queue retired): the cancel-role prefix belonged to the PR-lane
    # cancel-on-tier1-fail job (deleted) - only main-lane roles must stay present.
    for role, prefix in analyze_pipeline_timing.JOB_PREFIXES.items():
        if role != "cancel":
            assert any(name.startswith(prefix) for name in TOP_NAMES), prefix
    ci_pr = yaml.safe_load((WORKFLOWS / "ci-pr.yml").read_text(encoding="utf-8"))["jobs"]
    assert {"checks", "tests", "codeql", "auto-merge"} <= set(ci_pr)
    for name in MOVED_NAMES:  # বাংলা: substring ম্যাচে ভুল job ধরা পড়বে না
        assert not any(marker in name for marker, _ in pr_recovery_gate.JOB_NAME_MAP), name
        assert not name.startswith("Tier ") and name not in exact, name


def test_summary_waits_for_every_part_and_the_effective_graph_resolves():
    summary_needs = UMB["jobs"]["warning-summary"]["needs"]
    assert set(CALLERS) <= set(summary_needs)
    jobs = unified_jobs()
    for job_id, job in jobs.items():
        needs = job.get("needs") or []
        assert set([needs] if isinstance(needs, str) else needs) <= set(jobs), job_id
    state: dict[str, int] = {}

    def visit(node: str) -> None:
        assert state.get(node) != 1, f"needs cycle through {node}"
        if state.get(node) == 2:
            return
        state[node] = 1
        needs = jobs[node].get("needs") or []
        for parent in [needs] if isinstance(needs, str) else needs:
            visit(parent)
        state[node] = 2

    for job_id in jobs:
        visit(job_id)
