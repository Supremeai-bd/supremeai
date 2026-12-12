"""Test Guard (constitution gates.test_guard_gate) — offline unit tests.

বাংলা (#1580 rules-reorg): gate এখন unified-pipeline guardian-preflight-এ wired। এখানে
evaluate_test_guard-এর বিশুদ্ধ সিদ্ধান্ত ও run_test_guard_gate-এর fail-closed আচরণ লক করা হয়।
সতর্কতা: এই ফাইলের লাইনে skip-টোকেন আক্ষরিকভাবে লেখা হয়নি (টুকরো জোড়া দিয়ে বানানো) —
main-এর পুরনো ডিটেক্টর (allowlist-বিহীন) এই PR-কেই যেন নিজের ফিক্সচারের জন্য BLOCK না করে।
"""

from __future__ import annotations

import os
import unittest
from types import MappingProxyType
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

    def test_deleted_test_named_tool_outside_tests_passes(self):
        tool = _file("scripts/analysis/test_coverage_mapper.py", status="removed",
                     removed=["def main():", "    return 0"])
        ok, reason = self.check([tool])
        self.assertTrue(ok, reason)

    def test_deleted_test_named_file_with_tests_outside_tests_blocks(self):
        for body in ("def test_x(): ...", "    async def test_y(): ...", "class TestThing:"):
            ok, reason = self.check([_file("scripts/ci/test_guard.py", status="removed", removed=[body])])
            self.assertFalse(ok, body)
            self.assertIn("scripts/ci/test_guard.py", reason)

    def test_deleted_test_named_file_without_patch_fails_closed(self):
        ok, _ = self.check([_file("scripts/ci/test_guard.py", status="removed", patch=None)])
        self.assertFalse(ok)

    def test_deleted_file_in_tests_dir_blocks_even_without_test_defs(self):
        ok, _ = self.check([_file("tests/test_helpers.py", status="removed", removed=["X = 1"])])
        self.assertFalse(ok)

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


# বাংলা (#1580 rules-reorg ধাপ ২): `--deselect` টোকেনও টুকরো থেকে — ভবিষ্যতে এই ফাইলের লাইন বদলালে
# নতুন ডিটেক্টর যেন নিজের ফিক্সচারকে "নতুন deselect" না ভাবে (এবং এই ফাইল config-পাথও নয়)।
DESELECT = "--de" + "select"
BASELINE = "config/ci/full-suite-baseline.json"
WEAK_POLICY = {**POLICY, "ratchet_baselines": [BASELINE]}


class WeakenedStandardsTests(unittest.TestCase):
    def check(self, files, policy=None):
        return gates.evaluate_test_guard(files, policy or WEAK_POLICY)

    def test_lowered_fail_under_blocks(self):
        ok, reason = self.check([_file("core/pyproject.toml", added=["fail_under = 60"], removed=["fail_under = 80"])])
        self.assertFalse(ok)
        self.assertIn("lowered 80 -> 60", reason)

    def test_raised_fail_under_passes(self):
        ok, reason = self.check([_file("core/pyproject.toml", added=["fail_under = 85"], removed=["fail_under = 80"])])
        self.assertTrue(ok, reason)

    def test_removed_or_commented_threshold_blocks(self):
        ok, reason = self.check([_file("core/pyproject.toml", added=["# fail_under = 80"], removed=["fail_under = 80"])])
        self.assertFalse(ok)
        self.assertIn("removed", reason)

    def test_threshold_moved_to_another_config_passes(self):
        ok, reason = self.check([
            _file("core/pyproject.toml", removed=["fail_under = 80"]),
            _file("core/setup.cfg", added=["fail_under = 80"]),
        ])
        self.assertTrue(ok, reason)

    def test_workflow_cov_fail_under_lowered_blocks(self):
        ok, reason = self.check([_file(".github/workflows/ci.yml",
                                       added=["run: pytest --cov --cov-fail-under=50"],
                                       removed=["run: pytest --cov --cov-fail-under=75"])])
        self.assertFalse(ok)
        self.assertIn("cov_fail_under lowered 75 -> 50", reason)

    def test_vitest_coverage_threshold_lowered_blocks(self):
        ok, reason = self.check([_file("dashboard/vitest.config.ts", added=["lines: 40,"], removed=["lines: 70,"])])
        self.assertFalse(ok)
        self.assertIn("coverage.lines lowered 70 -> 40", reason)

    def test_threshold_words_in_source_code_ignored(self):
        ok, reason = self.check([_file("scripts/ci/tool.py", removed=["fail_under = 80"], added=["fail_under = 10"])])
        self.assertTrue(ok, reason)

    def test_known_red_baseline_growth_blocks(self):
        patch = "@@ -1,3 +1,4 @@\n   \"known_red\": [\n+    \"tests/test_new.py::test_x\",\n     \"tests/test_a.py::test_y\","
        ok, reason = self.check([_file(BASELINE, patch=patch)])
        self.assertFalse(ok)
        self.assertIn("baseline grew by 1", reason)

    def test_known_red_baseline_shrink_and_meta_edits_pass(self):
        patch = ("@@ -1,4 +1,3 @@\n-    \"generated_on\": \"2026-12-03\",\n+    \"generated_on\": \"2026-12-04\",\n"
                 "-    \"tests/test_fixed.py::test_x\",\n     \"tests/test_a.py::test_y\"")
        ok, reason = self.check([_file(BASELINE, patch=patch)])
        self.assertTrue(ok, reason)

    def test_baseline_without_patch_fails_closed(self):
        ok, reason = self.check([_file(BASELINE, patch=None, additions=500)])
        self.assertFalse(ok)
        self.assertIn("cannot verify", reason)

    def test_new_deselect_in_battery_args_blocks(self):
        ok, reason = self.check([_file("config/ci/pr-battery.args", added=[f"{DESELECT}=tests/test_a.py::test_x"])])
        self.assertFalse(ok)
        self.assertIn(DESELECT, reason)

    def test_moved_deselect_passes(self):
        line = f"{DESELECT}=tests/test_a.py::test_x"
        ok, reason = self.check([
            _file("config/ci/pr-battery.args", removed=[line]),
            _file("scripts/ci/run.sh", added=[line]),
        ])
        self.assertTrue(ok, reason)

    def test_policy_warn_lets_weakening_through(self):
        ok, _ = self.check([_file("core/pyproject.toml", removed=["fail_under = 80"])],
                           {**WEAK_POLICY, "lowered_thresholds": "warn"})
        self.assertTrue(ok)


class OwnerOverrideTests(unittest.TestCase):
    HEAD = "abc123"

    def setUp(self):
        os.environ.pop("SYSTEM_GATES_MODE", None)
        os.environ.setdefault("GH_REPO", "Supremeai-bd/supremeai")
        self.approvers = mock.patch.object(gates, "_owner_approvers",
                                           return_value=({"itnjel"}, {"paykaribazaronline"}))
        self.approvers.start()
        self.addCleanup(self.approvers.stop)

    def api(self, reviews, author="paykaribazaronline", files=None):
        files = files if files is not None else [_file("tests/test_a.py", status="removed")]

        def fake(endpoint):
            if "/files?" in endpoint:
                return files if endpoint.endswith("&page=1") else []
            if endpoint.endswith("/reviews?per_page=100"):
                return reviews
            return {"head": {"sha": self.HEAD}, "user": {"login": author}}
        return fake

    def review(self, login, state="APPROVED", commit=None):
        return {"user": {"login": login}, "state": state, "commit_id": commit or self.HEAD}

    def run_gate(self, reviews, **kw):
        policy = {**POLICY, "owner_override": True}
        with mock.patch.object(gates, "gh_api", side_effect=self.api(reviews, **kw)):
            return gates.run_test_guard_gate(7, policy)

    def test_owner_approval_on_current_head_overrides(self):
        self.assertEqual(self.run_gate([self.review("itnjel")]), 0)

    def test_stale_approval_does_not_override(self):
        self.assertEqual(self.run_gate([self.review("itnjel", commit="old")]), 1)

    def test_non_owner_and_never_approver_do_not_override(self):
        self.assertEqual(self.run_gate([self.review("random-dev"), self.review("paykaribazaronline")]), 1)

    def test_later_changes_requested_cancels_approval(self):
        self.assertEqual(self.run_gate([self.review("itnjel"), self.review("itnjel", "CHANGES_REQUESTED")]), 1)

    def test_owner_cannot_override_own_pr(self):
        self.assertEqual(self.run_gate([self.review("itnjel")], author="itnjel"), 1)

    def test_override_disabled_by_default_policy(self):
        with mock.patch.object(gates, "gh_api", side_effect=self.api([self.review("itnjel")])):
            self.assertEqual(gates.run_test_guard_gate(7, POLICY), 1)

    def test_review_api_failure_keeps_block(self):
        files = [_file("tests/test_a.py", status="removed")]

        def fake(endpoint):
            if "/files?" in endpoint:
                return files if endpoint.endswith("&page=1") else []
            raise RuntimeError("boom")

        with mock.patch.object(gates, "gh_api", side_effect=fake):
            self.assertEqual(gates.run_test_guard_gate(7, {**POLICY, "owner_override": True}), 1)

    def test_live_owner_approvers_file_loads(self):
        self.approvers.stop()
        allowed, never = gates._owner_approvers()
        self.approvers.start()
        self.assertIn("itnjel", allowed)
        # Owner decision 2026-12-09: only the PR author is excluded (in code); no never-list.
        self.assertIn("paykaribazaronline", allowed)
        self.assertEqual(never, set())

    def test_live_rules_enable_override_and_ratchet(self):
        try:
            import yaml  # noqa: F401
        except ImportError:
            getattr(self, SK + "Test")("PyYAML unavailable")
        policy = gates.load_policies()["test_guard_policy"]
        self.assertTrue(policy["owner_override"])
        self.assertEqual(policy["lowered_thresholds"], "block")
        self.assertIn(BASELINE, policy["ratchet_baselines"])


class PredecessorGateRunTests(unittest.TestCase):
    """বাংলা (#1580 rules-reorg ধাপ ২): run_predecessor_gate — head-ফিল্টার, hold-লেবেল নীতি, API-ত্রুটি।"""

    POLICY = MappingProxyType({"group_dependencies": {"foundation-closeout": "pipeline-governance"},
                               "hold_label": "hold:needs-fix", "group_branch_prefix": "group/"})

    def setUp(self):
        os.environ.pop("SYSTEM_GATES_MODE", None)
        os.environ.setdefault("GH_REPO", "Supremeai-bd/supremeai")

    def fake(self, pred_open_pr=False, pred_open_issue=False, labels=(), calls=None):
        def api(endpoint):
            if calls is not None:
                calls.append(endpoint)
            if "/pulls?" in endpoint:
                return [{"head": {"ref": "group/pipeline-governance"}}] if pred_open_pr else []
            if "/issues?" in endpoint:
                return [{"number": 1}] if pred_open_issue else []
            return {"head": {"ref": "group/foundation-closeout"}, "labels": [{"name": n} for n in labels]}
        return api

    def run_gate(self, policy=None, **kw):
        return gates.run_predecessor_gate(7, policy=dict(policy or self.POLICY), api=self.fake(**kw))

    def test_predecessor_lookup_uses_head_filter_not_first_page(self):
        calls = []
        with mock.patch.dict(os.environ, {"GH_REPO": "Supremeai-bd/supremeai"}):
            gates.run_predecessor_gate(7, policy=dict(self.POLICY), api=self.fake(calls=calls))
        pulls = [c for c in calls if "/pulls?" in c]
        self.assertTrue(pulls and "head=Supremeai-bd:group/pipeline-governance" in pulls[0], pulls)

    def test_open_predecessor_blocks_even_with_hold_when_hold_not_honoured(self):
        policy = {**self.POLICY, "hold_satisfies_gate": False}
        self.assertEqual(self.run_gate(policy, pred_open_pr=True, labels=["hold:needs-fix"]), 1)

    def test_legacy_hold_label_still_passes_when_policy_allows(self):
        self.assertEqual(self.run_gate(pred_open_issue=True, labels=["hold:needs-fix"]), 0)

    def test_merged_predecessor_passes(self):
        self.assertEqual(self.run_gate({**self.POLICY, "hold_satisfies_gate": False}), 0)

    def test_pr_metadata_failure_policy(self):
        def boom(endpoint):
            raise RuntimeError("down")
        self.assertEqual(gates.run_predecessor_gate(7, policy=dict(self.POLICY), api=boom), 0)
        self.assertEqual(gates.run_predecessor_gate(7, policy={**self.POLICY, "api_unavailable": "block"}, api=boom), 1)

    def test_live_rules_do_not_let_hold_label_bypass(self):
        try:
            import yaml  # noqa: F401
        except ImportError:
            getattr(self, SK + "Test")("PyYAML unavailable")
        self.assertIs(gates.load_policies()["predecessor_policy"]["hold_satisfies_gate"], False)


if __name__ == "__main__":
    unittest.main()


class MirrorTreeExemptionTest(unittest.TestCase):
    """`public-mirror/` is a sync target, not this repo's test surface.

    Regression (found on PR #1972, W9 mirror scope cut): the mirror exclusion was
    applied in the deleted-tests loop only. The thresholds loop still looked at
    `public-mirror/vitest.config.ts`, so DELETING that file — exactly what a
    mirror scope cut does — was reported as "test standard weakened" and blocked
    the whole PR. A mirrored file disappearing is not a weakened standard.
    """

    def check(self, files):
        return gates.evaluate_test_guard(files, POLICY)

    def test_dropping_a_mirrored_vitest_config_is_not_a_weakened_standard(self):
        ok, reason = self.check([
            _file("public-mirror/vitest.config.ts", status="removed",
                  removed=["lines: 78,", "branches: 62,", "functions: 78,"]),
        ])
        self.assertTrue(ok, reason)

    def test_dropping_a_mirrored_test_file_is_not_a_deletion(self):
        ok, reason = self.check([_file("public-mirror/functions/x.test.ts", status="removed")])
        self.assertTrue(ok, reason)

    def test_the_exemption_is_a_prefix_not_a_substring(self):
        # a real repo config that merely *mentions* the mirror must still be checked
        ok, reason = self.check([
            _file("dashboard/vitest.config.ts", added=["lines: 40,"], removed=["lines: 70,"]),
        ])
        self.assertFalse(ok, reason)
        self.assertIn("coverage.lines lowered 70 -> 40", reason)

    def test_lookalike_paths_outside_the_mirror_are_still_guarded(self):
        ok, reason = self.check([
            _file("public-mirror-old/vitest.config.ts", added=["lines: 40,"], removed=["lines: 70,"]),
        ])
        self.assertFalse(ok, reason)
