"""#2277-A5 — "not measured" কে "clean" ভাবা যাবে না।

এই টেস্টগুলো একটি *প্রমাণিত* False-green আটকায়: sentinel-এর frontend root
হার্ডকোডড `ROOT/"studio"` ছিল, অথচ এই রেপোতে `studio/` নেই (মাপা: `.tsx` = ০).
ফলে frontend scan সবসময় খালি হত, প্রতিটি mounted route "orphan-endpoint" হয়ে
**ফাঁপা baseline** (607/780) তৈরি করত, আর গেট কখনো লাল হত না।

তাই চুক্তি এখন:
  1. frontend উৎস না-পেলে = `not_measured` + exit 3 (1/0 নয়)
  2. not-measured অবস্থায় baseline লেখা **নিষিদ্ধ** (debt freeze)
  3. frontend থাকলে আগের মতোই measured, findings স্বাভাবিক
  4. sibling checkout (`FE_PARITY_ROOT`) দিলে crash নয়
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SENTINEL = ROOT / "scripts" / "ops" / "feature_parity_sentinel.py"
SPEC = importlib.util.spec_from_file_location("feature_parity_sentinel", SENTINEL)
sentinel = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sentinel)


def _run(env_extra: dict[str, str], extra_args: list[str] | None = None):
    env = {**os.environ, **env_extra}
    with tempfile.TemporaryDirectory() as td:
        report = Path(td) / "report.json"
        proc = subprocess.run(
            [sys.executable, str(SENTINEL), "--json", str(report), *(extra_args or [])],
            check=False,
            capture_output=True,
            text=True,
            env=env,
            cwd=str(ROOT),
            timeout=600,
        )
        data = json.loads(report.read_text(encoding="utf-8")) if report.exists() else None
    return proc, data


class NotMeasuredContract(unittest.TestCase):
    """frontend উৎস না-থাকলে সৎ উত্তর, সবুজ নয়।"""

    def test_absent_frontend_exits_not_measured(self):
        proc, data = _run({"FE_PARITY_ROOT": str(ROOT / "__no_such_frontend__")})
        self.assertEqual(proc.returncode, sentinel.EXIT_NOT_MEASURED, proc.stderr[-800:])
        self.assertIsNotNone(data)
        self.assertEqual(data["measurement"]["frontend"], "not_measured")
        self.assertEqual(data["measurement"]["frontend_files_scanned"], 0)

    def test_absent_frontend_says_so_loudly(self):
        proc, _ = _run({"FE_PARITY_ROOT": str(ROOT / "__no_such_frontend__")})
        self.assertIn("NOT MEASURED", proc.stderr)
        # Bengali comment: নীরব "সব ঠিক" নয় — কারণ ব্যাখ্যা করা আবশ্যক।
        self.assertIn("false green", proc.stderr)

    def test_unmeasured_is_never_zero_findings_clean(self):
        """মূল ফাঁদ: 0 findings আর not-measured এক নয়।

        আগে scan খালি হলে findings কমে গিয়ে "drift নেই" মনে হত।
        """
        proc, data = _run({"FE_PARITY_ROOT": str(ROOT / "__no_such_frontend__")})
        self.assertEqual(proc.returncode, sentinel.EXIT_NOT_MEASURED)
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(data["measurement"]["frontend"], "not_measured")

    def test_baseline_write_refused_when_unmeasured(self):
        """ফাঁপা debt baseline যেন আবার তৈরি না হয়।"""
        target = ROOT / "scripts" / "ops" / "__a5_should_not_exist.json"
        try:
            proc, _ = _run(
                {"FE_PARITY_ROOT": str(ROOT / "__no_such_frontend__")},
                ["--baseline", str(target), "--update-baseline"],
            )
            self.assertEqual(proc.returncode, sentinel.EXIT_NOT_MEASURED, proc.stderr[-800:])
            self.assertFalse(target.exists(), "not-measured scan must not write a baseline")
        finally:
            target.unlink(missing_ok=True)


class MeasuredContract(unittest.TestCase):
    """frontend থাকলে আচরণ আগের মতোই — নীরব regression নয়।"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        src = Path(cls.tmp.name) / "src"
        (src / "pages").mkdir(parents=True)
        (src / "pages" / "Health.tsx").write_text(
            'import { api } from "../api/client";\n'
            'export function Health() {\n'
            '  return null;\n'
            '}\n',
            encoding="utf-8",
        )
        cls.root = Path(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_present_frontend_is_measured(self):
        proc, data = _run({"FE_PARITY_ROOT": str(self.root)})
        self.assertEqual(data["measurement"]["frontend"], "measured")
        self.assertEqual(data["measurement"]["frontend_files_scanned"], 1)
        # Bengali comment: measured হলে exit code 3 হবে না — ব্যবহারকারীকে ভুল
        # "not measured" দেখানোও এক ধরনের মিথ্যা।
        self.assertNotEqual(proc.returncode, sentinel.EXIT_NOT_MEASURED)

    def test_sibling_checkout_does_not_crash(self):
        """FE_PARITY_ROOT ROOT-এর বাইরে হলে relative_to(ROOT) আগে ValueError দিত."""
        proc, data = _run({"FE_PARITY_ROOT": str(self.root)})
        self.assertNotIn("ValueError", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertIsNotNone(data)


class MeasurementSurfaced(unittest.TestCase):
    """রিপোর্ট নিজেই বলুক কী মাপা হয়েছে — গ্রাহক যেন অনুমান না করে।"""

    def test_report_carries_measurement_block(self):
        _, data = _run({"FE_PARITY_ROOT": str(ROOT / "__no_such_frontend__")})
        m = data["measurement"]
        for key in (
            "frontend",
            "frontend_root",
            "frontend_src",
            "frontend_files_scanned",
            "frontend_dependent_categories",
        ):
            self.assertIn(key, m)
        self.assertEqual(
            sorted(m["frontend_dependent_categories"]),
            sorted(
                [
                    "dead-nav-link",
                    "ghost-ui",
                    "missing-backend-route",
                    "orphan-endpoint",
                ]
            ),
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
