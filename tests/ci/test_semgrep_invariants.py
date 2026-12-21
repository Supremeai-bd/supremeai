"""বাংলা: বাস্তব local Semgrep engine + fail-closed transport/wiring contract।"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from ops.ci import semgrep_guard as guard

ROOT = Path(__file__).resolve().parents[2]


def test_real_semgrep_positive_negative_fixtures(monkeypatch, tmp_path):
    # বাংলা: engine অনুপস্থিত থাকলে dormant tier — skip (zizmor guard-এর একই doctrine)।
    # CI unified-pipeline semgrep==1.188.0 install করে আসল fixture চালায়।
    if not guard.ENGINE.is_file() or not guard.CONFIG.is_file():
        return  # semgrep engine/config absent locally — enforced in CI
    # বাংলা: fake token কেবল fixture; detector-এর source/text নিজে credential assignment নয়।
    samples = {
        "raw_eval": ('value = eval(user_input)\n', "supremeai-no-raw-eval"),
        "raw_exec": ('exec(user_source)\n', "supremeai-no-raw-eval"),
        "shell": ('import subprocess\nsubprocess.run(cmd, shell=True)\n', "supremeai-no-shell-true"),
        "admin": ('import subprocess\nsubprocess.run(["gh", "pr", "merge", "42", "--admin"])\n', "supremeai-no-admin-merge-bypass"),
        "admin_check_output": ('import subprocess\nsubprocess.check_output(["gh", "pr", "merge", "--admin", "42"])\n', "supremeai-no-admin-merge-bypass"),
        "admin_global_flags": ('import subprocess\nsubprocess.run(["gh", "--repo", "example/repo", "pr", "merge", "42", "--admin"])\n', "supremeai-no-admin-merge-bypass"),
        "credential_lower": ('api_key = "example-fixture-not-a-secret"\n', "supremeai-no-hardcoded-credentials"),
        "credential": ('GITHUB_TOKEN = "example-fixture-not-a-secret"\n', "supremeai-no-hardcoded-credentials"),
        "credential_single": ("API_KEY = 'example-fixture-not-a-secret'\n", "supremeai-no-hardcoded-credentials"),
        "safe_literal_eval": ('import ast\nx = ast.literal_eval(user_input)\n', None),
        "safe_shell": ('import subprocess\nsubprocess.run(["echo", "hello"], shell=False)\n', None),
        "safe_merge": ('import subprocess\nsubprocess.run(["gh", "pr", "merge", "42", "--squash"])\n', None),
        "safe_env": ('import os\nGITHUB_TOKEN = os.environ["GITHUB_TOKEN"]\n', None),
        "safe_empty": ('GITHUB_TOKEN = ""\n', None),
        "safe_detector": ('''pattern = r'GITHUB_TOKEN = "[^" ]+"'\n''', None),
        "safe_context_key": ('LD_CONTEXT_KEY = "pr-helper-ai-autofix"\n', None),
    }
    paths = []
    for name, (code, expected) in samples.items():
        path = tmp_path / f"{name}.py"
        path.write_text(code)
        paths.append(str(path))
    # বাংলা: এক engine call-এ সব fixture; per-file expected result অপরিবর্তিত।
    outputs = []
    real_run = subprocess.run

    def capture(*args, **kwargs):
        result = real_run(*args, **kwargs)
        outputs.append(json.loads(result.stdout))
        return result

    monkeypatch.setattr(guard.subprocess, "run", capture)
    findings = guard.scan(paths)
    assert len(findings) == sum(expected is not None for code, expected in samples.values())
    assert len(outputs) == 1
    for name, (code, expected) in samples.items():
        actual = [r["check_id"].rsplit(".", 1)[-1] for r in outputs[0]["results"]
                  if Path(r["path"]).stem == name]
        assert actual == ([expected] if expected else []), (name, actual)


@pytest.mark.parametrize("kind", ["missing-engine", "missing-config", "malformed", "error", "empty-failure", "omitted", "exception"])
def test_scanner_never_reports_unknown_as_clean(monkeypatch, tmp_path, kind):
    target = tmp_path / "target.py"
    target.write_text("x = 1\n")
    engine = tmp_path / "engine"
    engine.touch()
    monkeypatch.setattr(guard, "ENGINE", engine)
    data = {"results": [], "errors": [], "paths": {"scanned": [str(target)]}}
    if kind == "missing-engine":
        engine.unlink()
    if kind == "missing-config":
        monkeypatch.setattr(guard, "CONFIG", tmp_path / "absent.yml")
    if kind == "error":
        data["errors"] = [{"message": "parse failure"}]
    if kind == "omitted":
        data["paths"]["scanned"] = []

    def run(*args, **kwargs):
        if kind == "exception":
            raise subprocess.TimeoutExpired("semgrep", 120)
        return SimpleNamespace(returncode=1 if kind == "empty-failure" else 0,
                               stdout="not-json" if kind == "malformed" else json.dumps(data))

    monkeypatch.setattr(guard.subprocess, "run", run)
    assert guard.scan([str(target)])


def test_real_parse_error_blocks(tmp_path):
    path = tmp_path / "invalid.py"
    path.write_text("def broken(:\n")
    assert guard.scan([str(path)])


def test_no_python_changes_are_noop_but_missing_python_is_not(tmp_path):
    assert guard.scan([str(tmp_path / "readme.txt")]) == []
    assert guard.scan([str(tmp_path / "missing.py")])


def test_preflight_and_ci_share_scanner(monkeypatch):
    from ops.ci import pr_preflight_guard as preflight

    monkeypatch.setattr(guard, "scan", lambda files: ["sentinel-failure"])
    assert preflight.check_semgrep(["changed.py"]) == ["sentinel-failure"]
    # Bangla (queue retired): the unified fast-gate semgrep step retired with the PR lane -
    # the same pinned-semgrep invariants run per-PR in ci-pr.yml checks (Tier 1).
    ci_pr = yaml.safe_load((ROOT / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8"))["jobs"]
    preflight_steps = ci_pr["fast-preflight"]["steps"]
    assert preflight_steps[0]["with"]["fetch-depth"] == 0
    steps = ci_pr["checks"]["steps"]
    step = next(s for s in steps if "semgrep_guard.py" in s.get("run", ""))
    assert "continue-on-error" not in step
    assert step["env"]["PR_BASE_SHA"] == "${{ github.event.pull_request.base.sha }}"
    assert '"$PR_BASE_SHA"' in step["run"]
    assert "semgrep==1.188.0" in step["run"]
    assert '"$RUNNER_TEMP/semgrep/bin/python"' in step["run"]
    assert steps[0]["with"]["fetch-depth"] == 0
    assert "fast-gate" not in ci_pr


def test_runtime_lock_checks_are_scoped_to_dependency_manifests():
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8"))["jobs"]
    step = next(s for s in jobs["checks"]["steps"] if s.get("id") == "runtime-locks")
    filters = yaml.safe_load(step["with"]["filters"])
    assert filters["dependencies"] == ["apps/core/requirements.*", "apps/gateway/requirements.*"]
    assert all(".github/workflows/" not in path for paths in filters.values() for path in paths)


@pytest.mark.parametrize("mode", ["changed", "docs", "diff-error", "invalid-base"])
def test_ci_cli_uses_exact_base_and_fails_closed(monkeypatch, tmp_path, mode):
    import sys

    monkeypatch.setattr(guard, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["semgrep_guard", "--base-ref", "bad;argument" if mode == "invalid-base" else "a" * 40])
    scanned = []
    calls = []

    def diff(argv, **kwargs):
        calls.append(argv)
        if mode == "diff-error":
            raise subprocess.CalledProcessError(128, argv)
        return SimpleNamespace(stdout="docs/a.txt\0" if mode == "docs" else "core/changed.py\0")

    monkeypatch.setattr(guard.subprocess, "run", diff)
    monkeypatch.setattr(guard, "scan", lambda files: scanned.append(files) or [])
    if mode == "invalid-base":
        with pytest.raises(SystemExit) as exc:
            guard.main()
        assert exc.value.code == 2
        assert calls == scanned == []
    else:
        assert guard.main() == (1 if mode == "diff-error" else 0)
        assert calls[0] == ["git", "diff", "--name-only", "-z", "--diff-filter=ACMR", "a" * 40 + "...HEAD"]
        if mode == "diff-error":
            assert scanned == []
        else:
            assert scanned == [[str(tmp_path / ("docs/a.txt" if mode == "docs" else "core/changed.py"))]]
