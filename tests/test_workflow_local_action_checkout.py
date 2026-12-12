"""Local action-গুলোর path আগের checkout-এর ভেতরে থাকতে হবে।"""

from __future__ import annotations

import os
from pathlib import Path, PurePosixPath
import subprocess

import pytest

yaml = pytest.importorskip("yaml")
ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.y*ml"))


def local_action_before_checkout(workflow: dict) -> list[str]:
    offenders: list[str] = []
    for job_id, job in (workflow.get("jobs") or {}).items():
        checkout_paths: set[PurePosixPath] = set()
        for index, step in enumerate(job.get("steps") or []):
            uses = str(step.get("uses") or "")
            if uses.startswith("actions/checkout@"):
                raw = str((step.get("with") or {}).get("path") or ".")
                path = PurePosixPath(raw)
                if not path.is_absolute() and ".." not in path.parts and "${{" not in raw:
                    checkout_paths.add(path)
            elif uses.startswith("./"):
                path = PurePosixPath(uses)
                # বাংলা: root action কেবল root checkout থেকে; subdirectory action
                # একই checkout-এর .github/actions গাছ থেকেই আসতে হবে।
                matched = ".." not in path.parts and any(
                    path.is_relative_to(checkout / ".github" / "actions")
                    for checkout in checkout_paths
                )
                if not matched:
                    offenders.append(f"{job_id}: step {index} uses {uses} before checkout")
    return offenders


@pytest.mark.parametrize("workflow_path", WORKFLOWS, ids=lambda p: p.name)
def test_local_actions_are_loaded_after_checkout(workflow_path):
    workflow = yaml.safe_load(workflow_path.read_text(encoding="utf-8")) or {}
    assert local_action_before_checkout(workflow) == []


def test_detector_catches_the_regression_and_respects_checkout_path():
    broken = {"jobs": {"j": {"steps": [{"uses": "./.github/actions/python-setup"}]}}}
    assert local_action_before_checkout(broken) == ["j: step 0 uses ./.github/actions/python-setup before checkout"]

    checkout = {"uses": "actions/checkout@abc", "with": {"path": "other"}}
    sub_path = {"jobs": {"j": {"steps": [checkout, {"uses": "./.github/actions/python-setup"}]}}}
    assert len(local_action_before_checkout(sub_path)) == 1
    sub_path["jobs"]["j"]["steps"][1]["uses"] = "./other/.github/actions/python-setup"
    assert local_action_before_checkout(sub_path) == []
    sub_path["jobs"]["j"]["steps"][1]["uses"] = "./other/../.github/actions/python-setup"
    assert len(local_action_before_checkout(sub_path)) == 1

    fixed = {"jobs": {"j": {"steps": [{"uses": "actions/checkout@abc"}, {"uses": "./.github/actions/x"}]}}}
    assert local_action_before_checkout(fixed) == []


def test_landing_jobs_load_action_from_trusted_base():
    workflow = yaml.safe_load((ROOT / ".github/workflows/unified-pipeline.yml").read_text())
    for job_id in ("owner-review-hold", "merge-verified-pr"):
        steps = workflow["jobs"][job_id]["steps"]
        checkout = next(s for s in steps if s.get("uses", "").startswith("actions/checkout@"))
        assert checkout["with"] == {
            "ref": "${{ needs.resolve-execution-tier.outputs.pr_base_sha }}",
            "path": "_verifier-base",
            "persist-credentials": False,
        }
        assert any(s.get("uses") == "./_verifier-base/.github/actions/select-gh-token" for s in steps)


@pytest.mark.parametrize("checkout", [".", "_verifier-base"])
def test_token_action_executes_script_from_its_own_checkout(tmp_path, checkout):
    action = yaml.safe_load((ROOT / ".github/actions/select-gh-token/action.yml").read_text())
    script = action["runs"]["steps"][0]["run"]
    assert action["runs"]["steps"][0]["env"]["ACTION_PATH"] == "${{ github.action_path }}"
    target = tmp_path / checkout / "scripts/ci/gh_token_pool.py"
    target.parent.mkdir(parents=True)
    target.touch()
    action_path = tmp_path / checkout / ".github/actions/select-gh-token"
    action_path.mkdir(parents=True)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "python3"
    fake.write_text('#!/bin/sh\nprintf "%s\\n" "$1" > "$CAPTURE"\npwd > "$CAPTURE.cwd"\n')
    fake.chmod(0o755)
    capture = tmp_path / "capture"
    # বাংলা: nested checkout-এর পাশে অন্য root checkout থাকলেও সেটির script চলবে না।
    if checkout != ".":
        untrusted = tmp_path / "scripts/ci/gh_token_pool.py"
        untrusted.parent.mkdir(parents=True)
        untrusted.touch()
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "ACTION_PATH": str(action_path), "CAPTURE": str(capture)}
    subprocess.run(["bash", "-eu", "-c", script], cwd=tmp_path, env=env, check=True)
    assert Path(capture.read_text().strip()).resolve() == target.resolve()
    assert Path((tmp_path / "capture.cwd").read_text().strip()) == tmp_path
