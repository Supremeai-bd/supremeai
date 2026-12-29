"""C1 tier-5: --json contracts for advisory/bisect/garbage guards."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _run(script: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(ROOT / "ops/ci" / script), *args],
        cwd=str(ROOT), capture_output=True, text=True, timeout=300)


def test_advisory_fast_preflight_json():
    proc = _run("advisory_fast_preflight.py", "--json", "--changed-since", "HEAD")
    data = json.loads(proc.stdout)
    assert proc.returncode == 0
    assert data["phase"] == "6-advisory-fast-preflight"
    assert data["outcome"] in ("no-tests-selected", "pass", "fail", "budget-exceeded")
    assert isinstance(data["selected_tests"], list)
    proc2 = _run("advisory_fast_preflight.py", "--changed-since", "HEAD")
    assert proc2.returncode == 0 and "advisory preflight:" in proc2.stdout


def test_bisect_lesson_feed_json_noop_and_self_test():
    proc = _run("bisect_lesson_feed.py", "--json")
    data = json.loads(proc.stdout)
    assert proc.returncode == 0 and data["fed"] is False
    assert data["reason"] == "no --report given"
    proc2 = _run("bisect_lesson_feed.py", "--self-test", "--json")
    assert proc2.returncode == 0 and json.loads(proc2.stdout) == {"self_test_ok": True}
    proc3 = _run("bisect_lesson_feed.py", "--report", "/nonexistent/report.json", "--json")
    data3 = json.loads(proc3.stdout)
    assert proc3.returncode == 0 and data3["reason"] == "report not found"
    proc4 = _run("bisect_lesson_feed.py")
    assert proc4.returncode == 0 and "honest no-op" in proc4.stdout


def test_docs_garbage_tree_sweep_json_check_and_list():
    proc = _run("docs_garbage_tree_sweep.py", "--json")
    data = json.loads(proc.stdout)
    assert proc.returncode in (0, 2)
    assert data["ok"] is (proc.returncode == 0)
    assert isinstance(data["new_offenders"], list) and "grandfathered" in data
    proc2 = _run("docs_garbage_tree_sweep.py", "--list", "--json")
    data2 = json.loads(proc2.stdout)
    assert proc2.returncode == 0 and data2["mode"] == "list"
    assert data2["count"] == len(data2["offenders"])


def test_docs_garbage_regen_json_in_tmp(tmp_path, capsys):
    spec = importlib.util.spec_from_file_location(
        "garbage_under_test", ROOT / "ops/ci/docs_garbage_tree_sweep.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    mod.BASELINE_PATH = tmp_path / "baseline.txt"
    rc = mod.main(["--regen", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert rc == 0 and data["regenerated"] is True
    assert mod.BASELINE_PATH.is_file()


def test_labs_register_tier5_and_run():
    spec = importlib.util.spec_from_file_location(
        "labs_tier5_under_test", ROOT / "ops/ci/verification_labs.py")
    labs = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = labs
    spec.loader.exec_module(labs)
    names = [lab[0] for lab in labs.LABS]
    for expected in ("advisory_fast_preflight", "bisect_lesson_feed", "docs_garbage_tree_sweep"):
        assert expected in names
    for lab_name in ("bisect_lesson_feed", "docs_garbage_tree_sweep"):
        entry = next(lab for lab in labs.LABS if lab[0] == lab_name)
        result = labs.run_lab(ROOT, *entry)
        assert result["status"] == "pass" and result["json_contract"] is True, lab_name
