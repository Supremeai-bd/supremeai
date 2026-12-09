#!/usr/bin/env python3
"""Offline tests for test parity guard."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / "scripts" / "ci"))

import test_parity_guard as tpg


class TestParityGuard(unittest.TestCase):
    def test_run_guard_on_real_repo_passes(self):
        ok, missing = tpg.run_guard(_ROOT)
        self.assertTrue(ok, f"missing tests: {missing}")

    def test_missing_script_detected(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "scripts" / "agents").mkdir(parents=True)
            (root / "scripts" / "ci").mkdir(parents=True)
            (root / "scripts" / "agents" / "foo_bar.py").write_text(
                "# x", encoding="utf-8"
            )
            (root / "tests").mkdir()
            ok, missing = tpg.run_guard(root)
            self.assertFalse(ok)
            self.assertIn("scripts/agents/foo_bar.py", missing)

    def test_allowlisted_script_ok(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "scripts" / "agents").mkdir(parents=True)
            (root / "scripts" / "ci").mkdir(parents=True)
            # run_all_guards.py stays in ALLOWLIST (meta dispatcher) in the
            # v2 self-adapting guard; entries whose target file is gone are
            # pruned dynamically, so the fixture must create a live one.
            (root / "scripts" / "ci" / "run_all_guards.py").write_text(
                "# x", encoding="utf-8"
            )
            ok, _missing = tpg.run_guard(root)
            self.assertTrue(ok)


class TestSelfAdaptingV2(unittest.TestCase):
    """v2 behaviour: the guard adapts to the live tree instead of hand-maintained
    inventories (dead allowlist keys, non-.py keys, dynamic coverage evidence,
    self-shrinking baseline)."""

    def _minimal_root(self, td: str) -> Path:
        root = Path(td)
        (root / "scripts" / "agents").mkdir(parents=True)
        (root / "scripts" / "ci").mkdir(parents=True)
        return root

    def test_dead_allowlist_key_pruned(self):
        with tempfile.TemporaryDirectory() as td:
            root = self._minimal_root(td)
            (root / "scripts" / "ci" / "live_script.py").write_text("# x")
            (root / "tests").mkdir()
            # live entry excuses the script; dead entry is pruned, not honored
            fake = {
                "scripts/ci/live_script.py": "meta dispatcher",
                "scripts/ci/deleted_long_ago.py": "phantom entry",
            }
            with mock.patch.object(tpg, "ALLOWLIST", fake):
                live, pruned = tpg.effective_allowlist(root)
                self.assertIn("scripts/ci/live_script.py", live)
                self.assertIn("scripts/ci/deleted_long_ago.py", pruned)
                ok, missing = tpg.run_guard(root)
            self.assertTrue(ok, missing)
            self.assertNotIn("scripts/ci/live_script.py", missing)

    def test_non_py_allowlist_key_pruned(self):
        with tempfile.TemporaryDirectory() as td:
            root = self._minimal_root(td)
            (root / "tests").mkdir()
            fake = {"scripts/agents/config.json": "config, not code"}
            with mock.patch.object(tpg, "ALLOWLIST", fake):
                _live, pruned = tpg.effective_allowlist(root)
            self.assertEqual(pruned, ["scripts/agents/config.json"])

    def test_dynamic_coverage_via_stem_mention(self):
        with tempfile.TemporaryDirectory() as td:
            root = self._minimal_root(td)
            (root / "scripts" / "ci" / "brand_new_guard.py").write_text("# x")
            (root / "tests").mkdir()
            # No conventional tests/test_brand_new_guard.py — but another test
            # references the stem; dynamic discovery must count as coverage.
            (root / "tests" / "test_something_else.py").write_text(
                "from scripts.ci import brand_new_guard  # covered here\n"
            )
            ok, missing = tpg.run_guard(root)
            self.assertTrue(ok, missing)
            self.assertNotIn("scripts/ci/brand_new_guard.py", missing)

    def test_baseline_rows_for_deleted_scripts_pruned(self):
        with tempfile.TemporaryDirectory() as td:
            root = self._minimal_root(td)
            (root / "scripts" / "ci" / "kept_script.py").write_text("# x")
            ledger = root / "baseline.json"
            ledger.write_text(json.dumps({
                "scripts": [
                    "scripts/ci/dead_removed_script.py",  # file gone
                    "scripts/ci/kept_script.py",          # file exists
                ]
            }), encoding="utf-8")
            loaded = tpg.load_baseline(path=ledger, root=root)
            self.assertEqual(loaded, frozenset({"scripts/ci/kept_script.py"}))

    def test_find_test_reports_dynamic_evidence_file(self):
        with tempfile.TemporaryDirectory() as td:
            root = self._minimal_root(td)
            (root / "scripts" / "ci" / "evidence_target.py").write_text("# x")
            (root / "tests" / "nested").mkdir(parents=True)
            (root / "tests" / "nested" / "test_other.py").write_text(
                "# mentions evidence_target in prose\n"
            )
            hit = tpg.find_test(root, root / "scripts" / "ci" / "evidence_target.py")
            self.assertIsNotNone(hit)
            self.assertEqual(Path(hit).name, "test_other.py")


def test_inline_test_modules_are_not_mistaken_for_production_scripts(tmp_path):
    ci = tmp_path / 'scripts' / 'ci'
    ci.mkdir(parents=True)
    (ci / 'test_example.py').write_text('def test_example(): pass\n')
    (ci / 'real_script.py').write_text('pass\n')
    assert tpg.discover_scripts(tmp_path) == [ci / 'real_script.py']


if __name__ == "__main__":
    unittest.main()
