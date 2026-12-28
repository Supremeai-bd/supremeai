"""new_tool_scaffold (C5): skeleton generation, dry-run, overwrite refusal."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "ops/ci/new_tool_scaffold.py"


def _load():
    spec = importlib.util.spec_from_file_location("scaffold_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


scaffold = _load()


def test_scaffold_body_contract_bits():
    clean, body, stub = scaffold.scaffold("my_check.py", "Checks thing X")
    assert clean == "my_check.py"
    assert "Checks thing X" in body
    assert "--json" in body and "sys.stderr if args.json" in body
    assert "def main(argv" in body and "raise SystemExit(main())" in body
    assert "path: ops/ci/my_check.py" in stub
    assert "help_safe: true" in stub


def test_bad_name_rejected():
    for bad in ("../evil.py", "noext", "a/b.py", ""):
        try:
            scaffold.scaffold(bad, "x")
            raise AssertionError(f"{bad!r} should be rejected")
        except ValueError:
            pass


def test_dry_run_writes_nothing(tmp_path):
    assert scaffold.main(["--root", str(tmp_path), "my_check.py",
                          "--purpose", "Checks X"]) == 0
    assert not (tmp_path / "ops/ci/my_check.py").exists()


def test_write_then_refuse_overwrite_and_generated_runs(tmp_path):
    assert scaffold.main(["--root", str(tmp_path), "my_check.py",
                          "--purpose", "Checks X", "--write"]) == 0
    target = tmp_path / "ops/ci/my_check.py"
    assert target.exists()
    # overwrite কখনো নয়
    assert scaffold.main(["--root", str(tmp_path), "my_check.py",
                          "--write"]) == 1
    # generated skeleton আসলেই চলে এবং --json contract মানে
    proc = subprocess.run([sys.executable, str(target), "--json"],
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0
    assert json.loads(proc.stdout) == {"ok": True}


def test_main_json_pure_and_bad_name_exit(tmp_path, capsys):
    assert scaffold.main(["--root", str(tmp_path), "--json",
                          "my_check.py", "--purpose", "Checks X"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["path"] == "ops/ci/my_check.py"
    assert report["dry_run"] is True and report["written"] is False
    assert scaffold.main(["--root", str(tmp_path), "../evil.py"]) == 2
