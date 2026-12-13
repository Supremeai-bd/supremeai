"""Base-refresh reuse: after main moves, full CI only when main's change can interact with the PR.

বাংলা (মালিকের নিয়ম, ২০২৬-১২-১০): disjoint হলে Heavy/CodeQL-এর পুরনো প্রমাণ বহাল (Tier-1 আবার চলে); একই path,
shared/core, import graph বা reference-এ মিথস্ক্রিয়া — বা প্রমাণ-ঘাটতি — হলে full CI। landing guard দাবিটা
স্বাধীনভাবে আবার প্রমাণ করে; আর base সরলে পুরনো run-এর rerun (নিশ্চিত `pr_base_changed`) আর কখনো নয়।
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from scripts.ci import base_refresh_reuse as reuse
from scripts.ci import bounded_pr_recovery as bounded
from scripts.ci import queue_landing_hold as qlh
from scripts.ci import tiny_brain_pr_guard as guard

ROOT = Path(__file__).resolve().parents[2]
REPO = "Supremeai-bd/supremeai"
HEAD, BASE, SRC, MERGE, OTHER = ("a" * 40, "b" * 40, "c" * 40, "d" * 40, "f" * 40)


def f(name, patch="@@ -1 +1 @@\n-old\n+new", status="modified", previous=None):
    item = {"filename": name, "status": status, "patch": patch, "changes": 2}
    if previous:
        item["previous_filename"] = previous
    return item


# ── classify: when is main's change provably unable to interact? ────────────────────────────


def test_disjoint_change_is_reused():
    pr = [f("core/learning/planner.py")]
    main = [f("core/billing/invoice.py"), f("docs/notes.md")]
    contents = {"core/learning/planner.py": "import json\nfrom core.learning import memory\n",
                "core/billing/invoice.py": "from decimal import Decimal\n", "docs/notes.md": "billing notes\n"}
    assert reuse.classify(pr, main, contents) == (True, "disjoint")


def test_unchanged_main_is_reused():
    assert reuse.classify([f("a.py")], [], {}) == (True, "main_unchanged")


@pytest.mark.parametrize("main_name,previous", [("core/x.py", None), ("core/new.py", "core/x.py")])
def test_same_path_on_both_sides_needs_full_ci(main_name, previous):
    reused, reason = reuse.classify([f("core/x.py")], [f(main_name, previous=previous)], {})
    assert not reused and reason == "overlap:core/x.py"


@pytest.mark.parametrize("path", [
    "requirements.txt", "requirements-dev.txt", "pyproject.toml", "package-lock.json", "core/sub/conftest.py",
    ".github/workflows/unified-pipeline.yml", "scripts/ci/gh_transport.py", "tests/fixtures/x.json",
    "Dockerfile.api", "config/owner_approvers.json", "web/tsconfig.base.json",
])
def test_shared_or_core_change_in_main_needs_full_ci(path):
    reused, reason = reuse.classify([f("core/learning/planner.py")], [f(path)], {})
    assert not reused and reason == f"shared:{path}"


# ── #2094 C: SHARED_PREFIXES narrowed to gate-core ──────────────────────────────────────────


@pytest.mark.parametrize("path", [
    "scripts/ci/base_refresh_reuse.py", "scripts/ci/run_all_guards.py", "scripts/ci/gh_transport.py",
    "scripts/ci/landing_decision_compose.py", "scripts/ci/pr_recovery_gate.py",
    "scripts/ci/tiny_brain_pr_guard.py", "scripts/ci/line_budget_guard.py",
    "scripts/ci/architecture_gap_guardian.py", "scripts/ci/deploy_preflight_gate.py",
    "scripts/ci/check_dockerfile_security.py", "scripts/ci/detect_new_duplicates.py",
    "scripts/ci/audit_something.py",
])
def test_gate_core_in_scripts_ci_stays_global(path):
    """বাংলা: গেট-কোর স্ক্রিপ্টের বদল কখনোই disjoint নয় — প্রমাণ সবসময় FULL।"""
    reused, reason = reuse.classify([f("core/learning/planner.py")], [f(path)], {})
    assert not reused and reason == f"shared:{path}"


@pytest.mark.parametrize("path", [
    "config/owner_approvers.json", "config/labels.yml", "config/pr_pipeline_queue.yaml",
    "config/service_registry.yaml", "config/openapi_parity_baseline.json",
    "config/ci/pr-battery.args", "config/ci/full-suite-baseline.json",
])
def test_guard_read_config_stays_global(path):
    """বাংলা: গার্ড/CI নিজে যে config পড়ে, তার বদলও কখনো disjoint নয়।"""
    reused, reason = reuse.classify([f("core/learning/planner.py")], [f(path)], {})
    assert not reused and reason == f"shared:{path}"


@pytest.mark.parametrize("path", [
    "scripts/ci/issue_lifecycle_categories.py", "scripts/ci/b2_shim_inventory.py",
    "scripts/ci/apply_label.py", "scripts/ci/label_policy.py",
])
def test_non_gate_script_in_ci_is_judged_by_import_and_reference(path):
    """বাংলা (#2094 C): গেট-কোর নয় এমন স্ক্রিপ্ট আর স্বয়ংক্রিয়ভাবে global নয়।

    PR নিজের কাজ চালিয়ে যায়; Δmain-এর এই ফাইল import/reference ছাড়া disjoint।
    """
    pr = [f("core/learning/planner.py")]
    contents = {"core/learning/planner.py": "import json\n", path: "X = 1\n"}
    assert reuse.classify(pr, [f(path)], contents) == (True, "disjoint")


@pytest.mark.parametrize("path", ["config/web_surfaces.yaml", "config/free_tier_policy.json"])
def test_non_guard_config_is_judged_by_reference(path):
    """বাংলা (#2094 C): গার্ড-পঠিত নয় এমন config reference ছাড়া আর FULL করায় না।"""
    pr = [f("core/learning/planner.py")]
    contents = {"core/learning/planner.py": "import json\n", path: "a: 1\n"}
    assert reuse.classify(pr, [f(path)], contents) == (True, "disjoint")


def test_non_guard_config_referenced_by_pr_still_needs_full_ci():
    """বাংলা: narrowing-এর পরেও fail-closed অটুট — PR-এর লেখায় config-এর নাম থাকলে FULL।"""
    pr, main = [f("core/learning/planner.py")], [f("config/web_surfaces.yaml")]
    contents = {
        "core/learning/planner.py": "SURFACES = 'config/web_surfaces.yaml'\n",
        "config/web_surfaces.yaml": "a: 1\n",
    }
    reused, reason = reuse.classify(pr, main, contents)
    assert not reused and reason == "reference:pr:core/learning/planner.py->web_surfaces.yaml"


def test_non_gate_script_imported_by_pr_still_needs_full_ci():
    """বাংলা: গেট-কোর নয় এমন স্ক্রিপ্ট Δmain-এ বদলালেও, PR সেটি import করলে FULL।"""
    pr, main = [f("core/learning/planner.py")], [f("scripts/ci/label_policy.py")]
    contents = {
        "core/learning/planner.py": "from scripts.ci import label_policy\n",
        "scripts/ci/label_policy.py": "X = 1\n",
    }
    reused, reason = reuse.classify(pr, main, contents)
    assert not reused and reason.startswith("import:pr:core/learning/planner.py:")


def test_narrowed_prefixes_are_not_widened_by_accident():
    """বাংলা: mutation-kill — কেউ `scripts/ci/` বা `config/` পুরোটা ফিরিয়ে দিলে এখানে ধরা পড়বে।"""
    assert not reuse.is_shared("scripts/ci/issue_lifecycle_categories.py")
    assert not reuse.is_shared("config/web_surfaces.yaml")
    assert reuse.is_shared("scripts/ci/line_budget_guard.py")
    assert reuse.is_shared("config/ci/module_layout_baseline.json")
    assert "scripts/ci/" not in reuse.SHARED_PREFIXES
    assert "config/" not in reuse.SHARED_PREFIXES
    assert ".github/" in reuse.SHARED_PREFIXES and "scripts/lib/" in reuse.SHARED_PREFIXES


def test_shared_basenames_still_global_after_narrowing():
    """বাংলা: narrowing শুধু prefix দুটোকে ছুঁয়েছে — basename নিয়ম (manifest/lock/Dockerfile) অটুট।"""
    for name in ("requirements.txt", "pyproject.toml", "Dockerfile.api", "conftest.py", "package-lock.json"):
        assert reuse.is_shared(f"web/{name}"), name


@pytest.mark.parametrize("pr_source", [
    "from core.billing.invoice import total\n",   # absolute
    "from billing.invoice import total\n",        # PYTHONPATH core/ root
    "import core.billing\n",                      # package import of a changed submodule
    "from ..billing import invoice\n",            # relative (core/learning/ -> core/billing)
])
def test_pr_importing_a_module_main_changed_needs_full_ci(pr_source):
    pr, main = [f("core/learning/planner.py")], [f("core/billing/invoice.py")]
    contents = {"core/learning/planner.py": pr_source, "core/billing/invoice.py": "X = 1\n"}
    reused, reason = reuse.classify(pr, main, contents)
    assert not reused and reason.startswith("import:pr:core/learning/planner.py:")


def test_main_importing_a_module_the_pr_changed_needs_full_ci():
    """বাংলা: উল্টো দিক — main-এর নতুন test/code PR-এর বদলানো module ব্যবহার করে।"""
    pr, main = [f("core/learning/planner.py")], [f("tests/test_new_feature.py")]
    contents = {"core/learning/planner.py": "X = 1\n",
                "tests/test_new_feature.py": "from core.learning.planner import plan\n"}
    reused, reason = reuse.classify(pr, main, contents)
    assert not reused and reason.startswith("import:main:tests/test_new_feature.py:")


def test_non_python_reference_needs_full_ci():
    pr, main = [f("core/learning/planner.py")], [f("data/routing_table.json")]
    contents = {"core/learning/planner.py": 'TABLE = Path("data/routing_table.json")\n',
                "data/routing_table.json": "{}"}
    reused, reason = reuse.classify(pr, main, contents)
    assert not reused and reason == "reference:pr:core/learning/planner.py->routing_table.json"


@pytest.mark.parametrize("contents,reason", [
    ({"core/a.py": "def broken(:\n", "core/b.py": "X = 1\n"}, "unproven:unparseable:core/a.py"),
    ({"core/b.py": "X = 1\n"}, "unproven:content_unavailable:core/a.py"),
])
def test_missing_or_unparseable_evidence_is_full_ci_not_a_guess(contents, reason):
    assert reuse.classify([f("core/a.py")], [f("core/b.py")], contents) == (False, reason)


def test_removed_files_need_no_content():
    pr, main = [f("core/a.py", status="removed")], [f("core/b.py")]
    assert reuse.classify(pr, main, {"core/b.py": "X = 1\n"}) == (True, "disjoint")


def test_patch_print_ignores_hunk_order_but_not_content():
    one = [f("x.py", patch="@@ -1 +1 @@\n-a\n+b\n@@ -9 +9 @@\n-c\n+d")]
    reordered = [f("x.py", patch="@@ -9 +9 @@\n-c\n+d\n@@ -1 +1 @@\n-a\n+b")]
    changed = [f("x.py", patch="@@ -1 +1 @@\n-a\n+B\n@@ -9 +9 @@\n-c\n+d")]
    assert reuse.patch_print(one) == reuse.patch_print(reordered) != reuse.patch_print(changed)
    assert reuse.patch_print([{"filename": "img.png", "status": "modified", "changes": 3}]) is None


# ── decide: evidence gathering (fake GitHub) ───────────────────────────────────────────────


def job(name, conclusion="success"):
    return {"name": name, "conclusion": conclusion}


FULL_JOBS = [job("PR Verification"), job("Tier 2: Heavy Test Battery (GitHub Ubuntu - Priority 3) (battery)"),
             job("Tier 2: Heavy Test Battery (GitHub Ubuntu - Priority 3) (guards)"), job("Analyze (python)"),
             # বাংলা: আসল run-এ (48611386506) অন্য tier-গুলো সবসময় skipped থাকে
             job("Tier 2: Heavy Test Battery (Render CI Runner - Priority 2)", "skipped"),
             job("Tier 2: Heavy Test Battery (GitHub Ubuntu Emergency - Priority 4)", "skipped")]


class Api:
    def __init__(self, *, pr_files, src_files=None, main_files=(), jobs=FULL_JOBS, contents=None, pr=None, other=False):
        self.pr = pr or {"number": 7, "head": {"sha": HEAD, "ref": "feature/x"}, "base": {"sha": BASE},
                         "changed_files": len(pr_files)}
        self.files = {(BASE, HEAD): list(pr_files), (BASE, SRC): list(src_files if src_files is not None else pr_files),
                      (SRC, BASE): list(main_files), (BASE, OTHER): [f("core/other/thing.py")]}
        self.other = other
        self.jobs, self.contents, self.calls = jobs, contents or {}, []

    def __call__(self, endpoint):
        self.calls.append(endpoint)
        if endpoint == f"repos/{REPO}/pulls/7":
            return self.pr
        if "/actions/workflows/unified-pipeline.yml/runs?" in endpoint:
            assert "branch=feature%2Fx" in endpoint and "event=" not in endpoint
            other = [{"id": 3, "event": "pull_request", "head_sha": OTHER, "conclusion": "success"}] if self.other else []
            return {"workflow_runs": [{"id": 1, "event": "pull_request", "head_sha": HEAD, "conclusion": "success"}, *other,
                                      {"id": 2, "event": "pull_request", "head_sha": SRC, "conclusion": "success"}]}
        if endpoint.startswith(f"repos/{REPO}/actions/runs/3/jobs"):
            return {"jobs": FULL_JOBS}  # বাংলা: একই branch-এ আগের অন্য PR (#2057→#2062) — patch আলাদা
        if endpoint.startswith(f"repos/{REPO}/actions/runs/2/jobs"):
            return {"jobs": self.jobs}
        if "/compare/" in endpoint:
            left, right = endpoint.split("/compare/")[1].split("?")[0].split("...")
            return {"files": self.files[(left, right)]}
        if "/contents/" in endpoint:
            path = endpoint.split("/contents/")[1].split("?")[0]
            text = self.contents[path]
            return {"encoding": "base64", "content": base64.b64encode(text.encode()).decode()}
        raise AssertionError(endpoint)


DISJOINT = dict(pr_files=[f("core/learning/planner.py")], main_files=[f("core/billing/invoice.py")],
                contents={"core/learning/planner.py": "X = 1\n", "core/billing/invoice.py": "Y = 2\n"})


def test_decide_reuses_a_fully_verified_identical_pr_after_a_disjoint_main_move():
    result = reuse.decide(REPO, 7, HEAD, BASE, api=Api(**DISJOINT))
    assert result == {"reuse": True, "reason": "disjoint", "source_run": 2, "source_head": SRC, "main_files": 1}


def test_decide_skips_a_newer_green_run_of_a_different_pr_on_a_reused_branch():
    """বাংলা (আসল ঘটনা): arena branch-এ #2057-এর পরে #2062 — সবচেয়ে নতুন সবুজ run অন্য patch-এর।"""
    assert reuse.decide(REPO, 7, HEAD, BASE, api=Api(**DISJOINT, other=True))["source_run"] == 2
    only_other = Api(**DISJOINT, other=True, jobs=[job("PR Verification", "failure")])
    assert reuse.decide(REPO, 7, HEAD, BASE, api=only_other)["reason"] == "pr_changes_differ_from_verified_head"


@pytest.mark.parametrize("override,reason", [
    ({"pr": {"number": 7, "head": {"sha": "e" * 40, "ref": "feature/x"}, "base": {"sha": BASE}, "changed_files": 1}},
     "candidate_not_current"),
    ({"jobs": [j if not j["name"].startswith("Analyze") else job("Analyze (python)", "skipped") for j in FULL_JOBS]},
     "no_fully_verified_previous_head"),
    ({"jobs": [j for j in FULL_JOBS if "Heavy" not in j["name"]]}, "no_fully_verified_previous_head"),
    ({"jobs": FULL_JOBS[:1] + [job(FULL_JOBS[1]["name"], "skipped")] + FULL_JOBS[2:]},
     "no_fully_verified_previous_head"),
    ({"jobs": [j if "Heavy" not in j["name"] else job(j["name"], "skipped") for j in FULL_JOBS]},
     "no_fully_verified_previous_head"),
    ({"jobs": FULL_JOBS[:4] + [job(FULL_JOBS[4]["name"], "failure"), FULL_JOBS[5]]}, "no_fully_verified_previous_head"),
    ({"jobs": FULL_JOBS[:1] + [job(FULL_JOBS[1]["name"], "skipped")] + FULL_JOBS[2:4]
      + [job(FULL_JOBS[4]["name"]), FULL_JOBS[5]]}, "no_fully_verified_previous_head"),
    ({"jobs": [j for j in FULL_JOBS if not j["name"].startswith("Analyze")]}, "no_fully_verified_previous_head"),
    ({"jobs": FULL_JOBS + [job("Analyze (javascript-typescript)", "failure")]}, "no_fully_verified_previous_head"),
    ({"src_files": [f("core/learning/planner.py", patch="@@ -1 +1 @@\n-old\n+other")]},
     "pr_changes_differ_from_verified_head"),
    ({"main_files": [f(f"docs/n{i}.md") for i in range(reuse.MAX_MAIN_FILES + 1)]}, "main_delta_too_large_to_prove"),
    ({"main_files": [f(f"docs/n{i}.md") for i in range(reuse.COMPARE_FILE_CAP)]},
     "unproven:compare_incomplete:cccccccc...bbbbbbbb"),
])
def test_decide_falls_back_to_full_ci_without_complete_evidence(override, reason):
    assert reuse.decide(REPO, 7, HEAD, BASE, api=Api(**{**DISJOINT, **override}))["reason"] == reason


def test_decide_api_failure_is_full_ci():
    def broken(endpoint):
        raise RuntimeError("503")
    assert reuse.decide(REPO, 7, HEAD, BASE, api=broken) == {
        "reuse": False, "reason": "evidence_unavailable:RuntimeError"}


# ── landing guard: a claimed reuse is re-proven in trusted code ─────────────────────────────


def hosted_results(reuse_mode="true", heavy="skipped", codeql="skipped", tier="github-ubuntu-render-backend"):
    results = {name: {"result": "success"} for name in (
        "guardian-preflight", "fatal-gate", "edge-gateway-gate", "syntax-and-governance-gate", "fast-gate",
        "runtime-readiness")}
    results[guard.RESOLVE] = {"result": "success", "outputs": {"execution_tier": tier, "reuse_mode": reuse_mode}}
    results["codeql"] = {"result": codeql}
    results[guard.FALLBACK] = {"result": heavy}
    return results


def test_guard_accepts_skipped_heavy_and_codeql_only_when_reuse_is_reproven():
    assert guard.ci_block_reason(hosted_results(), MERGE, lambda: True) is None
    assert guard.ci_block_reason(hosted_results(), MERGE, lambda: False) == "reuse_evidence_invalid"
    assert guard.ci_block_reason(hosted_results(), MERGE) == "reuse_evidence_invalid"

def test_guard_accepts_scope_skipped_codeql_when_no_languages_changed():
    """verify-pr accepts codeql skipped when codeql_languages == [] (no Python/JS changed).
    The landing guard must match: only explicit "[]" is accepted (fail-closed); no reuse proof."""
    results = hosted_results(reuse_mode="false", codeql="skipped", heavy="success")
    results[guard.RESOLVE]["outputs"]["codeql_languages"] = "[]"
    assert guard.ci_block_reason(results, MERGE) is None

    missing = hosted_results(reuse_mode="false", codeql="skipped", heavy="success")
    assert guard.ci_block_reason(missing, MERGE) == "ci_not_success:codeql"

    not_empty = hosted_results(reuse_mode="false", codeql="skipped", heavy="success")
    not_empty[guard.RESOLVE]["outputs"]["codeql_languages"] = "[\"python\"]"
    assert guard.ci_block_reason(not_empty, MERGE) == "ci_not_success:codeql"

    malformed = hosted_results(reuse_mode="false", codeql="skipped", heavy="success")
    malformed[guard.RESOLVE]["outputs"]["codeql_languages"] = "[]oops"
    assert guard.ci_block_reason(malformed, MERGE) == "ci_not_success:codeql"


def test_guard_evaluate_reproves_reuse_with_its_own_api(monkeypatch):
    """বাংলা: আসল evaluate() — workflow-এর reuse_mode দাবি trusted decide() দিয়ে আবার প্রমাণ হয়।"""
    def broken(endpoint):
        raise RuntimeError("503")
    blocked = guard.evaluate(7, needs=hosted_results(), head_sha=HEAD, base_sha=BASE, merge_sha=MERGE,
                             repo=REPO, api=broken)
    assert blocked == {"decision": guard.BLOCKED, "reason": "reuse_evidence_invalid"}
    proven = Api(**DISJOINT)

    def past_ci_gate(endpoint):  # বাংলা: CI gate পেরোলে পরের candidate-check-এ পৌঁছায় (KeyError → BLOCKED)
        try:
            return proven(endpoint)
        except AssertionError:
            raise KeyError(endpoint) from None
    result = guard.evaluate(7, needs=hosted_results(), head_sha=HEAD, base_sha=BASE, merge_sha=MERGE,
                            repo=REPO, api=past_ci_gate)
    assert result["reason"] != "reuse_evidence_invalid" and result["reason"] != "ci_not_success:codeql"
    monkeypatch.setitem(sys.modules, "base_refresh_reuse", None)
    monkeypatch.setitem(sys.modules, "scripts.ci.base_refresh_reuse", None)
    missing = guard.evaluate(7, needs=hosted_results(), head_sha=HEAD, base_sha=BASE, merge_sha=MERGE,
                             repo=REPO, api=past_ci_gate)
    assert missing == {"decision": guard.BLOCKED, "reason": "reuse_evidence_invalid"}


@pytest.mark.parametrize("kwargs,reason", [
    ({"reuse_mode": "false"}, "ci_not_success:codeql"),
    ({"reuse_mode": "false", "codeql": "success"}, f"ci_not_success:{guard.FALLBACK}"),
    ({"heavy": "failure"}, f"ci_not_success:{guard.FALLBACK}"),
    ({"codeql": "failure"}, "ci_not_success:codeql"),
    ({"tier": "render-ci-runner"}, "ci_not_success:codeql"),
])
def test_guard_never_turns_a_real_failure_or_unclaimed_skip_into_success(kwargs, reason):
    assert guard.ci_block_reason(hosted_results(**kwargs), MERGE, lambda: True) == reason


def test_guard_does_not_reverify_when_nothing_was_reused():
    calls = []
    assert guard.ci_block_reason(hosted_results(heavy="success", codeql="success"), MERGE,
                                 lambda: calls.append(1) or False) is None
    assert calls == []


def test_guard_reuse_skip_never_covers_other_jobs():
    results = hosted_results()
    results["fast-gate"] = {"result": "skipped"}
    assert guard.ci_block_reason(results, MERGE, lambda: True) == "ci_not_success:fast-gate"


# ── stale base: never re-run an old run, update the branch ──────────────────────────────────


class WakeApi:
    def __init__(self, jobs):
        self.jobs, self.writes = jobs, []

    def __call__(self, *args, payload=None, check=True):
        if args[0] == "-X":
            self.writes.append((args[1], args[2], payload))
            return {}
        if "/runs?head_sha=" in args[0]:
            return {"workflow_runs": [{"id": 41, "event": "pull_request", "head_sha": HEAD, "status": "completed", "conclusion": "success"}]}
        return {"jobs": self.jobs}


GREEN = [{"name": "PR Verification", "status": "completed", "conclusion": "success"},
         {"name": "PR Landing Decision", "status": "completed", "conclusion": "success", "id": 42}]
WAITING = [{"name": "PR Verification", "status": "completed", "conclusion": "skipped"},
           {"name": "PR Landing Decision", "status": "completed", "conclusion": "skipped", "id": 42}]


@pytest.mark.parametrize("jobs", [GREEN, WAITING])
def test_stale_base_wake_updates_the_branch_instead_of_rerunning_the_stale_run(jobs):
    api = WakeApi(jobs)
    assert qlh.wake_landing(REPO, HEAD, api=api, base_current=False, pr_number=7) == "update_branch"
    assert api.writes == [("PUT", f"repos/{REPO}/pulls/7/update-branch", {"expected_head_sha": HEAD})]
    api = WakeApi(jobs)
    assert qlh.wake_landing(REPO, HEAD, api=api, base_current=False) == "base_stale" and api.writes == []


def test_bounded_recovery_updates_a_behind_pr_whose_guardian_failed_instead_of_rerunning():
    def pr(num, state, failed):
        return {"number": num, "labels": ["hold:ci-failed"], "mergeable": "MERGEABLE", "mergeStateStatus": state,
                "headRefOid": str(num) * 40, "comments": [],
                "latest_run": {"id": num * 10, "conclusion": "failure", "failed_jobs": failed}}
    guardian = ["Tier 1: Guardian review & semantic preflight", "PR Verification"]
    plan = bounded.plan_recovery([pr(1, "BEHIND", guardian), pr(2, "BEHIND", ["Tier 1: Fast Safety Gate"]),
                                  pr(3, "CLEAN", guardian)], max_batch=5)
    assert [(r["number"], r["action"]) for r in plan["reruns"]] == [
        (1, "update_branch"), (2, "rerun_failed"), (3, "rerun_failed")]


def test_bounded_recovery_writes_labels_and_updates_through_rest(monkeypatch):
    calls = []
    monkeypatch.setattr(bounded, "_gh_run", lambda args, dry_run: calls.append(args))
    bounded._apply_plan(REPO, {"unhold_conflict": [5], "unhold_ci": [6], "reruns": [
        {"number": 1, "run_id": 10, "short_sha": "1" * 12, "next_count": 1, "action": "update_branch",
         "head_sha": "1" * 40}]}, dry_run=False)
    assert calls[0] == ["api", "-X", "DELETE", f"repos/{REPO}/issues/5/labels/queue%3Aneeds-fix"]
    assert calls[1] == ["api", "-X", "DELETE", f"repos/{REPO}/issues/6/labels/hold%3Aci-failed"]
    assert calls[2] == ["api", "-X", "PUT", f"repos/{REPO}/pulls/1/update-branch", "-f", "expected_head_sha=" + "1" * 40]
    assert calls[3][:2] == ["pr", "comment"] and "Auto-updated the branch" in calls[3][-1]
    assert not any(c[:2] == ["pr", "edit"] for c in calls)


# ── workflow wiring ─────────────────────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def jobs():
    return yaml.safe_load((ROOT / ".github/workflows/unified-pipeline.yml").read_text(encoding="utf-8"))["jobs"]


def test_reuse_gate_runs_only_for_eligible_synchronize_and_skips_only_heavy_and_codeql(jobs):
    resolve = jobs["resolve-execution-tier"]
    step = next(s for s in resolve["steps"] if s.get("id") == "base-refresh")
    assert "steps.pr-ctx.outputs.pr_action == 'synchronize'" in step["if"]
    assert "steps.queue-check.outputs.eligible == 'true'" in step["if"]
    assert "recovery_mode != 'true'" in step["if"]
    assert "base_refresh_reuse.py" in step["run"] and "|| echo 'reuse_mode=false'" in step["run"]
    assert resolve["outputs"]["reuse_mode"] == "${{ steps.base-refresh.outputs.reuse_mode }}"
    skipping = {name for name, j in jobs.items() if "reuse_mode != 'true'" in str(j.get("if", ""))}
    assert skipping == {"render-heavy-gate-fallback", "codeql"}


def test_verify_pr_tolerates_only_the_two_reusable_skips(jobs):
    run = jobs["verify-pr"]["steps"][0]["run"]
    assert 'for name in ("codeql", "render-heavy-gate-fallback"):' in run
    assert jobs["verify-pr"]["steps"][0]["env"]["REUSE_MODE"] == "${{ needs.resolve-execution-tier.outputs.reuse_mode }}"


WAKER_FAKE = """
import json, os, subprocess, sys
a = sys.argv[1:]
log = open(os.environ['CALL_LOG'], 'a')
if a[:2] == ['api', '-X']:
    log.write(' '.join(a[2:4]) + ' ' + ' '.join(a[4:6]) + '\\n'); sys.exit(0)
if a[:1] == ['api']:
    print('1'); sys.exit(0)
if a[:2] == ['run', 'view']:
    out = subprocess.run(['jq', '-r', a[a.index('--jq') + 1]], input=json.dumps({'jobs': json.loads(os.environ['JOBS'])}),
                         capture_output=True, text=True, check=True).stdout
    sys.stdout.write(out); sys.exit(0)
if a[:2] == ['pr', 'list']:
    print(os.environ['R1_STATE'] if 'number,mergeStateStatus' in a else os.environ['HEAD_SHA']); sys.exit(0)
if a[:2] == ['run', 'rerun']:
    log.write('RERUN ' + a[2] + '\\n'); sys.exit(0)
log.write('UNEXPECTED ' + ' '.join(a) + '\\n')
"""


@pytest.mark.parametrize("state,expected", [
    ("12 BEHIND", ["PUT repos/fixture/repo/pulls/12/update-branch -f expected_head_sha=" + HEAD]),
    ("12 CLEAN", ["RERUN 7"]),
])
def test_completion_waker_updates_a_behind_rank1_instead_of_rerunning_a_stale_run(tmp_path, state, expected):
    assert shutil.which("jq"), "jq is required: the workflow's own jq filter is what this test exercises"
    job = yaml.safe_load((ROOT / ".github/workflows/pr-queue-controller.yml").read_text(encoding="utf-8"))
    script = job["jobs"]["wake-rank1-if-skipped"]["steps"][0]["run"]
    fake = tmp_path / "gh"
    fake.write_text("#!" + sys.executable + "\n" + WAKER_FAKE)
    fake.chmod(0o755)
    log = tmp_path / "calls"
    jobs_json = json.dumps([{"name": "PR Verification", "conclusion": "skipped", "databaseId": 1}])
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "CALL_LOG": str(log), "RUN_ATTEMPT": "1",
           "RUN_ID": "7", "HEAD_SHA": HEAD, "REPO": "fixture/repo", "JOBS": jobs_json, "R1_STATE": state,
           "CAN_CONSOLIDATE": "false"}
    subprocess.run(["bash", "-euo", "pipefail", "-c", script], env=env, check=True, capture_output=True, text=True,
                   timeout=10)
    assert log.read_text().split("\n")[:-1] == expected


def _mirror(n: int = 2, **extra) -> list[dict]:
    return [f(f"public-mirror/docs/p{i}.md", **extra) for i in range(n)]


def test_decide_mirror_only_pr_needs_no_previous_run():
    """বাংলা (governance fix C): শুধু `public-mirror/` ছোঁয়া PR — Heavy/CodeQL skip; আগের সবুজ run লাগে না।"""
    api = Api(pr_files=_mirror(reuse.MAX_PR_FILES + 5), main_files=[])
    assert reuse.decide(REPO, 7, HEAD, BASE, api=api) == {
        "reuse": True, "reason": "mirror_only", "files": reuse.MAX_PR_FILES + 5}
    assert not any("/actions/" in call for call in api.calls)


@pytest.mark.parametrize("files,changed", [
    (_mirror() + [f("core/learning/planner.py")], None),                       # একটি বাইরের path
    ([f("public-mirror/a.md", previous="core/a.py")], None),          # বাইরে থেকে rename
    (_mirror(3), 5),                                                           # কাটা তালিকা
    ([], 0),                                                                   # খালি PR
])
def test_decide_mixed_or_unprovable_mirror_pr_is_not_mirror_only(files, changed):
    api = Api(pr_files=files, main_files=[])
    if changed is not None:
        api.pr["changed_files"] = changed
    assert reuse.decide(REPO, 7, HEAD, BASE, api=api)["reason"] != "mirror_only"


def test_reuse_gate_also_tries_mirror_branches_on_their_first_run(jobs):
    step = next(s for s in jobs["resolve-execution-tier"]["steps"] if s.get("id") == "base-refresh")
    assert "startsWith(steps.pr-ctx.outputs.pr_head_ref, 'mirror/')" in step["if"]
    fast = jobs["fast-gate"]["steps"]
    mirror = next(s for s in fast if s.get("name") == "Mirror-content tests (reuse lane)")
    assert mirror["if"] == "needs.resolve-execution-tier.outputs.reuse_mode == 'true'"
    assert "tests/test_guard_mirror.py" in mirror["run"]
