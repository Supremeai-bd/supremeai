"""scripts/testing/test_runners.py — `SuperAIVerifier.run_command` runs without a shell.

The method used ``shell=True`` (forbidden by the ``supremeai-no-shell-true``
Semgrep invariant); it now splits strings with ``shlex`` and resolves the
executable with ``shutil.which`` (so Windows ``.cmd`` shims still work). Two
call sites also piped through ``| head`` / ``| tail``, which hid ruff's exit
code and mypy's output; truncation now happens in Python.

বাংলা মন্তব্য: shell metacharacter (`;`, `|`) আর interpret হয় না — টেস্ট সেটাই পিন করে।
"""

from __future__ import annotations

import ast
import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "testing" / "test_runners.py"

pytest.importorskip("loguru")


def _load():
    spec = importlib.util.spec_from_file_location("_test_runners_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module  # dataclasses resolve their module via sys.modules
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def verifier(tmp_path_factory):
    module = _load()
    return module.SuperAIVerifier(repo_path=str(tmp_path_factory.mktemp("repo")))


def test_argv_list_runs(verifier) -> None:
    ok, out, _err = verifier.run_command([sys.executable, "-c", "print(41 + 1)"])
    assert ok and out.strip() == "42"


def test_string_command_is_split_not_shell_interpreted(verifier) -> None:
    # A shell would run `echo hacked` after `;` — without one it is just argv.
    cmd = f'"{sys.executable}" -c "import sys; print(len(sys.argv))" ; echo hacked'
    ok, out, _err = verifier.run_command(cmd)
    assert ok
    assert "hacked" not in out
    assert out.strip() == "4"  # ['-c', ';', 'echo', 'hacked'] -> argv len 4


def test_failure_and_empty_command(verifier) -> None:
    ok, _out, _err = verifier.run_command([sys.executable, "-c", "raise SystemExit(3)"])
    assert not ok
    assert verifier.run_command([]) == (False, "", "Empty command")


def test_no_shell_true_anywhere_in_the_script() -> None:
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg == "shell":
                    assert isinstance(kw.value, ast.Constant) and kw.value.value is False


def test_no_shell_pipes_left_in_commands() -> None:
    """No string literal may still carry a shell pipe/redirect (comments are fine)."""
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            assert "2>&1 |" not in node.value, node.value[:80]
