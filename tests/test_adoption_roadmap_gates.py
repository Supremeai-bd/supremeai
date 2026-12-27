"""Adoption roadmap gates — dead-env self-test, ruff ratchet, impact test
selection, diff-coverage, guardian baseline prune।

বাংলা: roadmap Phase 0/1/2-এর tooling-এর pure-logic + wiring যাচাই —
কোনোটাই network/provider ছাড়া চলে না; self-tests subprocess-এও চালানো হয়
যাতে roster entry গুলো আসলেই সবুজ থাকে।
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "apps"), str(ROOT / "apps" / "core")):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run_script(rel: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(ROOT / rel), *args],
        cwd=ROOT, capture_output=True, text=True, timeout=300, check=False,
    )


class DeadEnvSelfTestTest(unittest.TestCase):
    def test_self_test_subprocess_passes(self):
        proc = _run_script("ops/ci/dead_env_report.py", "--self-test")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


class RuffRatchetTest(unittest.TestCase):
    def setUp(self):
        self.mod = _load("adoption_ruff_ratchet", "ops/ci/ruff_ratchet.py")

    def test_evaluate_matrix(self):
        self.assertTrue(self.mod.evaluate(10, 10)[0])
        self.assertTrue(self.mod.evaluate(9, 10)[0])
        self.assertFalse(self.mod.evaluate(11, 10)[0])
        self.assertTrue(self.mod.evaluate(0, 0)[0])

    def test_baseline_file_schema_and_scope(self):
        baseline = self.mod.load_baseline()
        self.assertIsInstance(baseline["count"], int)
        self.assertGreater(baseline["count"], 0)
        self.assertEqual(baseline["scope"], ["apps/core", "apps/gateway", "apps/browser", "ops/ci"])

    def test_self_test_subprocess_passes(self):
        proc = _run_script("ops/ci/ruff_ratchet.py", "--self-test")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


class SelectTestsTest(unittest.TestCase):
    def setUp(self):
        self.mod = _load("adoption_select_tests", "ops/ci/select_tests.py")

    def _synthetic_tree(self, root: Path) -> None:
        (root / "pkg").mkdir(parents=True)
        (root / "pkg" / "a.py").write_text("def f():\n    return 1\n", encoding="utf-8")
        (root / "pkg" / "b.py").write_text("from pkg.a import f\n\ndef g():\n    return f()\n", encoding="utf-8")
        (root / "pkg" / "unrelated.py").write_text("X = 1\n", encoding="utf-8")
        (root / "tests").mkdir()
        (root / "tests" / "test_a.py").write_text("from pkg.a import f\n", encoding="utf-8")
        (root / "tests" / "test_b.py").write_text("from pkg.b import g\n", encoding="utf-8")
        (root / "tests" / "test_unrelated.py").write_text("from pkg.unrelated import X\n", encoding="utf-8")

    def test_transitive_closure_selects_only_affected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._synthetic_tree(root)
            py_files = [p.resolve() for p in root.rglob("*.py")]
            reverse = self.mod.build_reverse_graph(root.resolve(), py_files)
            closure = self.mod.reverse_closure(reverse, [root / "pkg" / "a.py"])
            selected = {p.name for p in closure if self.mod._is_test_file(p.relative_to(root.resolve()))}
        self.assertEqual(selected, {"test_a.py", "test_b.py"})

    def test_self_test_subprocess_passes(self):
        proc = _run_script("ops/ci/select_tests.py", "--self-test")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_real_repo_selects_mining_test_for_mining_module(self):
        selected = self.mod.select_tests(["apps/core/services/brain/experience_mining.py"])
        self.assertIn("tests/test_adoption_tiny_brain_mining.py", selected)


class DiffCoverageGateTest(unittest.TestCase):
    def setUp(self):
        self.mod = _load("adoption_diff_coverage", "ops/ci/diff_coverage_gate.py")

    def test_parse_diff_new_lines(self):
        diff = (
            "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n"
            "@@ -1,2 +1,3 @@\n line1\n-old\n+new1\n+new2\n"
            "diff --git a/new.py b/new.py\n--- /dev/null\n+++ b/new.py\n"
            "@@ -0,0 +1,2 @@\n+alpha\n+beta\n"
        )
        parsed = self.mod.parse_unified_diff(diff)
        self.assertEqual(parsed["x.py"], [2, 3])
        self.assertEqual(parsed["new.py"], [1, 2])

    def test_compute_threshold_and_no_data(self):
        coverage = {"files": {"apps/x.py": {"executed_lines": [1, 2], "missing_lines": [3]}}}
        verdict = self.mod.compute_diff_coverage(coverage, {"apps/x.py": [1, 2, 3]}, 80.0)
        self.assertEqual(verdict["relevant_lines"], 3)
        self.assertEqual(verdict["covered_lines"], 2)
        self.assertFalse(verdict["ok"])
        verdict2 = self.mod.compute_diff_coverage(coverage, {"apps/x.py": [1]}, 80.0)
        self.assertTrue(verdict2["ok"])
        verdict3 = self.mod.compute_diff_coverage({"files": {}}, {"brand_new.py": [1]}, 80.0)
        self.assertFalse(verdict3["ok"])
        self.assertEqual(verdict3["no_coverage_data"], ["brand_new.py"])
        verdict4 = self.mod.compute_diff_coverage(coverage, {}, 80.0)
        self.assertTrue(verdict4["ok"])  # relevant=0 → vacuous pass

    def test_self_test_subprocess_passes(self):
        proc = _run_script("ops/ci/diff_coverage_gate.py", "--self-test")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


class GuardianBaselinePruneTest(unittest.TestCase):
    def test_baseline_count_matches_sorted_actual_list(self):
        baseline = json.loads((ROOT / "ops/ops/architecture_gap_baseline.json").read_text(encoding="utf-8"))
        modules = baseline["unreachable_modules"]
        self.assertEqual(baseline["_count"], len(modules))
        self.assertEqual(modules, sorted(modules))
        self.assertLessEqual(len(modules), 20)  # pruned from 166 stale entries


class RosterWiringTest(unittest.TestCase):
    def test_roster_contains_new_self_tests(self):
        roster = (ROOT / "ops/ci/run_all_guards.py").read_text(encoding="utf-8")
        for script in ("dead_env_report.py", "ruff_ratchet.py", "select_tests.py", "diff_coverage_gate.py"):
            self.assertIn(f'"ops/ci/{script}", "--self-test"', roster)


if __name__ == "__main__":
    unittest.main()
