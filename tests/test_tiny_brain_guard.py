"""Offline regressions for run-scoped CI evidence and the landing decision."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from scripts.ci import tiny_brain_pr_guard as guard
sys.path.insert(0, str(Path(__file__).resolve().parent / "ci"))  # nightly_ops_support
from nightly_ops_support import nightly_workflow  # noqa: E402 — split nightly workflow loader

REPO = "Supremeai-bd/supremeai"
HEAD, BASE, MERGE, OTHER = (char * 40 for char in "abcd")
ROOT = Path(__file__).resolve().parents[1]
PROTECTED = "scripts/ci/tiny_brain_pr_guard.py"
OWNER = "SaifulHaqueNiloy"
AGENT = "paykaribazaronline"


def job_results(tier="local-self-hosted"):
    results = {
        job: {"result": "skipped"}
        for job in {"fast-gate", "runtime-readiness", *guard.HEAVY_JOBS.values()}
    }
    results.update({
        "resolve-execution-tier": {"result": "success", "outputs": {"execution_tier": tier}},
        "syntax-and-governance-gate": {"result": "success"},
        "fatal-gate": {"result": "success"},
        "guardian-preflight": {"result": "success"},
        "codeql": {"result": "success"},
        "edge-gateway-gate": {"result": "success"},
    })
    results[guard.HEAVY_JOBS[tier]]["result"] = "success"
    if tier != "local-self-hosted":
        for job in ("fast-gate", "runtime-readiness"):
            results[job]["result"] = "success"
    if tier == "render-ci-runner":
        results[guard.RENDER]["outputs"] = {"verified_sha": MERGE}
    return results


@pytest.fixture
def snapshot():
    return {
        "number": 1,
        "state": "open",
        "draft": False,
        "head": {"sha": HEAD, "ref": "feature/regular-change", "repo": {"full_name": REPO}},
        "base": {"sha": BASE, "ref": "main", "repo": {"full_name": REPO}},
        "mergeable": True,
        "merge_commit_sha": MERGE,
        "changed_files": 1,
        "additions": 5000,
        "user": {"login": AGENT},
    }


def decide(snapshot, files, *, needs=None, base_tip=BASE, merge_parents=(BASE, HEAD), recheck=False,
           reviews=(), contents=None, compare=None, timeline=(), public=None):
    def api(endpoint):
        if endpoint.startswith(f"repos/{REPO}/issues/1/timeline?"):
            return list(timeline)
        if public is not None and endpoint.startswith(f"repos/{guard.PUBLIC_REPO}/"):
            return public(endpoint)
        if endpoint.startswith(f"repos/{REPO}/contents/"):
            import base64
            from urllib.parse import unquote
            path = unquote(endpoint.split("/contents/", 1)[1].split("?", 1)[0])
            return {"encoding": "base64", "content": base64.b64encode((contents or {})[path].encode()).decode()}
        if endpoint.startswith(f"repos/{REPO}/compare/"):
            return (compare or {})[endpoint.rsplit("...", 1)[-1]]
        if endpoint == f"repos/{REPO}/pulls/1":
            return snapshot
        if endpoint == f"repos/{REPO}/git/ref/heads/main":
            return {"object": {"sha": base_tip}}
        if endpoint == f"repos/{REPO}/git/commits/{MERGE}":
            return {"sha": MERGE, "parents": [{"sha": sha} for sha in merge_parents]}
        if endpoint.startswith(f"repos/{REPO}/pulls/1/reviews?"):
            return list(reviews)
        assert endpoint.startswith(f"repos/{REPO}/pulls/1/files?per_page=100&page=")
        start = (int(endpoint.rsplit("=", 1)[-1]) - 1) * 100
        return files[start : start + 100]

    return guard.evaluate(
        1, api=api, repo=REPO, needs=job_results() if needs is None else needs,
        head_sha=HEAD, base_sha=BASE, merge_sha=MERGE, recheck=recheck,
    )


@pytest.mark.parametrize("tier", list(guard.HEAVY_JOBS))
@pytest.mark.parametrize("path", ["docs/INDEX.md", "tests/test_something.py", "gateway/service/custom_helper.py"])
def test_routine_changes_land_with_only_the_selected_lane(snapshot, tier, path):
    result = decide(snapshot, [{"filename": path}], needs=job_results(tier))
    assert result["decision"] == "AUTO_MERGE"


@pytest.mark.parametrize("job", [guard.RESOLVE, "guardian-preflight", "fatal-gate", "codeql", "edge-gateway-gate", "syntax-and-governance-gate", guard.LOCAL])
@pytest.mark.parametrize("status", [None, "pending", "skipped", "neutral", "failure", "cancelled"])
def test_non_successful_required_checks_block_before_any_review(job, status):
    def unexpected_call(_endpoint):
        pytest.fail("Must not ask for review when required CI has not succeeded")

    needs = job_results()
    if status is None:
        del needs[job]
    else:
        needs[job]["result"] = status
    result = guard.evaluate(1, api=unexpected_call, needs=needs, head_sha=HEAD, base_sha=BASE, merge_sha=MERGE)
    assert result == {"decision": "BLOCKED", "reason": f"ci_not_success:{job}"}


@pytest.mark.parametrize(("job", "status"), [
    ("fast-gate", "pending"), ("runtime-readiness", "skipped"), (guard.FALLBACK, "failure"),
])
def test_cloud_gates_are_required_even_if_other_heavy_lanes_pass(snapshot, job, status):
    needs = job_results("github-ubuntu-render-backend")
    needs[guard.LOCAL]["result"] = "success"
    needs[job]["result"] = status
    assert decide(snapshot, [{"filename": PROTECTED}], needs=needs)["decision"] == "BLOCKED"


def test_unknown_tier_does_not_authorize_landing(snapshot):
    needs = job_results()
    needs[guard.RESOLVE]["outputs"]["execution_tier"] = "unexpected"
    assert decide(snapshot, [{"filename": PROTECTED}], needs=needs)["reason"] == "unknown_execution_tier"


@pytest.mark.parametrize(("render_status", "fallback_allowed", "fallback_status", "tested_sha", "decision"), [
    ("success", "", "skipped", MERGE, "AUTO_MERGE"),
    ("success", "", "skipped", HEAD, "BLOCKED"),
    ("success", "", "skipped", "", "BLOCKED"),
    ("failure", "true", "success", "", "AUTO_MERGE"),
    ("failure", "true", "skipped", "", "BLOCKED"),
    ("failure", "false", "success", "", "BLOCKED"),
    ("cancelled", "true", "success", "", "BLOCKED"),
    ("skipped", "true", "success", "", "BLOCKED"),
])
def test_render_requires_exact_sha_or_an_eligible_successful_fallback(
    snapshot, render_status, fallback_allowed, fallback_status, tested_sha, decision,
):
    needs = job_results("render-ci-runner")
    needs[guard.RENDER] = {
        "result": render_status,
        "outputs": {"fallback_allowed": fallback_allowed, "verified_sha": tested_sha},
    }
    needs[guard.FALLBACK]["result"] = fallback_status
    assert decide(snapshot, [{"filename": "README.md"}], needs=needs)["decision"] == decision


@pytest.mark.parametrize(("path", "category"), [
    (PROTECTED, "gate"), ("config/owner_approvers.json", "gate"), ("scripts/ci/merge_gate.py", "gate"),
    ("scripts/ci/gh_transport.py", "gate"), ("scripts/__init__.py", "gate"),
    (".github/actions/sync-pr-queue/action.yml", "gate"),
    ("scripts/ci/_repo_bootstrap.py", "gate"),
    ("core/alembic_migrations/example.py", "data"), ("infrastructure/supabase/migrations/1.sql", "data"),
    ("gateway/service/keygen.py", "secret"), ("scripts/runtime/infisical_bootstrap.py", "secret"),
    ("core/api/dependencies.py", "secret"), ("core/security/policy.py", "secret"), ("deploy/.env.production", "secret"),
    ("render.yaml", "deploy"), ("scripts/ci/render_trigger_deploy.py", "deploy"),
])
def test_admin_critical_changes_need_owner_review(snapshot, path, category):
    result = decide(snapshot, [{"filename": path}])
    assert result == {"decision": "OWNER_REVIEW", "reason": "owner_approval_required",
                      "admin_reasons": [f"{path}: {category}"]}


# বাংলা (#1420): আগে এগুলো red/review ছিল — ৯৬% PR owner-এ যেত। এখন CI সবুজ হলেই land।
@pytest.mark.parametrize("path", [
    "config/ci/unknown.json", "docs/example.sh", "scripts/ci/new_security_gate.py", "new-area/implementation.py",
    "gateway/provider_chain.py", "gateway/main.py", "gateway/service/app.py",
    # বাংলা: core/agent_tool_policy.py আর রুটিন নয় — agent tool access = admin (মালিকের নিয়ম, ২০২৬-১২-০৩)
    # বাংলা: .github/scripts/constitution/ আর রুটিন নয় — agent-নিয়ম প্রয়োগের engine (মালিকের নিয়ম, ২০২৬-১২-০৩)
    "infrastructure/mcp-control-plane/src/server.ts",
    "tests/test_tiny_brain_guard.py", ".env.example",
])
def test_routine_paths_land_after_ci_without_owner(snapshot, path):
    assert decide(snapshot, [{"filename": path}]) == {
        "decision": "AUTO_MERGE", "reason": "required_ci_passed_routine_scope"}


WORKFLOW = ".github/workflows/unified-pipeline.yml"
WORKFLOW_HEAD = """name: x
on:
  pull_request:
jobs:
  lint:
    runs-on: ubuntu-24.04
    steps:
      - run: echo lint
      - run: echo ${{ secrets.SYNC_PAT }}
  merge-verified-pr:
    runs-on: ubuntu-24.04
    steps:
      - run: gh pr merge
  deploy-core:
    environment: production
    steps:
      - run: echo deploy
"""


def _wf(patch, head=WORKFLOW_HEAD):
    return guard.workflow_signals(patch, head)


def test_routine_workflow_edit_needs_no_owner():
    assert _wf("@@ -8,1 +8,1 @@\n-      - run: echo old\n+      - run: echo lint") == []


def test_reusing_a_secret_already_in_the_file_is_routine():
    assert _wf("@@ -9,0 +9,1 @@\n+      - run: echo ${{ secrets.SYNC_PAT }}",
               WORKFLOW_HEAD.replace("      - run: echo lint\n", "      - run: echo ${{ secrets.SYNC_PAT }}\n")) == []


@pytest.mark.parametrize(("line", "signal"), [
    ("      - run: echo ${{ secrets.BRAND_NEW }}", "new_secret:BRAND_NEW"),
    ("    permissions:\n+      contents: write", "new_write_permission:contents"),
    ("      - uses: evil/action@v1", "new_third_party_action:evil/action"),
    ("  pull_request_target:", "new_privileged_trigger:pull_request_target"),
])
def test_capability_increases_need_owner(line, signal):
    assert signal in _wf(f"@@ -8,0 +8,2 @@\n+{line}")


def test_version_bump_of_existing_action_is_routine():
    assert _wf("@@ -8,1 +8,1 @@\n-      - uses: some/action@v1\n+      - uses: some/action@v2") == []


@pytest.mark.parametrize(("line_no", "job"), [(13, "merge-verified-pr"), (17, "deploy-core")])
def test_edits_inside_landing_or_deploy_jobs_need_owner(line_no, job):
    patch = f"@@ -{line_no},1 +{line_no},1 @@\n-      - run: old\n+      - run: new"
    assert _wf(patch) == [f"sensitive_job_changed:{job}"]


def test_missing_workflow_diff_fails_closed_to_owner():
    assert _wf(None) == ["workflow_diff_unavailable"]


def test_workflow_signal_reaches_the_landing_decision(snapshot):
    files = [{"filename": WORKFLOW, "status": "modified",
              "patch": "@@ -8,0 +8,1 @@\n+      - run: echo ${{ secrets.BRAND_NEW }}"}]
    result = decide(snapshot, files, contents={WORKFLOW: WORKFLOW_HEAD})
    assert result["decision"] == "OWNER_REVIEW"
    assert result["admin_reasons"] == [f"{WORKFLOW}: new_secret:BRAND_NEW"]
    files[0]["patch"] = "@@ -8,1 +8,1 @@\n-      - run: echo old\n+      - run: echo lint"
    assert decide(snapshot, files, contents={WORKFLOW: WORKFLOW_HEAD})["decision"] == "AUTO_MERGE"


@pytest.mark.parametrize(("patch", "admin"), [("@@ -1,0 +1,1 @@\n+tests/test_new.py", False),
                                              ("@@ -1,1 +0,0 @@\n-tests/test_old.py", True)])
def test_rule_lists_need_owner_only_when_rules_are_removed(snapshot, patch, admin):
    result = decide(snapshot, [{"filename": "config/ci/pr-battery.args", "patch": patch}])
    assert (result["decision"] == "OWNER_REVIEW") is admin


def _review(login, commit=HEAD, state="APPROVED"):
    return {"user": {"login": login}, "state": state, "commit_id": commit}


def test_org_owner_approval_on_current_head_lands(snapshot):
    result = decide(snapshot, [{"filename": PROTECTED}], reviews=[_review(OWNER)])
    assert result == {"decision": "AUTO_MERGE", "reason": "owner_approved", "approved_by": OWNER.lower(),
                      "admin_reasons": [f"{PROTECTED}: gate"]}


@pytest.mark.parametrize("login", [AGENT, "itnjel-impostor", "github-actions[bot]"])
def test_agent_or_unknown_accounts_never_count_as_owner(snapshot, login):
    assert decide(snapshot, [{"filename": PROTECTED}], reviews=[_review(login)])["decision"] == "OWNER_REVIEW"


def test_pr_author_cannot_self_approve(snapshot):
    snapshot["user"] = {"login": OWNER}
    assert decide(snapshot, [{"filename": PROTECTED}], reviews=[_review(OWNER)])["decision"] == "OWNER_REVIEW"


def test_dismissed_owner_approval_no_longer_counts(snapshot):
    reviews = [_review(OWNER), _review(OWNER, state="DISMISSED")]
    assert decide(snapshot, [{"filename": PROTECTED}], reviews=reviews)["decision"] == "OWNER_REVIEW"


def test_approval_survives_update_branch_but_not_new_code(snapshot):
    patch = "@@ -1,1 +1,1 @@\n-old\n+new"
    files = [{"filename": PROTECTED, "status": "modified", "patch": patch}]
    same = {OTHER: {"files": [{"filename": PROTECTED, "status": "modified", "patch": "@@ -9,1 +9,1 @@\n-old\n+new"}]}}
    changed = {OTHER: {"files": [{"filename": PROTECTED, "status": "modified", "patch": "@@ -1,1 +1,1 @@\n-old\n+evil"}]}}
    assert decide(snapshot, files, reviews=[_review(OWNER, OTHER)], compare=same)["reason"] == "owner_approved"
    assert decide(snapshot, files, reviews=[_review(OWNER, OTHER)], compare=changed)["decision"] == "OWNER_REVIEW"


def test_owner_approval_also_releases_an_advisor_hold_on_routine_scope(snapshot):
    result = decide(snapshot, [{"filename": "docs/INDEX.md"}], reviews=[_review(OWNER)])
    assert result["reason"] == "owner_approved" and result["admin_reasons"] == []


def test_approver_allowlist_has_only_the_pr_author_exception():
    # Owner decision 2026-12-09: the only exclusion is the PR author (enforced in code);
    # there is no separate never-approver list any more.
    allowed, never = guard.load_owner_approvers()
    assert never == set()
    assert {"saifulhaqueniloy", "itnjel", "njelmedia", "paykaribazaronline", "supremeaibd", "ziaulhaquezia01"} == allowed


def test_allowlisted_reviewer_counts_on_someone_elses_pr_but_never_on_their_own(snapshot):
    snapshot["user"] = {"login": "SaifulHaqueNiloy"}
    assert decide(snapshot, [{"filename": PROTECTED}], reviews=[_review(AGENT)])["reason"] == "owner_approved"
    assert decide(snapshot, [{"filename": PROTECTED}], reviews=[_review("SaifulHaqueNiloy")])["decision"] == "OWNER_REVIEW"


@pytest.mark.parametrize("path", ["", "../docs/a.md", "/docs/a.md", "docs//a.md", "docs/./a.md", "docs\\a.md", "docs/a\nmalicious.md"])
def test_invalid_paths_fail_closed_not_owner_or_automatic(snapshot, path):
    assert decide(snapshot, [{"filename": path}]) == {"decision": "BLOCKED", "reason": "changed_paths_incomplete"}


@pytest.mark.parametrize("ref", [None, "", "  ", "branch\nother"])
def test_unknown_or_invalid_branch_identity_blocks(snapshot, ref):
    snapshot["head"]["ref"] = ref
    assert decide(snapshot, [{"filename": "docs/INDEX.md"}]) == {"decision": "BLOCKED", "reason": "pr_head_ref_missing_or_invalid"}


def test_final_branch_metadata_is_used_after_path_pagination(snapshot):
    snapshot["head"]["ref"] = "bridge/bridge-20261126-example"
    snapshot["labels"] = [{"name": "bridge:verified-submitter"}]
    class MovingLabels(list):
        def __getitem__(self, position):
            snapshot["labels"] = []
            return super().__getitem__(position)
    assert decide(snapshot, MovingLabels([{"filename": "core/services/example.py"}])) == {
        "decision": "OWNER_REVIEW", "reason": "owner_approval_required", "admin_reasons": ["bridge_submitter_unverified"]}


@pytest.mark.parametrize("labels", [None, [], [{"name": "bridge:queued"}], "bridge:verified-submitter"])
def test_unverified_bridge_pr_needs_owner_review(snapshot, labels):
    snapshot["head"]["ref"] = "bridge/bridge-20261126-example"
    if labels is not None:
        snapshot["labels"] = labels
    result = decide(snapshot, [{"filename": "core/services/example.py"}])
    assert result == {"decision": "OWNER_REVIEW", "reason": "owner_approval_required",
                      "admin_reasons": ["bridge_submitter_unverified"]}


def test_verified_bridge_pr_keeps_routine_auto_merge(snapshot):
    snapshot["head"]["ref"] = "bridge/bridge-20261126-example"
    snapshot["labels"] = [{"name": "bridge:queued"}, {"name": "Bridge:Verified-Submitter"}]
    result = decide(snapshot, [{"filename": "core/services/example.py"}])
    assert result["decision"] == "AUTO_MERGE"


def test_verified_bridge_pr_still_needs_owner_for_protected_paths(snapshot):
    snapshot["head"]["ref"] = "bridge/bridge-20261126-example"
    snapshot["labels"] = [{"name": "bridge:verified-submitter"}]
    result = decide(snapshot, [{"filename": PROTECTED}])
    assert result["admin_reasons"] == [f"{PROTECTED}: gate"]


def test_non_bridge_branch_ignores_bridge_label_rule(snapshot):
    snapshot["head"]["ref"] = "feature/regular-change"
    result = decide(snapshot, [{"filename": "core/services/example.py"}])
    assert result["decision"] == "AUTO_MERGE"


def test_protected_rename_on_second_page_is_not_missed(snapshot):
    files = [{"filename": f"docs/example_{i}.md"} for i in range(100)]
    files.append({"filename": "docs/old-policy.yml", "status": "renamed", "previous_filename": PROTECTED})
    snapshot["changed_files"] = len(files)
    assert decide(snapshot, files)["decision"] == "OWNER_REVIEW"
    assert decide(snapshot, files[:-1])["decision"] == "BLOCKED"


@pytest.mark.parametrize("change", ["head", "base", "merge", "mergeable", "draft", "fork", "closed", "retargeted"])
def test_candidate_changes_block_both_decision_and_post_approval_merge(snapshot, change):
    if change in {"head", "base"}:
        snapshot[change]["sha"] = OTHER
    elif change == "merge":
        snapshot["merge_commit_sha"] = OTHER
    elif change == "mergeable":
        snapshot["mergeable"] = None
    elif change == "draft":
        snapshot["draft"] = True
    elif change == "fork":
        snapshot["head"]["repo"]["full_name"] = "other/fork"
    elif change == "retargeted":
        snapshot["base"]["ref"] = "different"
    else:
        snapshot["state"] = "closed"
    for recheck in (False, True):
        assert decide(snapshot, [{"filename": PROTECTED}], recheck=recheck)["decision"] == "BLOCKED"


def test_already_merged_pr_returns_already_merged(snapshot):
    snapshot["merged"] = True
    snapshot["state"] = "closed"
    result = decide(snapshot, [{"filename": PROTECTED}])
    assert result == {"decision": "ALREADY_MERGED", "reason": "pr_already_merged"}


def test_checks_on_stale_base_or_wrong_merge_parents_do_not_count(snapshot):
    files = [{"filename": PROTECTED}]
    assert decide(snapshot, files, merge_parents=(OTHER, HEAD))["reason"] == "tested_merge_parents_mismatch"
    assert decide(snapshot, files, base_tip=OTHER)["reason"] == "pr_base_changed"
    assert decide(snapshot, files, base_tip=OTHER, recheck=True)["decision"] == "BLOCKED"
    assert decide(snapshot, files, recheck=True) == {"reason": "tested_candidate_current"}


def test_head_changes_while_reading_paths(snapshot):
    class MovingFiles(list):
        def __getitem__(self, position):
            snapshot["head"]["sha"] = OTHER
            return super().__getitem__(position)

    result = decide(snapshot, MovingFiles([{"filename": PROTECTED}]))
    assert result == {"decision": "BLOCKED", "reason": "pr_head_changed"}


def test_fetch_failure_blocks():
    def failed_get(_endpoint):
        raise OSError("fixture unavailable")

    result = guard.evaluate(1, api=failed_get, needs=job_results(), head_sha=HEAD, base_sha=BASE, merge_sha=MERGE)
    assert result["decision"] == "BLOCKED"


@pytest.fixture
def jobs():
    path = ROOT / ".github/workflows/unified-pipeline.yml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]


@pytest.mark.parametrize(("contract", "guard_exit", "exit_code"), [
    ("legacy", 0, 0), ("current", 0, 0), ("current", 1, 1), ("partial", 0, 1),
])
def test_trusted_guard_cli_rollout(jobs, tmp_path, contract, guard_exit, exit_code):
    script = tmp_path / "scripts/ci/tiny_brain_pr_guard.py"
    script.parent.mkdir(parents=True)
    output = tmp_path / "output"
    calls = tmp_path / "calls"
    current = ["--head-sha", "--base-sha", "--merge-sha", "--recheck-candidate"]
    legacy = ["--run-id", "--brain-url", "--dry-run", "--json"]
    flags = {"legacy": legacy, "current": current, "partial": legacy + current[:1]}[contract]
    script.write_text(
        "import json, sys\nfrom pathlib import Path\n"
        f"if sys.argv[1:] == ['--help']:\n    print({' '.join(flags)!r})\n"
        f"else:\n    Path({str(calls)!r}).write_text(json.dumps(sys.argv[1:]))\n    sys.exit({guard_exit})\n",
        encoding="utf-8",
    )
    step = jobs["ai-evaluate-and-approve"]["steps"][-1]
    start, *python, end = step["run"].splitlines()
    assert (start, end) == ("python3 - <<'PY'", "PY")
    result = subprocess.run(
        [sys.executable, "-c", "\n".join(python)],
        cwd=tmp_path,
        env={
            **os.environ, "GITHUB_OUTPUT": str(output), "PR_NUMBER": "1",
            "EXPECTED_HEAD_SHA": HEAD, "EXPECTED_BASE_SHA": BASE, "TESTED_MERGE_SHA": MERGE,
        },
        capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == exit_code, result.stderr
    if contract == "current":
        assert json.loads(calls.read_text(encoding="utf-8")) == [
            "--pr", "1", "--head-sha", HEAD, "--base-sha", BASE, "--merge-sha", MERGE,
        ]
    else:
        assert not calls.exists()  # Never evaluate a legacy or partially upgraded guard.
    if contract == "legacy":
        assert output.read_text(encoding="utf-8") == "decision=BLOCKED\nreason=legacy_trusted_base_guard\n"
        assert "normal owner review" in result.stdout
    else:
        assert not output.exists()


def test_required_ci_and_candidate_bindings_are_from_this_run(jobs):
    decision = jobs["ai-evaluate-and-approve"]
    assert set(decision["needs"]) == set(job_results()) | {"verify-pr"}
    assert "needs.verify-pr.result == 'success'" in decision["if"]
    for job in (decision, jobs["merge-verified-pr"]):
        # বাংলা মন্তব্য: merge-verified-pr job-এর প্রথম দুটো step checkout+run —
        # auto-doctor (audit A3) step অন্য জায়গায়, তাই checkout/run কে নামে খুঁজি (পজিশন-ভঙ্গুরতা এড়াতে)।
        steps = job["steps"]
        checkout = next(s for s in steps if "uses" in s and "checkout" in s["uses"])
        run = next(s for s in steps if "run" in s and "EXPECTED_HEAD_SHA" in s.get("env", {}))
        assert checkout["with"]["ref"] == "${{ needs.resolve-execution-tier.outputs.pr_base_sha }}"
        assert checkout["with"]["persist-credentials"] is False
        assert run["env"]["EXPECTED_HEAD_SHA"] == "${{ needs.resolve-execution-tier.outputs.pr_head_sha }}"
        assert run["env"]["EXPECTED_BASE_SHA"] == "${{ needs.resolve-execution-tier.outputs.pr_base_sha }}"
        assert run["env"]["TESTED_MERGE_SHA"] == "${{ needs.resolve-execution-tier.outputs.tested_sha }}"
    assert decision["permissions"] == {"contents": "read", "pull-requests": "read"}
    assert decision["steps"][-1]["env"]["PR_GATE_RESULTS"] == "${{ toJSON(needs) }}"
    render = next(step for step in jobs[guard.RENDER]["steps"] if step.get("id") == "render-ci")
    assert render["env"]["EXPECTED_SHA"] == "${{ needs.resolve-execution-tier.outputs.tested_sha }}"
    assert "PR_HEAD_SHA" not in render["env"]
    assert jobs[guard.RENDER]["outputs"]["verified_sha"] == "${{ steps.render-ci.outputs.verified_sha }}"


def test_drafts_skip_landing_but_ready_for_review_runs_it(jobs):
    assert "needs.resolve-execution-tier.outputs.pr_draft == 'false'" in jobs["ai-evaluate-and-approve"]["if"]
    # বাংলা (#2220 ধাপ ৪খ): PR CI এখন PR-mode dispatch — `ready_for_review` dispatcher-এর trigger (draft = dispatch নয়)
    path = ROOT / ".github/workflows/pr-queue-events.yml"
    # PyYAML SafeLoader treats the workflow key `on` as the boolean True.
    workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert "ready_for_review" in workflow[True]["pull_request"]["types"]
    assert "!github.event.pull_request.draft" in workflow["jobs"]["pr-ci-dispatch"]["if"]


def test_workflow_has_one_merge_path_and_out_of_queue_owner_hold(jobs):
    # বাংলা (#1420): owner gate আর environment নয় — OWNER_REVIEW = লেবেল + queue-এর বাইরে।
    assert "auto-merge-high-risk" not in jobs
    hold = jobs["owner-review-hold"]
    assert "environment" not in hold
    assert "contents" in hold["permissions"] and hold["permissions"]["contents"] == "read"
    assert "needs.ai-evaluate-and-approve.result == 'success'" in hold["if"]
    assert "decision == 'OWNER_REVIEW'" in hold["if"] and "!=" not in hold["if"]
    assert "owner_approval.py hold" in hold["steps"][-1]["run"]
    merge = jobs["merge-verified-pr"]
    # বাংলা (#2046): parallel CI-তে non-Rank-1 PR-ও landing পর্যন্ত যায় — merge শুধু live Rank-1 gate সবুজ হলে।
    assert merge["needs"] == ["resolve-execution-tier", "ai-evaluate-and-approve", "rank-landing-gate"]
    assert "needs.rank-landing-gate.outputs.rank1 == 'true'" in merge["if"]
    assert jobs["rank-landing-gate"]["outputs"]["rank1"] == "${{ steps.rank.outputs.rank1 }}"
    assert "needs.ai-evaluate-and-approve.result == 'success'" in merge["if"]
    assert "decision == 'AUTO_MERGE'" in merge["if"] and "OWNER_REVIEW" not in merge["if"]
    assert "admin_reasons" in jobs["ai-evaluate-and-approve"]["outputs"]
    commands = [step.get("run", "") for job in jobs.values() for step in job.get("steps", [])]
    assert not any("--auto-rebase" in command for command in commands)
    merges = [command for command in commands if "gh pr merge" in command]
    assert len(merges) == 1
    assert merges[0].index("--recheck-candidate") < merges[0].index("gh pr merge")
    assert '--match-head-commit "$EXPECTED_HEAD_SHA"' in merges[0]
    assert "--admin" not in merges[0]


@pytest.mark.parametrize(("failed_result", "tier", "expected"), [
    ("success", "github-ubuntu-render-backend", 0),
    ("skipped", "github-ubuntu-render-backend", 1),
    ("failure", "github-ubuntu-render-backend", 1),
    ("success", "local-self-hosted", 1),
])
def test_hosted_pr_verdict_requires_success_on_the_tested_lane(jobs, failed_result, tier, expected):
    job = jobs["verify-pr"]
    # বাংলা (#recovery-liveness): recovery-mode-এ verify-pr স্কিপ হয় —
    # ইচ্ছাকৃতভাবে skip হওয়া গেটের success দাবি করে রান লাল হওয়া বন্ধ
    # (সেই ক্ষেত্রে recovery-restore-rank-ই একমাত্র বিচারক)।
    assert job["if"] == "${{ always() && !cancelled() && needs.resolve-execution-tier.outputs.is_pr == 'true' && needs.resolve-execution-tier.outputs.recovery_mode != 'true' && needs.resolve-execution-tier.outputs.queue_eligible != 'false' }}"
    assert job["permissions"] == {}
    outcomes = {name: {"result": "success"} for name in job["needs"]}
    outcomes["render-heavy-gate-fallback"]["result"] = failed_result
    start, *python, end = job["steps"][0]["run"].splitlines()
    assert (start, end) == ("python3 - <<'PY'", "PY")
    result = subprocess.run(
        [sys.executable, "-c", "\n".join(python)],
        env={**os.environ, "RESULTS": json.dumps(outcomes), "TIER": tier, "GITHUB_SHA": MERGE},
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == expected, result.stderr
    if expected == 0:
        assert MERGE in result.stdout


# ── ক: generated ফাইল ও push-এ GitHub-এর স্বয়ংক্রিয় dismissal ────────────────────────────────
def _auto_dismissal(review_id, *, message=None):
    return {"event": "review_dismissed", "dismissed_review": {
        "state": "approved", "review_id": review_id, "dismissal_message": message, "dismissal_commit_id": "e" * 40}}


def _same_change_files():
    files = [{"filename": PROTECTED, "status": "modified", "patch": "@@ -1,1 +1,1 @@\n-old\n+new"}]
    same = {OTHER: {"files": [{"filename": PROTECTED, "status": "modified", "patch": "@@ -9,1 +9,1 @@\n-old\n+new"}]}}
    return files, same


def test_push_dismissed_approval_survives_when_the_change_is_identical(snapshot):
    files, same = _same_change_files()
    reviews = [{**_review(OWNER, OTHER, state="DISMISSED"), "id": 11}]
    result = decide(snapshot, files, reviews=reviews, compare=same, timeline=[_auto_dismissal(11)])
    assert result["reason"] == "owner_approved" and result["approved_by"] == OWNER.lower()


def test_human_dismissal_or_unknown_timeline_never_counts(snapshot):
    files, same = _same_change_files()
    reviews = [{**_review(OWNER, OTHER, state="DISMISSED"), "id": 11}]
    human = [_auto_dismissal(11, message="not ok")]
    assert decide(snapshot, files, reviews=reviews, compare=same, timeline=human)["decision"] == "OWNER_REVIEW"
    assert decide(snapshot, files, reviews=reviews, compare=same, timeline=[])["decision"] == "OWNER_REVIEW"


def test_push_dismissed_approval_does_not_cover_new_code(snapshot):
    files, _ = _same_change_files()
    changed = {OTHER: {"files": [{"filename": PROTECTED, "status": "modified", "patch": "@@ -1,1 +1,1 @@\n-old\n+evil"}]}}
    reviews = [{**_review(OWNER, OTHER, state="DISMISSED"), "id": 11}]
    assert decide(snapshot, files, reviews=reviews, compare=changed,
                  timeline=[_auto_dismissal(11)])["decision"] == "OWNER_REVIEW"


def test_push_dismissed_review_on_head_still_needs_the_fingerprint(snapshot):
    files, _ = _same_change_files()
    reviews = [{**_review(OWNER, HEAD, state="DISMISSED"), "id": 11}]
    assert decide(snapshot, files, reviews=reviews, compare={HEAD: {"files": []}},
                  timeline=[_auto_dismissal(11)])["decision"] == "OWNER_REVIEW"


def test_generated_index_changes_do_not_require_reapproval(snapshot):
    files, same = _same_change_files()
    files = [*files, {"filename": "scripts/ops/_INDEX.md", "status": "modified", "patch": "@@ -1 +1 @@\n-a\n+b"},
             {"filename": "docs/generated/architecture_gap_map.json", "status": "modified", "patch": "@@ -1 +1 @@\n-1\n+2"}]
    snapshot["changed_files"] = len(files)
    assert decide(snapshot, files, reviews=[_review(OWNER, OTHER)], compare=same)["reason"] == "owner_approved"
    assert guard.is_generated_path("docs/generated/x.mmd") and not guard.is_generated_path("docs/INDEX.md")


# ── খ: auto-sync PR — public owner-এর Approve-এর provenance ─────────────────────────────────
PATCH_NAME = "deploy-job-budget.patch"
PATCH_TEXT = (f"diff --git a/{PROTECTED} b/{PROTECTED}\nindex 1..2 100644\n--- a/{PROTECTED}\n+++ b/{PROTECTED}\n"
              "@@ -1,2 +1,2 @@\n ctx\n-old\n+new\n")
PUB_REVIEWED = "f" * 40


def _sync_snapshot(snapshot):
    snapshot["head"]["ref"] = "sync/patch-bb5013990f460762411d5571"
    snapshot["labels"] = [{"name": "auto-sync"}]
    snapshot["body"] = (f"- **Source Repo:** `{guard.PUBLIC_REPO}` (`main`)\n- **Applied Patches:**\n  - `{PATCH_NAME}`\n")
    return snapshot


def _public(*, reviewed_text=PATCH_TEXT, reviewer=OWNER, pub_author=AGENT, merged=True):
    import base64

    def api(endpoint):
        path = f".patches/private/{PATCH_NAME}"
        if endpoint == f"repos/{guard.PUBLIC_REPO}/contents/{path}?ref=main":
            return {"encoding": "base64", "content": base64.b64encode(PATCH_TEXT.encode()).decode()}
        if endpoint == f"repos/{guard.PUBLIC_REPO}/contents/{path}?ref={PUB_REVIEWED}":
            return {"encoding": "base64", "content": base64.b64encode(reviewed_text.encode()).decode()}
        if endpoint.startswith(f"repos/{guard.PUBLIC_REPO}/commits?path="):
            return [{"sha": "9" * 40}]
        if endpoint == f"repos/{guard.PUBLIC_REPO}/commits/{'9' * 40}/pulls":
            return [{"number": 570, "merged_at": "x" if merged else None, "base": {"ref": "main"},
                     "user": {"login": pub_author}}]
        if endpoint.startswith(f"repos/{guard.PUBLIC_REPO}/pulls/570/reviews?"):
            return [{"id": 5, "user": {"login": reviewer}, "state": "APPROVED", "commit_id": PUB_REVIEWED}]
        raise AssertionError(endpoint)
    return api


SYNC_FILES = [{"filename": PROTECTED, "status": "modified", "patch": "@@ -3,2 +3,2 @@\n ctx\n-old\n+new"}]


def test_sync_pr_matching_an_owner_approved_public_patch_lands(snapshot):
    result = decide(_sync_snapshot(snapshot), SYNC_FILES, public=_public())
    assert result["decision"] == "AUTO_MERGE"
    assert result["approved_by"] == f"{OWNER.lower()} via supremeai-public#570"


@pytest.mark.parametrize("variant", ["extra_commit", "patch_changed_after_review", "self_approved",
                                     "agent_reviewer", "unmerged", "no_label", "foreign_author", "wrong_branch"])
def test_sync_provenance_falls_back_to_normal_hold_on_any_mismatch(snapshot, variant):
    snap = _sync_snapshot(snapshot)
    files = SYNC_FILES
    public = _public()
    if variant == "extra_commit":
        files = [{**SYNC_FILES[0], "patch": SYNC_FILES[0]["patch"] + "\n+sneaky"}]
    elif variant == "patch_changed_after_review":
        public = _public(reviewed_text=PATCH_TEXT.replace("+new", "+other"))
    elif variant == "self_approved":
        public = _public(reviewer=OWNER, pub_author=OWNER)
    elif variant == "agent_reviewer":
        public = _public(reviewer=AGENT)
    elif variant == "unmerged":
        public = _public(merged=False)
    elif variant == "no_label":
        snap["labels"] = []
    elif variant == "foreign_author":
        snap["user"] = {"login": "random-contributor"}
    elif variant == "wrong_branch":
        snap["head"]["ref"] = "feature/sync-patch"
    assert decide(snap, files, public=public)["decision"] == "OWNER_REVIEW"


def test_patch_to_files_shapes_like_github_and_rejects_binary():
    files = guard.patch_to_files(PATCH_TEXT + "diff --git a/n.py b/n.py\nnew file mode 100644\n--- /dev/null\n+++ b/n.py\n@@ -0,0 +1 @@\n+x\n")
    assert [(f["filename"], f["status"]) for f in files] == [(PROTECTED, "modified"), ("n.py", "added")]
    assert guard.patch_to_files("diff --git a/i.png b/i.png\nBinary files a/i.png and b/i.png differ\n") is None


# ── agent: hack-এর কাজে লাগতে পারে এমন পরিবর্তনে সবসময় admin (মালিকের নিয়ম, ২০২৬-১২-০৩) ──────────
@pytest.mark.parametrize("path", [
    "AGENTS.md", "core/AGENTS.md", "vscode/AGENTS.md", "CLAUDE.md", ".agents/rules/minimal-elegance.md",
    ".agents/skills/debugger/SKILL.md", ".kilo/kilo.jsonc", "mcp.json", ".github/copilot-instructions.md",
    ".githooks/pre-push", "scripts/git/pre-push", ".pre-commit-config.yaml",
    ".gitleaks.toml", "scripts/ci/run_all_guards.py", "scripts/ops/activate_githooks.py",
    "infrastructure/mcp-control-plane/src/tools/github.tools.ts",
    "infrastructure/mcp-control-plane/src/registry/capability.registry.ts",
    "infrastructure/mcp-control-plane/src/dynamic/tool.registry.ts",
    "infrastructure/mcp-control-plane/src/actions/executor.ts",
    "core/agent_tool_policy.py", "core/mcp_allowlist.py", "core/tools/headless_agent_registry.py",
    ".github/constitution/rules.yml", ".github/constitution/exceptions.yml", "scripts/ci/generate_agents_md.py",
    ".github/scripts/constitution/gates.py",
])
def test_agent_rules_hooks_tower_tools_and_permissions_always_need_owner(snapshot, path):
    assert guard.admin_path_reason(path) == "agent"
    assert decide(snapshot, [{"filename": path}])["decision"] == "OWNER_REVIEW"


def test_every_script_a_hook_runs_needs_owner_and_the_list_comes_from_trusted_files(tmp_path):
    """বাংলা: pre-push/pre-commit যা চালায় — guard roster-এর প্রতিটি guard সহ — admin; মন্তব্যে নাম থাকলে নয়।"""
    (tmp_path / ".githooks").mkdir()
    (tmp_path / ".githooks/pre-push").write_text(
        "python3 scripts/ci/new_guard.py\n# scripts/ci/only_mentioned.py\npython3 .github/scripts/x/y.py\n")
    surface = guard.hook_surface(tmp_path)
    assert "scripts/ci/new_guard.py" in surface and "scripts/ci/only_mentioned.py" not in surface
    assert ".github/scripts/x/y.py" in surface and "scripts/x/y.py" not in surface
    real = guard.hook_surface()
    assert {"scripts/ci/bandit_sast_guard.py", "scripts/ci/scan_secret_logs.py"} <= real
    assert guard.admin_path_reason("scripts/ci/bandit_sast_guard.py") == "agent"


@pytest.mark.parametrize("path", ["docs/INDEX.md", "core/services/foo.py", "scripts/ci/sync_pr_queue_labels.py",
                                  "infrastructure/mcp-control-plane/src/health/probe.ts", "tests/test_x.py"])
def test_ordinary_code_stays_routine(snapshot, path):
    assert guard.admin_path_reason(path) is None
    assert decide(snapshot, [{"filename": path}])["decision"] == "AUTO_MERGE"


@pytest.mark.parametrize("tier", ["local-self-hosted", "render-ci-runner", "github-ubuntu-render-backend"])
def test_null_outputs_from_tojson_needs_never_crash_the_guard(tier):
    """বাংলা (২০২৬-১২-১০, হোস্টেড প্রমাণ): `toJSON(needs)`-এ যে job-গুলো `outputs:` ঘোষণা করে না,
    তাদের `outputs` আসে **null** — `{}` নয়। গার্ড `.get("outputs", {})` করত, তাই `None` ফিরে
    `None.get(...)` → AttributeError → broad except → `candidate_or_ci_evidence_unavailable`।
    ফলে নিরপরাধ PR-ও ল্যান্ড হতে পারত না, আর আসল কারণটাও লুকিয়ে যেত।

    এখানে ঠিক সেই আকৃতিটাই দেওয়া হয়: সব job success, শুধু output-শূন্য job-গুলো null।
    """
    evidence = job_results(tier)
    for job, entry in evidence.items():
        if "outputs" not in entry:
            entry["outputs"] = None
    assert guard.ci_block_reason(evidence, MERGE) is None


def test_missing_resolve_job_is_named_not_swallowed():
    """বাংলা: job অনুপস্থিত থাকলে কারণটা নাম নিয়ে আসবে — generic "evidence unavailable" নয়।"""
    evidence = job_results()
    evidence[guard.RESOLVE]["outputs"] = {}
    assert guard.ci_block_reason(evidence, MERGE) == "unknown_execution_tier"
    evidence[guard.RESOLVE] = None
    assert guard.ci_block_reason(evidence, MERGE) == "ci_not_success:resolve-execution-tier"


@pytest.mark.parametrize("eval_result", ["skipped", "failure", "cancelled", None])
def test_pr_landing_does_not_require_nightly_golden_eval(eval_result):
    """বাংলা (#1889): G-GoldenEval এখন nightly ops-maintenance-এ; PR landing-এ বাধ্যতামূলক নয়।"""
    evidence = job_results()
    evidence["golden-eval-gate"] = {"result": eval_result}
    evidence["golden-eval-harness"] = {"result": eval_result}
    assert guard.ci_block_reason(evidence, MERGE) is None


def test_pr_eval_policy_is_atomic_across_verification_landing_and_live_gate(jobs):
    """বাংলা: workflow policy/needs/authoritative guard একসাথে না বদলালে regression।"""
    assert "golden-eval-harness" not in jobs
    assert "golden-eval-gate" not in jobs
    for job in ("verify-pr", "ai-evaluate-and-approve"):
        assert "golden-eval-harness" not in jobs[job]["needs"]
        assert "golden-eval-gate" not in jobs[job]["needs"]
    ops_jobs = nightly_workflow()["jobs"]
    assert "golden-eval-harness" in ops_jobs
    assert "golden-eval-gate" in ops_jobs


# বাংলা: `hold:ci-failed` পুরোনো head-এর লেবেল — নতুন head-এর সবুজ প্রমাণ থাকলে আর আটকায় না
# (আগে Guardian এতে আটকে রানটাই বাতিল করত, ফলে recovery কখনো লেবেল সরাতে পারত না — deadlock)।
def test_stale_ci_failed_label_does_not_block_a_green_run(snapshot):
    snapshot["labels"] = [{"name": "hold:ci-failed"}]
    assert decide(snapshot, [{"filename": "docs/INDEX.md"}])["decision"] == "AUTO_MERGE"


def test_ci_failed_label_never_lands_a_red_run(snapshot):
    snapshot["labels"] = [{"name": "hold:ci-failed"}]
    needs = job_results()
    needs["fatal-gate"]["result"] = "failure"
    assert decide(snapshot, [{"filename": "docs/INDEX.md"}], needs=needs)["decision"] == "BLOCKED"


@pytest.mark.parametrize("hold", ["hold:needs-fix", "queue:needs-fix", "queue:blocked"])
def test_review_holds_still_block_landing(snapshot, hold):
    snapshot["labels"] = [{"name": "hold:ci-failed"}, {"name": hold}]
    assert decide(snapshot, [{"filename": "docs/INDEX.md"}]) == {"decision": "BLOCKED", "reason": "active_review_hold"}
