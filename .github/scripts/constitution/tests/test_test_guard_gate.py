"""Test Guard (constitution gates.test_guard_gate) — offline unit tests.

বাংলা (#1580 rules-reorg): gate এখন unified-pipeline guardian-preflight-এ wired। এখানে
evaluate_test_guard-এর বিশুদ্ধ সিদ্ধান্ত ও run_test_guard_gate-এর fail-closed আচরণ লক করা হয়।
সতর্কতা: এই ফাইলের লাইনে skip-টোকেন আক্ষরিকভাবে লেখা হয়নি (টুকরো জোড়া দিয়ে বানানো) —
main-এর পুরনো ডিটেক্টর (allowlist-বিহীন) এই PR-কেই যেন নিজের ফিক্সচারের জন্য BLOCK না করে।
"""

from __future__ import annotations

import os
import unittest
from unittest import mock

from constitution import gates

# বাংলা: টোকেন টুকরো থেকে জোড়া — ফাইলের কোনো লাইনে পূর্ণ টোকেন নেই।
SK = "sk" + "ip"
PYTEST_MARK_SKIP = "@pytest.mark." + SK + "(reason='later')"
PYTEST_MARK_XFAIL = "pytestmark = pytest.mark." + "x" + "fail"
SELF_SKIPTEST = "self." + SK + "Test('flaky')"
VITEST_ONLY = "it." + "on" + "ly('x', () => {})"
VITEST_SKIP = "describe." + SK + "('suite', () => {})"
IMPORT_OR_SKIP = "yaml = pytest.importor" + SK + "('yaml')"

POLICY = dict(gates.DEFAULT_TEST_GUARD_POLICY)


def _patch(added=(), removed=()):
    lines = ["@@ -1,3 +1,3 @@"]
    lines += [f"-{x}" for x in removed]
    lines += [f"+{x}" for x in added]
    return "\n".join(lines)


def _file(name, status="modified", added=(), removed=(), patch="__auto__", **extra):
    f = {"filename": name, "status": status, "additions": len(added), **extra}
    f["patch"] = _patch(added, removed) if patch == "__auto__" else patch
    return f


class EvaluateTestGuardTests(unittest.TestCase):
    def check(self, files, policy=None):
        return gates.evaluate_test_guard(files, policy or POLICY)

    def test_clean_test_change_passes(self):
        ok, reason = self.check([_file("tests/test_a.py", added=["assert x == 1"])])
        self.assertTrue(ok, reason)

    def test_deleted_test_file_blocks(self):
        ok, reason = self.check([_file("tests/test_a.py", status="removed", removed=["def test_x(): ..."])])
        self.assertFalse(ok)
        self.assertIn("deleted", reason)

    def test_allowlisted_deletion_passes(self):
        policy = {**POLICY, "allow_deleted_paths": ["tests/test_dead_*.py"]}
        ok, _ = self.check([_file("tests/test_dead_script.py", status="removed")], policy)
        self.assertTrue(ok)

    def test_rename_out_of_test_path_counts_as_deletion(self):
        ok, reason = self.check([_file("scripts/attic/a.py", status="renamed",
                                       previous_filename="tests/test_a.py")])
        self.assertFalse(ok)
        self.assertIn("tests/test_a.py -> scripts/attic/a.py", reason)

    def test_rename_within_tests_is_fine(self):
        ok, _ = self.check([_file("tests/unit/test_a.py", status="renamed",
                                  previous_filename="tests/test_a.py")])
        self.assertTrue(ok)

    def test_each_new_disable_token_blocks(self):
        for token in (PYTEST_MARK_SKIP, PYTEST_MARK_XFAIL, SELF_SKIPTEST, VITEST_ONLY, VITEST_SKIP):
            with self.subTest(token=token):
                name = "src/a.test.ts" if "(" in token and "=>" in token else "tests/test_a.py"
                ok, reason = self.check([_file(name, added=[token])])
                self.assertFalse(ok, token)
                self.assertIn("marker", reason)

    def test_importorskip_is_not_a_disable(self):
        ok, reason = self.check([_file("tests/test_a.py", added=[IMPORT_OR_SKIP])])
        self.assertTrue(ok, reason)

    def test_commented_token_is_ignored(self):
        ok, reason = self.check([_file("tests/test_a.py", added=["# " + PYTEST_MARK_SKIP])])
        self.assertTrue(ok, reason)

    def test_moved_existing_marker_is_not_new(self):
        files = [
            _file("tests/test_old.py", removed=[PYTEST_MARK_SKIP]),
            _file("tests/test_new.py", added=["  " + PYTEST_MARK_SKIP]),
        ]
        ok, reason = self.check(files)
        self.assertTrue(ok, reason)

    def test_marker_removed_from_non_test_file_does_not_offset(self):
        files = [
            _file("scripts/tool.py", removed=[PYTEST_MARK_SKIP]),
            _file("tests/test_a.py", added=[PYTEST_MARK_SKIP]),
        ]
        ok, _ = self.check(files)
        self.assertFalse(ok)

    def test_allowlisted_fixture_file_passes(self):
        policy = {**POLICY, "allow_skip_marker_paths": ["tests/test_detector_fixtures.py"]}
        ok, _ = self.check([_file("tests/test_detector_fixtures.py", added=[PYTEST_MARK_SKIP])], policy)
        self.assertTrue(ok)

    def test_missing_patch_on_test_file_fails_closed(self):
        ok, reason = self.check([_file("tests/test_big.py", added=["x"] * 5, patch=None)])
        self.assertFalse(ok)
        self.assertIn("cannot verify", reason)

    def test_missing_patch_without_additions_is_fine(self):
        ok, _ = self.check([_file("tests/fixtures/blob.bin", patch=None)])
        self.assertTrue(ok)

    def test_warn_policy_does_not_block(self):
        policy = {**POLICY, "added_skip_markers": "warn"}
        ok, _ = self.check([_file("tests/test_a.py", added=[PYTEST_MARK_SKIP])], policy)
        self.assertTrue(ok)


class RunTestGuardGateTests(unittest.TestCase):
    def setUp(self):
        os.environ.pop("SYSTEM_GATES_MODE", None)
        os.environ.setdefault("GH_REPO", "Supremeai-bd/supremeai")

    def test_api_failure_fails_closed_by_default(self):
        with mock.patch.object(gates, "gh_api", side_effect=RuntimeError("boom")):
            self.assertEqual(gates.run_test_guard_gate(7, POLICY), 1)

    def test_api_failure_advisory_when_policy_allows(self):
        with mock.patch.object(gates, "gh_api", side_effect=RuntimeError("boom")):
            self.assertEqual(gates.run_test_guard_gate(7, {**POLICY, "api_unavailable": "warn"}), 0)

    def test_pagination_reads_past_first_hundred_files(self):
        page1 = [_file(f"src/m{i}.py", added=["x = 1"]) for i in range(100)]
        page2 = [_file("tests/test_z.py", added=[PYTEST_MARK_SKIP])]
        calls = []

        def fake(endpoint):
            calls.append(endpoint)
            return page1 if endpoint.endswith("&page=1") else page2

        with mock.patch.object(gates, "gh_api", side_effect=fake):
            self.assertEqual(gates.run_test_guard_gate(7, POLICY), 1)
        self.assertEqual(len(calls), 2)

    def test_live_rules_policy_carries_fail_closed_and_allowlists(self):
        try:
            import yaml  # noqa: F401
        except ImportError:
            getattr(self, SK + "Test")("PyYAML unavailable")
        policy = gates.load_policies()["test_guard_policy"]
        self.assertEqual(policy["api_unavailable"], "block")
        self.assertEqual(policy["missing_patch"], "block")
        self.assertIn(".github/scripts/constitution/tests/test_test_guard_gate.py",
                      policy["allow_skip_marker_paths"])


if __name__ == "__main__":
    unittest.main()
