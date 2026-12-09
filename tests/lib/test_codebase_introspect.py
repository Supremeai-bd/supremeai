"""Offline pytest coverage for scripts/lib/codebase_introspect.py.

Locks the self-adapting meta-audit engine contract:

  - namespace-package-aware import resolution (no false orphan tests on
    Python 3.3+ implicit packages — the exact bug the first draft had);
  - docstring-aware stale-path scanning (fixture examples in docstrings are
    by design, never findings);
  - placeholder-stem filtering (x/rogue/does_not_exist style fixture names);
  - end-to-end findings on synthetic trees (orphan script/test, stale path);
  - CLI surface: --json stays machine-clean, --section filters, --check
    gates only on high-confidence blockers.

Stdlib-only. Offline. Synthetic trees in tmp_path; never asserts on the
real repo's findings (those move over time — the engine must judge the
fixture tree, not the repo).
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

# fixtures (tmp_path, capsys) are provided by the pytest runner; no direct
# pytest import is needed in this module.
_ROOT = Path(__file__).resolve().parents[2]
_LIB = _ROOT / "scripts" / "lib"

_spec = importlib.util.spec_from_file_location(
    "codebase_introspect", _LIB / "codebase_introspect.py"
)
ci = importlib.util.module_from_spec(_spec)
# register before exec: @dataclass processing resolves the module namespace
# via sys.modules[cls.__module__] (None crash otherwise).
sys.modules.setdefault("codebase_introspect", ci)
_spec.loader.exec_module(ci)


def _make_repo(tmp_path: Path) -> Path:
    """Synthetic repo skeleton the engine can scan."""
    root = tmp_path / "repo"
    (root / "scripts" / "ci").mkdir(parents=True)
    (root / "scripts" / "lib").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / ".git").mkdir()
    (root / "scripts" / "lib" / "auto_discovery.py").write_text(
        "# stub discovery lib\n", encoding="utf-8"
    )
    return root


class TestModuleResolution:
    def test_namespace_package_module_resolves(self, tmp_path):
        # scripts/ci/x.py exists, no __init__.py -> scripts.ci.x imports fine
        root = tmp_path
        (root / "scripts" / "ci").mkdir(parents=True)
        (root / "scripts" / "ci" / "guard.py").touch()
        assert ci._module_exists(root, "scripts.ci.guard") is True

    def test_regular_package_module_resolves(self, tmp_path):
        root = tmp_path
        pkg = root / "scripts" / "lib"
        pkg.mkdir(parents=True)
        (pkg / "__init__.py").touch()
        (pkg / "auto_discovery.py").touch()
        assert ci._module_exists(root, "scripts.lib.auto_discovery") is True

    def test_missing_module_fails_resolution(self, tmp_path):
        root = tmp_path
        (root / "scripts").mkdir()
        assert ci._module_exists(root, "scripts.ci.does_not_exist") is False

    def test_orphan_test_detection_uses_namespace_resolution(self, tmp_path):
        # A test importing a REAL namespace module must NOT be flagged.
        root = _make_repo(tmp_path)
        t = root / "tests" / "test_healthy.py"
        t.write_text("from scripts.lib import auto_discovery\n", encoding="utf-8")
        findings = ci.orphan_tests(root, [t])
        assert findings == []

    def test_orphan_test_detection_flags_dead_imports(self, tmp_path):
        root = _make_repo(tmp_path)
        t = root / "tests" / "test_dead.py"
        t.write_text("from scripts.lib import vanished_module\n", encoding="utf-8")
        findings = ci.orphan_tests(root, [t])
        assert len(findings) == 1
        assert findings[0].confidence == "high"


class TestStalePathScan:
    def test_docstring_paths_excluded(self, tmp_path):
        root = tmp_path
        s = root / "sample_guard.py"
        s.write_text(
            '"""Usage examples in docstring are by design:\n'
            "    python sample_guard.py --plan core/planned_violation.py\n"
            '"""\n'
            "print('ok')\n",
            encoding="utf-8",
        )
        findings = ci.stale_paths(root, [s])
        assert findings == []

    def test_real_code_path_missing_flagged(self, tmp_path):
        root = tmp_path
        s = root / "sample_guard.py"
        s.write_text(
            "PLAN = 'core/configs/this_really_does_not_exist_anywhere.py'\n",
            encoding="utf-8",
        )
        findings = ci.stale_paths(root, [s])
        assert len(findings) == 1
        assert "this_really_does_not_exist_anywhere.py" in findings[0].detail

    def test_existing_path_not_flagged(self, tmp_path):
        root = tmp_path
        (root / "core").mkdir()
        (root / "core" / "real.py").touch()
        s = root / "sample_guard.py"
        s.write_text("PLAN = 'core/real.py'\n", encoding="utf-8")
        assert ci.stale_paths(root, [s]) == []

    def test_placeholder_stems_skipped(self, tmp_path):
        root = tmp_path
        s = root / "sample_guard.py"
        s.write_text(
            "FIX = 'core/x.py'\nOTHER = 'tests/does_not_exist.py'\n",
            encoding="utf-8",
        )
        assert ci.stale_paths(root, [s]) == []


class TestEndToEnd:
    def test_report_builds_on_synthetic_repo(self, tmp_path):
        root = _make_repo(tmp_path)
        (root / "scripts" / "ci" / "stale_inv.py").write_text(
            "TARGETS = ['core/configs/phantom_inventory.py']\n"
        )
        (root / "tests" / "test_dead_import.py").write_text(
            "from scripts.ci import missing_guard_module\n"
        )
        rep = ci.build_report(root)
        assert rep.scanned_scripts >= 1
        kinds = {f.kind for f in rep.findings}
        assert "stale_path" in kinds
        assert "orphan_test" in kinds
        # machine-readable round trip
        parsed = json.loads(rep.to_json())
        assert parsed["stats"]["stale_path"] >= 1

    def test_untested_script_finding(self, tmp_path):
        root = _make_repo(tmp_path)
        (root / "scripts" / "ci" / "no_tests_here.py").write_text("# x\n")
        rep = ci.build_report(root)
        untested = [f.target for f in rep.by_kind("untested_script")]
        assert "scripts/ci/no_tests_here.py" in untested


class TestCli:
    def _run(self, capsys, *argv, root):
        argv = ["--root", str(root), *argv]
        exit_code = ci.main(list(argv))
        return exit_code, capsys.readouterr()

    def test_json_output_is_machine_clean(self, tmp_path, capsys):
        root = _make_repo(tmp_path)
        code, out = self._run(capsys, "--json", root=root)
        assert code == 0
        parsed = json.loads(out.out)
        assert {"scanned_scripts", "scanned_tests", "findings", "stats"} <= set(parsed)

    def test_section_filter(self, tmp_path, capsys):
        root = _make_repo(tmp_path)
        (root / "scripts" / "ci" / "stale_only.py").write_text(
            "T = ['core/configs/never_existed_inventory.py']\n"
        )
        code, out = self._run(capsys, "--section", "stale", root=root)
        assert code == 0
        assert "never_existed_inventory.py" in out.out

    def test_check_exit_zero_on_clean_tree(self, tmp_path, capsys):
        root = _make_repo(tmp_path)
        code, out = self._run(capsys, "--check", root=root)
        assert code == 0
        assert "check ok: no orphan tests" in out.out

    def test_check_exit_one_on_orphan_test(self, tmp_path, capsys):
        root = _make_repo(tmp_path)
        (root / "tests" / "test_dead.py").write_text(
            "from scripts.ci import vanished_everywhere\n"
        )
        code, out = self._run(capsys, "--check", root=root)
        assert code == 1
        assert "CHECK FAILED" in out.err


def test_split_checks_module_is_the_same_api_re_exported():
    # codebase_introspect re-exports the per-file checks from introspect_checks (line-budget split):
    # one implementation, and the old import surface still works.
    import introspect_checks

    for name in ("IntrospectFinding", "orphan_tests", "stale_paths", "untested_scripts", "_module_exists"):
        assert getattr(ci, name) is getattr(introspect_checks, name)
