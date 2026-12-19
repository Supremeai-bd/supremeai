#!/usr/bin/env python3
"""tests/test_telemetry_attr_guard.py — contract tests for scripts/ci/telemetry_attr_guard.py.

The span-attribute census guard (issue #1012, AC5) AST-scans production
call-sites (core/ + gateway/), collects span-attribute keys and requires every
key to be classified keep/drop in config/ci/telemetry_attribute_policy.json —
plus wiring checks against core/observability/attr_policy.py and an exact
genai SSOT cross-check against genai_attrs.GENAI_ATTR_MAP.

Flagged missing-coverage by the test parity guard's fail-closed sweep
(#2265 nightly reds) — this file closes that debt. Pins:

  - self-test: the guard's own hermetic negative-proof suite exits 0
    (positive fixture green; undeclared-key / keep-drift / drop-drift /
    genai-drift all caught red);
  - live tree: run_check(REPO_ROOT) is green — the census, wiring and SSOT
    hold on the real tree (regression = the nightly ratchet goes red);
  - main(): --self-test and --check route with their exit codes propagated;
    unknown flags exit 2 (argparse usage error).

Fully offline, stdlib-only, dual mode (unittest + pytest).
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts" / "ci"))

import telemetry_attr_guard as tag

REPO_ROOT = Path(__file__).resolve().parent.parent
POLICY = REPO_ROOT / "config" / "ci" / "telemetry_attribute_policy.json"


class TestSelfTestHermetic(unittest.TestCase):
    def test_self_test_passes(self):
        # বাংলা: গার্ডের নিজস্ব নিশ্চিত-নেতিমক প্রমাণ — positive সবুজ, ৪টি ভাঙা কেস লাল।
        self.assertEqual(tag.run_self_test(), 0)


class TestLiveTreeGreen(unittest.TestCase):
    def test_run_check_on_real_repo_passes(self):
        # বাংলা: প্রকৃত ট্রি-তে census + wiring + genai SSOT সবুজ — রিগ্রেশন হলে লাল।
        self.assertEqual(tag.run_check(REPO_ROOT), 0)

    def test_policy_json_exists_and_is_structured(self):
        self.assertTrue(POLICY.is_file(), f"policy JSON missing: {POLICY}")
        data = json.loads(POLICY.read_text(encoding="utf-8"))
        self.assertIn("keys", data)
        for key, spec in data["keys"].items():
            self.assertIn(spec.get("class"), {"keep", "drop"}, f"{key}: bad class {spec.get('class')!r}")
        self.assertIn("genai_allowlist", data)
        self.assertTrue(isinstance(data["genai_allowlist"], list))


class TestMainRouting(unittest.TestCase):
    def test_main_self_test_route(self):
        self.assertEqual(tag.main(["--self-test"]), 0)

    def test_main_check_route_on_real_repo(self):
        self.assertEqual(tag.main(["--check"]), 0)

    def test_main_unknown_flag_exits_2(self):
        with self.assertRaises(SystemExit) as ctx:
            tag.main(["--no-such-mode"])
        self.assertEqual(ctx.exception.code, 2)

    def test_main_requires_a_mode(self):
        with self.assertRaises(SystemExit) as ctx:
            tag.main([])
        self.assertEqual(ctx.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
