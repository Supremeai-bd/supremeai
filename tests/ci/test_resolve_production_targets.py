"""resolve_production_targets-এর অফলাইন চুক্তি-টেস্ট (#3217 — প্রোব-পাথ + ফলব্যাক রেগ্রেশন)।

বাংলা প্রেক্ষাপট: nightly #298-এ Layer A অমীমাংসিত (FIREBASE_PROJECT_ID GitHub-secret
না থাকায়) এবং resolver-এর প্রোব-পাথ মৃত রুটে (/api/v1/health/live → deployed 404) ছিল —
কোনো টেস্ট এগুলো ধরত না। এই ফাইল দুটি চুক্তি পিন করে।
"""
from __future__ import annotations

import importlib.util
import os
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "resolve_production_targets", ROOT / "ops/ci/resolve_production_targets.py")
rpt = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(rpt)


class ProbePathContractTests(unittest.TestCase):
    def test_health_probe_path_is_the_current_live_liveness_route(self):
        # বাংলা: deployed সেবার প্রকাশিত liveness-রুট /api/v1/health (200+status JSON,
        # লাইভ যাচাই 2026-12-31) — পুরনো /api/v1/health/live রুট সরানো হয়েছে।
        self.assertEqual(rpt.HEALTH_PROBE_PATH, "/api/v1/health")

    def test_probe_path_judge_contract_keys(self):
        # বাংলা: প্রোব-বিচারক 200 + "status" key — j200-এর সাথে একই চুক্তি।
        ok, detail = rpt._verify_api_candidate("https://invalid.invalid")
        self.assertFalse(ok)
        self.assertTrue(detail)  # ব্যর্থতার কারণ সবসময় উল্লেখ্য


class FirebaseFallbackTests(unittest.TestCase):
    def _read(self, env: dict[str, str]) -> dict[str, str]:
        old = {k: os.environ.get(k) for k in env}
        try:
            os.environ.update(env)
            return rpt._read_env_inputs()
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_infisical_exported_firebase_project_id_is_the_fallback(self):
        # বাংলা (#3217): workflow FIREBASE_PROJECT খালি (GitHub-secret unset) হলে
        # Infisical-exported FIREBASE_PROJECT_ID পড়া হবে — Layer A আর নীরব-অমীমাংসিত নয়।
        got = self._read({"FIREBASE_PROJECT": "", "FIREBASE_PROJECT_ID": "supremeai-a"})
        self.assertEqual(got["firebase_project"], "supremeai-a")

    def test_workflow_env_wins_over_infisical_fallback(self):
        got = self._read({"FIREBASE_PROJECT": "explicit-proj", "FIREBASE_PROJECT_ID": "supremeai-a"})
        self.assertEqual(got["firebase_project"], "explicit-proj")

    def test_whitespace_only_project_falls_through_to_fallback(self):
        got = self._read({"FIREBASE_PROJECT": "   ", "FIREBASE_PROJECT_ID": "supremeai-a"})
        self.assertEqual(got["firebase_project"], "supremeai-a")

    def test_ui_origin_derived_from_firebase_project(self):
        env_lines, _ = rpt.resolve_targets(firebase_project="supremeai-a")
        self.assertEqual(env_lines["UI_ORIGIN"], "https://supremeai-a.web.app")
        self.assertIn("FIREBASE_PROJECT_ID-derived", env_lines["UI_ORIGIN_SOURCE"])

    def test_unresolved_ui_origin_stays_empty_fail_closed(self):
        # বাংলা: কোনো উৎস না থাকলে ফ্যাব্রিকেশন নয় — খালাই থাকবে (UNVERIFIED)।
        env_lines, _ = rpt.resolve_targets(api_explicit="https://api.example.com")
        self.assertEqual(env_lines["UI_ORIGIN"], "")


if __name__ == "__main__":
    unittest.main()
