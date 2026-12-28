"""cli_registry_check: missing paths are errors; unregistered mains are debt."""

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "ops/ci/cli_registry_check.py"


def _load():
    spec = importlib.util.spec_from_file_location("cli_registry_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


check = _load()

MAIN_SCRIPT = '"""Tool."""\nimport argparse\ndef main():\n    argparse.ArgumentParser().parse_args()\n'


def _fake_root(tmp_path: Path, registry_body: str) -> Path:
    (tmp_path / "ops/ci").mkdir(parents=True)
    (tmp_path / "ops/ci/registered.py").write_text(MAIN_SCRIPT, encoding="utf-8")
    (tmp_path / "ops/ci/unregistered.py").write_text(MAIN_SCRIPT, encoding="utf-8")
    (tmp_path / "docs/runbooks").mkdir(parents=True)
    (tmp_path / "docs/runbooks/manual_tools.yml").write_text(registry_body, encoding="utf-8")
    return tmp_path


GOOD = (
    "tools:\n"
    "  - path: ops/ci/registered.py\n"
    "    category: ops\n    purpose: Registered tool\n    when: manual\n"
    "    command: python3 ops/ci/registered.py --help\n    help_safe: true\n"
)
GHOST = GOOD + (
    "  - path: ops/ci/ghost.py\n"
    "    category: ops\n    purpose: Ghost tool\n    when: manual\n"
    "    command: python3 ops/ci/ghost.py --help\n    help_safe: true\n"
)


def test_missing_path_is_error_unregistered_is_debt(tmp_path):
    root = _fake_root(tmp_path, GHOST)
    report = check.check_registry(root)
    assert any("ghost.py" in e and "missing on disk" in e for e in report["errors"])
    assert report["unregistered_main_scripts"] == ["ops/ci/unregistered.py"]
    # debt must NOT be a hard error (manual registry covers manual tools only)
    assert not any("unregistered" in e for e in report["errors"])


def test_clean_registry_has_no_errors(tmp_path):
    root = _fake_root(tmp_path, GOOD)
    report = check.check_registry(root)
    assert report["errors"] == []
    assert report["entries"] == 1


def test_main_check_and_strict_exit_codes(tmp_path):
    root = _fake_root(tmp_path, GOOD)
    # unregistered debt exists but --check (non-strict) passes
    assert check.main(["--root", str(root), "--check"]) == 0
    # --strict promotes debt to failure
    assert check.main(["--root", str(root), "--check", "--strict"]) == 1
    # broken registry fails even without --strict
    root2 = _fake_root(tmp_path / "second", GHOST)
    assert check.main(["--root", str(root2), "--check"]) == 1


def test_json_stdout_pure(tmp_path, capsys):
    root = _fake_root(tmp_path, GOOD)
    assert check.main(["--root", str(root), "--json"]) == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["entries"] == 1 and parsed["errors"] == []
    md = check.render_markdown(parsed)
    assert "0 error(s)" in md
