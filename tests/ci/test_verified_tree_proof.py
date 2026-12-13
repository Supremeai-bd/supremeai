"""#2220: main push skips re-verifying the exact tree a Rank-1 PR already verified — and deploy now honours gates.

বাংলা: প্রমাণ = `merge-verified-pr`-এর `verified-tree-<tree>` artifact (এই repo-র `unified-pipeline.yml`-এর
`pull_request` run থেকে)। অন্য যেকোনো ক্ষেত্রে (fork, ভিন্ন workflow, expired, API ত্রুটি) push-এ সব gate চলে।
"""

from __future__ import annotations

import pytest
from workflow_split_support import unified_jobs

from scripts.ci import verified_tree_proof as proof

REPO = "Supremeai-bd/supremeai"
TREE = "a" * 40
JOBS = unified_jobs()


def _api(artifacts, runs):
    calls = []

    def api(path):
        calls.append(path)
        if "/actions/artifacts?" in path:
            return {"artifacts": artifacts}
        run_id = int(path.rsplit("/", 1)[1])
        return runs[run_id]
    api.calls = calls
    return api


def _artifact(run_id=7, *, repo_id=1, head_repo_id=1, expired=False, name=None):
    return {"name": name or proof.PREFIX + TREE, "expired": expired,
            "workflow_run": {"id": run_id, "repository_id": repo_id, "head_repository_id": head_repo_id,
                             "head_sha": "h" * 40}}


GOOD_RUN = {"path": proof.WORKFLOW_PATH, "event": "pull_request"}


def test_tested_tree_from_same_repo_pr_run_is_verified():
    api = _api([_artifact()], {7: GOOD_RUN})
    verdict = proof.decide(REPO, TREE, api=api)
    assert verdict["verified"] is True and verdict["run_id"] == 7
    assert api.calls[0] == f"repos/{REPO}/actions/artifacts?name=verified-tree-{TREE}&per_page=10"


@pytest.mark.parametrize("artifact, run, reason", [
    (_artifact(head_repo_id=2), GOOD_RUN, "fork"),
    (_artifact(expired=True), GOOD_RUN, "expired"),
    (_artifact(name="verified-tree-" + "b" * 40), GOOD_RUN, "other tree"),
    (_artifact(), {"path": ".github/workflows/other.yml", "event": "pull_request"}, "other workflow"),
    (_artifact(), {"path": proof.WORKFLOW_PATH, "event": "push"}, "not a PR run"),
])
def test_untrusted_or_mismatched_evidence_never_skips_gates(artifact, run, reason):
    assert proof.decide(REPO, TREE, api=_api([artifact], {7: run}))["verified"] is False, reason


def test_no_artifact_or_bad_tree_means_full_reverification():
    assert proof.decide(REPO, TREE, api=_api([], {}))["verified"] is False
    assert proof.decide(REPO, "HEAD", api=_api([_artifact()], {7: GOOD_RUN}))["reason"] == "bad_tree_sha"


def test_api_error_is_fail_closed(monkeypatch, tmp_path):
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))

    def boom(*_a, **_k):
        raise RuntimeError("502")
    import scripts.ci.gh_transport as transport
    monkeypatch.setattr(transport, "owner_api", boom)
    monkeypatch.setitem(__import__("sys").modules, "gh_transport", transport)
    assert proof.main(["--tree", TREE]) == 0
    assert out.read_text() == "verified_tree=false\n"


def _cond(job):
    return " ".join(str(JOBS[job].get("if", "")).split())


def test_push_skips_only_on_verified_tree_and_deploy_honours_gate_results():
    tier = JOBS["resolve-execution-tier"]
    step = next(s for s in tier["steps"] if s.get("id") == "verified-tree")
    assert "github.event_name == 'push'" in step["if"] and "HEAD^{tree}" in step["run"]
    assert tier["permissions"].get("actions") == "read"
    skip = "(github.event_name != 'push' || needs.resolve-execution-tier.outputs.verified_tree != 'true')"
    assert _cond("fatal-gate") == skip.strip("()")
    assert _cond("guardian-preflight").startswith(skip)
    for gate in ("edge-gateway-gate", "syntax-and-governance-gate"):
        # বাংলা: fatal/guardian skip হলে এরাও skip। 2026-12-14 (#2265 nightly red):
        # c9688b26 recovery-মডেল `if`-এ `always() && !cancelled() && <explicit success>`
        # প্যাটার্ন আনে — invariant এখন স্পষ্ট success-চেকে পিন: always() হলে
        # !cancelled() + needs.fatal-gate.result == 'success' বাধ্যতামূলক (skipped
        # fatal-gate 'success' নয় → verified-tree পথে এরাও skip — চুক্তি অক্ষত);
        # failure()/success() বিধিনিষেধ অপরিবর্তিত — ওরা skip-together চুক্তি ভাঙে।
        assert {"fatal-gate", "guardian-preflight"} <= set(JOBS[gate]["needs"])
        cond = _cond(gate)
        if "always()" in cond:
            assert "!cancelled()" in cond, cond
            assert "needs.fatal-gate.result == 'success'" in cond, cond
            assert "failure()" not in cond and "success()" not in cond
        else:
            assert not any(fn in cond for fn in ("always()", "cancelled()", "failure()", "success()"))
    deploy = _cond("cd-deploy")
    for gate in ("fatal-gate", "syntax-and-governance-gate", "edge-gateway-gate"):
        assert gate in JOBS["cd-deploy"]["needs"]
        assert f"needs.{gate}.result != 'failure'" in deploy


def test_landing_records_the_tested_tree_before_merging():
    steps = JOBS["merge-verified-pr"]["steps"]
    names = [s.get("name", "") for s in steps]
    record = names.index("Record the verified tree for the main push")
    assert names.index("Resolve the tested merge tree") < record < names.index("Recheck the candidate and squash merge")
    upload = steps[record]
    assert upload["with"]["name"] == "verified-tree-${{ steps.tested-tree.outputs.tree }}"
    assert upload.get("continue-on-error") is True  # বাংলা: প্রমাণ না থাকলে push-এ gate চলে — merge আটকায় না
    resolve = steps[names.index("Resolve the tested merge tree")]
    assert resolve["env"]["TESTED_MERGE_SHA"] == "${{ needs.resolve-execution-tier.outputs.tested_sha }}"
