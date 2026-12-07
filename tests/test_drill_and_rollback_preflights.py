"""Backup-restore drill + rollback-rehearsal preflights (wired into CI 2026-12-07).

Both harnesses pointed at ``docs/deployment/*.md``, ``ci-deploy-production.yml``
and ``docs/audits/`` — none of which ever existed — so they could only FAIL and
had no caller (dead-code audit, issue #892, WIRE verdict). They now target the
real runbooks and run in the fast guard lane via ``--check``.

বাংলা মন্তব্য: এই টেস্ট পিন করে — (১) আসল tree-তে দুটোই সবুজ, (২) ফাস্ট রোস্টারে
আছে, (৩) পুরোনো ভূতুড়ে path আর ফিরে আসেনি।
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
DRILL = REPO_ROOT / "scripts" / "backup" / "drill_preflight.py"
REHEARSAL = REPO_ROOT / "scripts" / "deploy" / "rollback_rehearsal_preflight.py"


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[name] = module  # dataclasses resolve their module via sys.modules
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def drill():
    return _load(DRILL, "_drill_preflight_under_test")


@pytest.fixture(scope="module")
def rehearsal():
    return _load(REHEARSAL, "_rollback_rehearsal_preflight_under_test")


@pytest.mark.parametrize("which", ["drill", "rehearsal"])
def test_self_test_passes(which, request) -> None:
    assert request.getfixturevalue(which).self_test() == 0


@pytest.mark.parametrize("which", ["drill", "rehearsal"])
def test_check_mode_is_green_on_the_real_tree(which, request) -> None:
    module = request.getfixturevalue(which)
    failed = [r for r in module.run_checks(REPO_ROOT) if r.severity == module.BLOCKING and not r.ok]
    assert failed == []
    assert module.main(["--check"]) == 0


@pytest.mark.parametrize("which", ["drill", "rehearsal"])
def test_check_mode_fails_when_a_blocking_check_fails(which, request, monkeypatch) -> None:
    module = request.getfixturevalue(which)
    broken = module.CheckResult("synthetic", module.BLOCKING, False, "forced failure")
    monkeypatch.setattr(module, "self_test", lambda: 0)  # isolate the preflight half
    monkeypatch.setattr(module, "run_checks", lambda root=None: [broken])
    assert module.main(["--check"]) == 1


def test_rehearsal_requires_the_rollback_lane(rehearsal, tmp_path) -> None:
    workflow = tmp_path / rehearsal.DEPLOY_WORKFLOW
    workflow.parent.mkdir(parents=True)
    workflow.write_text("name: pipeline\n", encoding="utf-8")
    assert not rehearsal.check_deploy_workflow(tmp_path).ok
    workflow.write_text(f"inputs:\n  {rehearsal.DEPLOY_WORKFLOW_MARKER}\n", encoding="utf-8")
    assert rehearsal.check_deploy_workflow(tmp_path).ok


@pytest.mark.parametrize("path", [DRILL, REHEARSAL])
def test_phantom_targets_are_gone(path: Path) -> None:
    code_lines = [
        line for line in path.read_text(encoding="utf-8").splitlines() if " = Path(" in line
    ]
    joined = "\n".join(code_lines)
    for phantom in ("docs/deployment/", "ci-deploy-production.yml", '"docs/audits"'):
        assert phantom not in joined


@pytest.mark.parametrize(
    "script", ["scripts/backup/drill_preflight.py", "scripts/deploy/rollback_rehearsal_preflight.py"]
)
def test_wired_into_the_fast_guard_roster(script: str) -> None:
    roster = _load(REPO_ROOT / "scripts" / "ci" / "run_all_guards.py", "_run_all_guards_under_test")
    entry = ["python", script, "--check"]
    assert entry in roster.GUARDS
    assert roster.is_fast(entry)
