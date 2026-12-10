"""Offline contracts for the trusted live queue consolidation composite."""
from pathlib import Path
import os
import subprocess

import pytest
import yaml
from workflow_split_support import unified_workflow  # noqa: E402 — unified umbrella + _ci-*.yml অংশ (একই রান)

ROOT = Path(__file__).resolve().parents[2]
ACTION = ROOT / ".github/actions/sync-pr-queue/action.yml"


def action_step():
    action = yaml.safe_load(ACTION.read_text())
    assert action["runs"]["using"] == "composite"
    step = action["runs"]["steps"][0]
    assert step["env"] == {
        "ACTION_PATH": "${{ github.action_path }}",
        "QUEUE_REPOSITORY": "${{ inputs.repository }}",
    }
    return step


@pytest.mark.parametrize("repository,expected", [
    ("", []),
    ("Supremeai-bd/supremeai", ["--labels-repo", "supremeai", "--repo", "supremeai"]),
    ("owner/$(touch INJECTED)", ["--labels-repo", "$(touch INJECTED)", "--repo", "$(touch INJECTED)"]),
])
def test_action_uses_its_checkout_and_preserves_arguments(tmp_path, repository, expected):
    action_path = tmp_path / "trusted/.github/actions/sync-pr-queue"
    action_path.mkdir(parents=True)
    binary = tmp_path / "bin"
    binary.mkdir()
    fake = binary / "python3"
    fake.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$ARGV"\npwd > "$CWD_LOG"\nexit "${EXIT_CODE:-0}"\n')
    fake.chmod(0o755)
    argv = tmp_path / "argv"
    cwd_log = tmp_path / "cwd"
    env = {**os.environ, "PATH": f"{binary}:{os.environ['PATH']}", "ACTION_PATH": str(action_path),
           "QUEUE_REPOSITORY": repository, "ARGV": str(argv), "CWD_LOG": str(cwd_log)}
    result = subprocess.run(["bash", "-euo", "pipefail", "-c", action_step()["run"]], cwd=tmp_path,
                            env=env, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    args = argv.read_text().splitlines()
    assert Path(args[0]).resolve() == tmp_path / "trusted/scripts/ci/sync_pr_queue_labels.py"
    assert args[1:] == ["--live-queue", "--consolidate", "--no-follower-drain", *expected]
    assert cwd_log.read_text().strip() == str(tmp_path)
    assert not (tmp_path / "INJECTED").exists()


def test_action_propagates_failure(tmp_path):
    fake = tmp_path / "python3"
    fake.write_text("#!/bin/sh\nexit 7\n")
    fake.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}",
           "ACTION_PATH": str(tmp_path), "QUEUE_REPOSITORY": ""}
    result = subprocess.run(["bash", "-euo", "pipefail", "-c", action_step()["run"]], env=env, check=False)
    assert result.returncode == 7


def test_call_sites_keep_token_conditions_and_trusted_checkout():
    controller = yaml.safe_load((ROOT / ".github/workflows/pr-queue-controller.yml").read_text())
    steps = controller["jobs"]["wake-rank1-if-skipped"]["steps"]
    checkout = next(s for s in steps if s.get("uses", "").startswith("actions/checkout@"))
    assert checkout["with"] == {"ref": "main", "persist-credentials": False}
    assert steps[-1]["uses"] == "./.github/actions/sync-pr-queue"
    assert steps[-1]["if"] == "steps.completion.outputs.refresh == 'true'"
    assert steps[-1]["with"]["repository"] == "${{ github.repository }}"
    assert "SELF_HEAL_PAT" in steps[-1]["env"]["GH_TOKEN"]
    pipeline = unified_workflow()
    main_steps = pipeline["jobs"]["auto-update-open-prs"]["steps"]
    action = next(s for s in main_steps if s.get("uses") == "./.github/actions/sync-pr-queue")
    assert "GH_TOKEN" in action["env"]
    assert "with" not in action
