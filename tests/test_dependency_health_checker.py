"""বাংলা: dependency checker-এর shell-free offline process ও truthful status contract।"""

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from ops.security import check_dependencies as checker


@pytest.mark.parametrize("args", [[], "echo unsafe", [""], [None], ["python", 1]])
def test_invalid_argv_is_rejected_without_starting_a_shell(monkeypatch, tmp_path, args):
    def forbidden(*args, **kwargs):
        pytest.fail("invalid argv started a process")

    monkeypatch.setattr(checker.subprocess, "run", forbidden)
    assert checker.run_command(args, tmp_path) is False


def test_missing_tool_is_a_failed_check_not_a_skip(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(checker.shutil, "which", lambda name: None)
    assert checker.run_command(["fixture-missing-tool", "check"], tmp_path) is False
    assert "fixture-missing-tool" in capsys.readouterr().out


def test_resolved_executable_and_args_are_passed_without_shell(monkeypatch, tmp_path):
    calls = []
    executable = str(tmp_path / "tools with spaces" / "poetry")
    monkeypatch.setattr(checker.shutil, "which", lambda name: executable)

    def run(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(stdout="fixture-check-ok")

    monkeypatch.setattr(checker.subprocess, "run", run)
    assert checker.run_command(["poetry", "check"], tmp_path) is True
    assert calls == [(
        [executable, "check"],
        {"shell": False, "check": True, "capture_output": True, "text": True,
         "cwd": tmp_path, "timeout": checker.COMMAND_TIMEOUT_SECONDS},
    )]


@pytest.mark.parametrize("failure", [
    subprocess.CalledProcessError(7, ["fixture"], output="fixture-out", stderr="fixture-err"),
    subprocess.TimeoutExpired(["fixture"], 1),
    FileNotFoundError("fixture-disappeared"),
    PermissionError("fixture-not-executable"),
])
def test_process_failure_is_false_not_success_or_uncaught(monkeypatch, tmp_path, failure):
    monkeypatch.setattr(checker.shutil, "which", lambda name: "/fixture/tool")

    def fail(*args, **kwargs):
        raise failure

    monkeypatch.setattr(checker.subprocess, "run", fail)
    assert checker.run_command(["fixture", "check"], tmp_path) is False


def test_real_process_treats_shell_metacharacters_as_literal_args(tmp_path):
    work = tmp_path / "workspace with spaces"
    work.mkdir()
    marker = work / "must-not-exist"
    script = work / "offline check.py"
    receipt = work / "verified-args"
    script.write_text(
        "import sys\nfrom pathlib import Path\nassert sys.argv[1] == sys.argv[2]\n"
        "Path('verified-args').write_text(sys.argv[1])\n"
    )
    payload = f"; touch {marker}; $(touch {marker}) & echo unsafe"
    assert checker.run_command([sys.executable, str(script), payload, payload], work) is True
    assert receipt.read_text() == payload
    assert not marker.exists()


def test_real_nonzero_process_is_failed_check(tmp_path):
    assert checker.run_command([sys.executable, "-c", "raise SystemExit(7)"], tmp_path) is False


def test_real_process_deadline_is_enforced(monkeypatch, tmp_path):
    monkeypatch.setattr(checker, "COMMAND_TIMEOUT_SECONDS", 0.1)
    assert checker.run_command([sys.executable, "-c", "import time; time.sleep(10)"], tmp_path) is False


@pytest.mark.parametrize("studio_present", [True, False])
@pytest.mark.parametrize("failed_tool", [None, "pnpm", "poetry"])
def test_main_uses_argv_and_propagates_failed_checks(
    monkeypatch, tmp_path, studio_present, failed_tool
):
    # #2567 restructure: backend moved core/ -> apps/core/ (match check_dependencies.main)
    (tmp_path / "apps" / "core").mkdir(parents=True)
    if studio_present:
        (tmp_path / "studio").mkdir()
        (tmp_path / "studio" / "package.json").write_text("{}")
    monkeypatch.setattr(checker, "PROJECT_ROOT", tmp_path)
    calls = []

    def run(command, cwd):
        calls.append((command, cwd))
        return command[0] != failed_tool

    monkeypatch.setattr(checker, "run_command", run)
    should_fail = failed_tool == "poetry" or (studio_present and failed_tool == "pnpm")
    if should_fail:
        with pytest.raises(SystemExit) as exc:
            checker.main()
        assert exc.value.code == 1
    else:
        checker.main()
    expected = [(["pnpm", "audit", "--prod"], tmp_path / "studio")] if studio_present else []
    assert calls == expected + [(["poetry", "check"], tmp_path / "apps" / "core")]  # #2567 restructure: backend is apps/core


def test_poetry_consistency_is_not_claimed_as_vulnerability_clearance(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(checker, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(checker, "run_command", lambda *args: True)
    checker.main()
    output = capsys.readouterr().out
    assert "CVE" in output
    assert "কোনো ঝুঁকি পাওয়া যায়নি" not in output


def test_retired_cli_path_is_not_advertised():
    source = Path(checker.__file__).read_text()
    assert "python ops/security/check_dependencies.py" in source
    assert "python ops/quality/check_dependencies.py" not in source
