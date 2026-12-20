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
from unittest.mock import patch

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


class PublicBackendSurface(unittest.TestCase):
    """Cross-repo UI calls must be checked against reachable API implementations."""

    def test_router_mount_aliases_and_nested_includes_are_normalized(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            parent = root / "core" / "api" / "routes" / "live_preview.py"
            parent.parent.mkdir(parents=True)
            parent.write_text(
                "from core.api.routes import preview_public as public_routes\n"
                "router.include_router(public_routes.router)\n",
                encoding="utf-8",
            )

            mounts = sentinel.parse_nested_router_mounts([parent])

        self.assertEqual(
            mounts,
            [("api.routes.live_preview", "api.routes.preview_public")],
        )
        self.assertEqual(
            sentinel._canonical_router_module("core.api.routes.health_routes.router"),
            "api.routes.health_routes",
        )

    def test_build_findings_does_not_flag_real_core_mount_topologies(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            parent = root / "core" / "api" / "routes" / "live_preview.py"
            parent.parent.mkdir(parents=True)
            parent.write_text(
                "from core.api.routes import preview_public as public_routes\n"
                "router.include_router(public_routes.router)\n",
                encoding="utf-8",
            )
            routes = {
                module: [{"method": "GET", "path": "/probe", "line": 1}]
                for module in (
                    "api.routes.health_routes",
                    "api.routes.preview_public",
                    "ecosystem.standalone_auth",
                    "orchestration.periodic_task_scheduler",
                )
            }
            mounts = [
                {"module": "core.api.routes.health_routes.router", "prefix": "/health"},
                {"module": "api.routes.live_preview.router", "prefix": ""},
                {"module": "ecosystem.standalone_auth.router", "prefix": ""},
            ]
            with (
                patch.object(sentinel, "parse_all_routers_registry", return_value={
                    "orchestration.periodic_task_scheduler": ""
                }),
                patch.object(sentinel, "py_files", return_value=[parent]),
            ):
                findings, _ = sentinel.build_findings(
                    routes, {}, mounts, [], [], [], [], []
                )

        self.assertFalse(
            [finding for finding in findings if finding["category"] == "unmounted-router"]
        )

    def test_public_routes_require_reachable_mount_and_cover_pages_functions(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            api = root / "src" / "api"
            (api / "routes").mkdir(parents=True)
            (api / "app.ts").write_text(
                "import { createItems } from './routes/items';\n"
                "const app = createItems();\n",
                encoding="utf-8",
            )
            (api / "routes" / "items.ts").write_text(
                "export const createItems = () => {\n"
                "  app.on('GET', '/api/admin/items/:itemId', handler);\n"
                "  return createRelayProxyRoutes(deps, ['/api/admin/mcp-models', '/api/admin/mcp-models/*']);\n"
                "};\n",
                encoding="utf-8",
            )
            (api / "routes" / "orphan.ts").write_text(
                "app.get('/api/not-mounted', handler);\n", encoding="utf-8"
            )
            pages = root / "functions" / "api" / "v1" / "users"
            pages.mkdir(parents=True)
            (pages / "[id].ts").write_text("export const onRequest = () => {};\n", encoding="utf-8")

            routes = sentinel.scan_public_backend_routes(root)
            paths = {route["norm"] for route in routes}

        self.assertIn("/api/admin/items/{}", paths)
        self.assertIn("/api/admin/mcp-models", paths)
        self.assertIn("/api/admin/mcp-models/*", paths)
        self.assertIn("/api/v1/users/{}", paths)
        self.assertNotIn("/api/not-mounted", paths)

    def test_frontend_tests_are_not_live_routes_or_consumers(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src"
            src.mkdir()
            (src / "Page.tsx").write_text(
                "apiClient.get('/api/live/route');\n", encoding="utf-8"
            )
            (src / "Page.test.tsx").write_text(
                "apiClient.get('/api/test/fixture');\n", encoding="utf-8"
            )
            with patch.object(sentinel, "FE_SRC", src):
                files = sentinel.fe_files()
                calls, nav, _, _ = sentinel.scan_frontend(files)

        self.assertEqual([call["norm"] for call in calls], ["/api/live/route"])
        self.assertEqual(nav, [])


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
