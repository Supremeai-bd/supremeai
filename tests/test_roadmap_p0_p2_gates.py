"""Roadmap P0-P2 gates (2026-12-27): render registry, ownership, graph
refresh, uptime monitor, coverage baseline, brain benchmark.

Unit + subprocess + real-repo checks. Run:
  PYTHONPATH=apps:apps/core python3 -m unittest discover -s tests \
      -p 'test_roadmap_p0_p2_gates.py'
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
OPS_CI = ROOT / "ops" / "ci"


def _load(name: str):
    path = OPS_CI / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run(script: str, *args: str, timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(OPS_CI / script), *args],
        cwd=str(ROOT), capture_output=True, text=True, timeout=timeout, check=False,
    )


class RenderRegistryTest(unittest.TestCase):
    def test_real_registry_is_consistent(self):
        mod = _load("render_registry_check")
        self.assertEqual(mod.check(), [])

    def test_cloudflare_watch_path_points_at_real_worker(self):
        import yaml

        doc = yaml.safe_load(
            (ROOT / "config" / "service_registry.yaml").read_text(encoding="utf-8"))
        watch = doc["services"]["cloudflare"]["watch_paths"]
        self.assertEqual(watch, ["apps/browser/cloudflare-worker/**"])
        self.assertTrue((ROOT / "apps/browser/cloudflare-worker").is_dir())

    def test_firebase_marked_retired(self):
        import yaml

        doc = yaml.safe_load(
            (ROOT / "config" / "service_registry.yaml").read_text(encoding="utf-8"))
        self.assertEqual(doc["services"]["firebase"].get("status"), "retired")
        self.assertTrue(doc["services"]["firebase"].get("retired_evidence"))

    def test_evaluate_catches_duplicate_id_env(self):
        mod = _load("render_registry_check")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "render.yaml").write_text("services: []\n")
            registry = {"services": {
                "a": {"render_name": "svc-a", "deploy_key": "a",
                      "canonical_service_id_env": "RENDER_A_SERVICE_ID",
                      "health_path": "/health",
                      "production_url": "https://a.example.com"},
                "b": {"render_name": "svc-b", "deploy_key": "b",
                      "canonical_service_id_env": "RENDER_A_SERVICE_ID",
                      "health_path": "/health",
                      "production_url": "https://b.example.com"},
            }}
            violations = mod.evaluate(registry, set(), root)
            self.assertTrue(any("shared with" in v for v in violations), violations)

    def test_subprocess_self_test(self):
        proc = _run("render_registry_check.py", "--self-test")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


class OwnershipTest(unittest.TestCase):
    def test_real_codeowners_is_consistent(self):
        mod = _load("ownership_check")
        self.assertEqual(mod.check(), [])

    def test_stale_pattern_caught(self):
        mod = _load("ownership_check")
        violations = mod.evaluate(
            [("ops/ci/does_not_exist_gate.py", ["@owner"])],
            ["ops/ci/example_gate.py"])
        self.assertTrue(any("no tracked file" in v for v in violations))

    def test_subprocess_self_test(self):
        proc = _run("ownership_check.py", "--self-test")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


class GraphRefreshTest(unittest.TestCase):
    def test_validate_graph_schema(self):
        mod = _load("graph_refresh")
        with tempfile.TemporaryDirectory() as td:
            good = Path(td) / "graph.json"
            good.write_text(json.dumps({
                "metadata": {"nodesCount": 2, "edgesCount": 1},
                "nodes": [{"id": "a"}, {"id": "b"}],
                "edges": [{"source": "a", "target": "b"}],
            }), encoding="utf-8")
            self.assertEqual(mod.validate_graph(good), [])

            bad = Path(td) / "bad.json"
            bad.write_text(json.dumps({
                "metadata": {"nodesCount": 99}, "nodes": [], "edges": []}),
                encoding="utf-8")
            violations = mod.validate_graph(bad)
            self.assertTrue(violations)

    def test_subprocess_self_test(self):
        proc = _run("graph_refresh.py", "--self-test", timeout=300)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


class UptimeMonitorTest(unittest.TestCase):
    def test_registry_selection_covers_checklist_services(self):
        mod = _load("uptime_monitor")
        selected = mod.monitored_services(mod._load_registry())
        keys = {s["key"] for s in selected}
        for expected in ("mcp_blue", "api_blue", "worker_blue",
                         "worker_green", "brain", "browser"):
            self.assertIn(expected, keys)
        for row in selected:
            self.assertTrue(row["url"].startswith("https://"), row)

    def test_probe_verdicts_with_fake_transport(self):
        mod = _load("uptime_monitor")
        services = [
            {"key": "mcp_blue", "url": "https://up/health"},
            {"key": "brain", "url": "https://down/health"},
        ]
        fake = {"https://up/health": (200, ""), "https://down/health": (503, "HTTP 503")}
        rows = mod.probe(services, fetch_fn=lambda u, t: fake[u], timeout=1)
        self.assertEqual([r["verdict"] for r in rows], ["UP", "DOWN"])

    def test_subprocess_self_test(self):
        proc = _run("uptime_monitor.py", "--self-test", timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


class CoverageBaselineTest(unittest.TestCase):
    def test_evaluate_tolerance_and_regression(self):
        mod = _load("coverage_baseline")
        base = {"a.py": 90.0}
        self.assertEqual(mod.evaluate({"a.py": 89.0}, base, 2.0), [])
        self.assertTrue(mod.evaluate({"a.py": 80.0}, base, 2.0))
        self.assertTrue(mod.evaluate({"a.py": 90.0, "b.py": 1.0}, base, 2.0))

    def test_baseline_file_pins_critical_modules(self):
        mod = _load("coverage_baseline")
        doc = json.loads(mod.BASELINE_PATH.read_text(encoding="utf-8"))
        self.assertEqual(set(doc["modules"]), set(mod.CRITICAL_MODULES))
        for pct in doc["modules"].values():
            self.assertTrue(0 < pct <= 100, pct)

    def test_subprocess_self_test(self):
        proc = _run("coverage_baseline.py", "--self-test", timeout=180)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


class BrainBenchmarkTest(unittest.TestCase):
    def test_rates_from_report_shapes(self):
        mod = _load("brain_benchmark")
        rates = mod.rates_from_report({
            "total": 4, "passed": 3,
            "by_category": {"a": {"passed": 1, "total": 2}, "b": "2/2"}})
        self.assertEqual(rates["overall_pct"], 75.0)
        self.assertEqual(rates["by_category_pct"], {"a": 50.0, "b": 100.0})

    def test_evaluate_rates_regression(self):
        mod = _load("brain_benchmark")
        baseline = {"total_cases": 100, "overall_pass_rate_pct": 98.0,
                    "by_category_pass_rate_pct": {"route": 100.0}}
        ok = {"overall_pct": 100.0, "total": 103,
              "by_category_pct": {"route": 100.0}}
        self.assertEqual(mod.evaluate_rates(ok, baseline), [])
        bad = {**ok, "overall_pct": 80.0}
        self.assertTrue(mod.evaluate_rates(bad, baseline))

    def test_baseline_file_schema(self):
        doc = json.loads(
            (ROOT / "config" / "brain_benchmark_baseline.json").read_text(
                encoding="utf-8"))
        self.assertGreaterEqual(doc["total_cases"], 57)
        self.assertIn("trajectory", doc["by_category_pass_rate_pct"])
        self.assertEqual(doc["overall_pass_rate_pct"], 100.0)

    def test_subprocess_check_is_green(self):
        proc = _run("brain_benchmark.py", "--check", timeout=300)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


class RosterWiringTest(unittest.TestCase):
    def test_new_gates_are_roster_wired(self):
        mod = _load("run_all_guards")
        flat = [" ".join(cmd) for cmd in mod.GUARDS]
        for script in ("render_registry_check.py", "ownership_check.py",
                       "graph_refresh.py", "uptime_monitor.py",
                       "coverage_baseline.py", "brain_benchmark.py"):
            self.assertTrue(
                any(script in entry for entry in flat),
                f"{script} missing from GUARDS roster")


if __name__ == "__main__":
    unittest.main()
