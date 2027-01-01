"""Adoption Part 6 — cost optimizations (sentry sampling, budget downgrade,
experience bridge, image cache, nightly diet, dead-env report)।

বাংলা: প্রতিটা idea-র pure-policy + seam test — কোনো network/Redis/provider
লাগে না; flag OFF আচরণ অপরিবর্তিত থাকে তা-ও যাচাই হয়।
"""

from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "apps"), str(ROOT / "apps" / "core")):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _load_module(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SentrySamplingTest(unittest.TestCase):
    def test_default_and_invalid_fall_back_to_point_one(self):
        from core.intelligent_silent_catcher import resolve_traces_sample_rate

        self.assertEqual(resolve_traces_sample_rate(None), 0.1)
        self.assertEqual(resolve_traces_sample_rate(""), 0.1)
        self.assertEqual(resolve_traces_sample_rate("junk"), 0.1)
        self.assertEqual(resolve_traces_sample_rate("nan"), 0.1)
        self.assertEqual(resolve_traces_sample_rate("inf"), 0.1)

    def test_valid_values_and_clamping(self):
        from core.intelligent_silent_catcher import resolve_traces_sample_rate

        self.assertEqual(resolve_traces_sample_rate("0.25"), 0.25)
        self.assertEqual(resolve_traces_sample_rate("1"), 1.0)
        self.assertEqual(resolve_traces_sample_rate("2.5"), 1.0)
        self.assertEqual(resolve_traces_sample_rate("-0.5"), 0.0)
        self.assertEqual(resolve_traces_sample_rate(0), 0.0)


class BudgetRouterTest(unittest.TestCase):
    def setUp(self):
        from core.llm.llm_gateway import budget_router

        self.br = budget_router

    def test_fraction(self):
        self.assertEqual(self.br.budget_fraction(0.4, 0.5), 0.8)
        self.assertIsNone(self.br.budget_fraction(0.4, 0))
        self.assertIsNone(self.br.budget_fraction(None, 0.5))
        self.assertIsNone(self.br.budget_fraction(0.4, None))

    def test_decision_matrix(self):
        d = self.br.downgrade_decision(spent=0.1, budget=0.5, current_model="big-model")
        self.assertEqual((d.action, d.reason), ("keep", "within_budget"))
        d = self.br.downgrade_decision(spent=0.45, budget=0.5, current_model="big-model")
        self.assertEqual((d.action, d.model, d.reason), ("downgrade", "deepseek-r1", "budget_threshold"))
        d = self.br.downgrade_decision(spent=0.9, budget=0.5, current_model="big-model")
        self.assertEqual((d.action, d.reason), ("downgrade", "budget_exhausted"))
        d = self.br.downgrade_decision(spent=None, budget=0.5, current_model="big-model")
        self.assertEqual((d.action, d.reason), ("keep", "no_spend_data"))
        d = self.br.downgrade_decision(spent=0.9, budget=None, current_model="big-model")
        self.assertEqual((d.action, d.reason), ("keep", "no_budget"))
        d = self.br.downgrade_decision(spent=0.9, budget=0.5, current_model="deepseek-r1")
        self.assertEqual((d.action, d.reason), ("keep", "already_cheap"))

    def test_daily_budget_resolution(self):
        class FakeGuard:
            def __init__(self):
                self.tier_limits = {"economy": 0.02, "premium": 0.5}

        self.assertEqual(self.br.resolve_daily_budget("economy", FakeGuard(), {}), 0.2)
        self.assertEqual(self.br.resolve_daily_budget("premium", FakeGuard(), {}), 5.0)
        self.assertIsNone(self.br.resolve_daily_budget("free", FakeGuard(), {}))
        self.assertIsNone(self.br.resolve_daily_budget(None, FakeGuard(), {}))
        self.assertEqual(
            self.br.resolve_daily_budget("economy", FakeGuard(), {"SUPREMEAI_BUDGET_DAILY_USD": "3.5"}),
            3.5,
        )

    def test_env_parsing(self):
        # বাংলা (২০২৬-১২-২৯ audit P1): এখন default ON — unset/{}/"" চালু,
        # শুধু explicit off ("0/false/no/off") বন্ধ করে।
        self.assertTrue(self.br.downgrade_enabled({}))
        self.assertTrue(self.br.downgrade_enabled({"SUPREMEAI_BUDGET_DOWNGRADE_ENABLED": "1"}))
        self.assertFalse(self.br.downgrade_enabled({"SUPREMEAI_BUDGET_DOWNGRADE_ENABLED": "0"}))
        self.assertFalse(self.br.downgrade_enabled({"SUPREMEAI_BUDGET_DOWNGRADE_ENABLED": "off"}))
        self.assertEqual(self.br.resolve_cheap_model({}), "deepseek-r1")
        self.assertEqual(self.br.resolve_cheap_model({"SUPREMEAI_BUDGET_CHEAP_MODEL": "groq-x"}), "groq-x")
        self.assertEqual(self.br.resolve_threshold({"SUPREMEAI_BUDGET_DOWNGRADE_THRESHOLD": "junk"}), 0.8)
        self.assertEqual(self.br.resolve_threshold({"SUPREMEAI_BUDGET_DOWNGRADE_THRESHOLD": "0.6"}), 0.6)


class BudgetRouterAsyncTest(unittest.IsolatedAsyncioTestCase):
    async def test_flag_off_never_downgrades(self):
        from core.llm.llm_gateway.budget_router import maybe_downgrade_model

        async def fake_get(key):
            return "999.0"

        # বাংলা: default এখন ON (audit P1), তাই off স্পষ্টভাবে সেট করতে হয়।
        out = await maybe_downgrade_model(
            tenant_id="t1", tier="economy", current_model="big",
            env={"SUPREMEAI_BUDGET_DOWNGRADE_ENABLED": "0"}, _get_cache=fake_get)
        self.assertEqual(out, "big")

    async def test_flag_on_downgrades_when_spend_high(self):
        from core.llm.llm_gateway.budget_router import maybe_downgrade_model

        class FakeGuard:
            def __init__(self):
                self.tier_limits = {"economy": 0.02}  # daily cap 0.2

        async def fake_get(key):
            return "0.19"  # 95% of cap

        out = await maybe_downgrade_model(
            tenant_id="t1", tier="economy", current_model="big-model",
            env={"SUPREMEAI_BUDGET_DOWNGRADE_ENABLED": "1"}, guard=FakeGuard(), _get_cache=fake_get)
        self.assertEqual(out, "deepseek-r1")

    async def test_flag_on_no_spend_data_keeps_model(self):
        from core.llm.llm_gateway.budget_router import maybe_downgrade_model

        class FakeGuard:
            def __init__(self):
                self.tier_limits = {"economy": 0.02}

        async def fake_get(key):
            raise RuntimeError("redis down")

        out = await maybe_downgrade_model(
            tenant_id="t1", tier="economy", current_model="big-model",
            env={"SUPREMEAI_BUDGET_DOWNGRADE_ENABLED": "1"}, guard=FakeGuard(), _get_cache=fake_get)
        self.assertEqual(out, "big-model")


class ExperienceBridgeTest(unittest.TestCase):
    def setUp(self):
        from core.services.brain.experience_bridge import (
            avoided_strategy_keys,
            should_skip_upstream,
            verified_hit,
        )
        self.verified_hit = verified_hit
        self.should_skip_upstream = should_skip_upstream
        self.avoided_strategy_keys = avoided_strategy_keys

    def _guidance(self, **rec_over):
        rec = {
            "strategy": {"key": "search-first", "steps": ["search", "read"]},
            "similarity": 0.8,
            "verified_successes": 3,
            "verified_failures": 1,
            "evidence_refs": [{"kind": "test", "reference": "pytest-x"}],
            "advisory_only": True,
        }
        rec.update(rec_over)
        return {"status": "matched", "recommended_strategy": rec, "avoid_strategies": []}

    def test_strong_verified_hit(self):
        hit = self.verified_hit(self._guidance())
        self.assertIsNotNone(hit)
        self.assertEqual(hit["strategy_key"], "search-first")
        self.assertEqual(hit["steps"], ["search", "read"])
        self.assertTrue(self.should_skip_upstream(self._guidance()))

    def test_below_threshold_or_mixed_evidence_no_hit(self):
        self.assertIsNone(self.verified_hit(self._guidance(similarity=0.3)))
        self.assertIsNone(self.verified_hit(self._guidance(verified_successes=1, verified_failures=2)))
        self.assertFalse(self.should_skip_upstream(self._guidance(similarity=0.49)))

    def test_no_match_shapes(self):
        self.assertIsNone(self.verified_hit(None))
        self.assertIsNone(self.verified_hit({"status": "no_match", "recommended_strategy": None, "avoid_strategies": []}))
        self.assertIsNone(self.verified_hit("garbage"))
        self.assertEqual(self.avoided_strategy_keys(None), ())

    def test_avoided_keys(self):
        guidance = {"avoid_strategies": [
            {"strategy": {"key": "guess-edit"}},
            {"strategy": {"key": "guess-edit"}},
            {"strategy": {}},
            "junk",
        ]}
        self.assertEqual(self.avoided_strategy_keys(guidance), ("guess-edit",))


class ImageCacheTest(unittest.TestCase):
    def setUp(self):
        self.mod = _load_module("adoption_image_cache", "apps/gateway/service/image_cache.py")

    def test_key_stability(self):
        k1 = self.mod.cache_key("a cat", "org/model", 1)
        self.assertEqual(k1, self.mod.cache_key("a cat", "org/model", 1))
        self.assertNotEqual(k1, self.mod.cache_key("a dog", "org/model", 1))
        self.assertNotEqual(k1, self.mod.cache_key("a cat", "org/other", 1))
        self.assertNotEqual(k1, self.mod.cache_key("a cat", "org/model", 2))

    def test_lru_eviction_and_stats(self):
        cache = self.mod.PromptImageCache(max_entries=2)
        cache.put("a", ("AA",))
        cache.put("b", ("BB",))
        self.assertEqual(cache.get("a"), ("AA",))  # a এখন freshest
        cache.put("c", ("CC",))  # b evict হবে
        self.assertIsNone(cache.get("b"))
        self.assertEqual(cache.get("a"), ("AA",))
        stats = cache.stats()
        self.assertEqual(stats["size"], 2)
        self.assertEqual(stats["hits"], 2)
        self.assertGreaterEqual(stats["misses"], 1)

    def test_empty_put_ignored_and_flag(self):
        cache = self.mod.PromptImageCache()
        cache.put("x", ())
        self.assertIsNone(cache.get("x"))
        self.assertFalse(self.mod.cache_enabled({}))
        self.assertTrue(self.mod.cache_enabled({"SUPREMEAI_IMAGE_CACHE_ENABLED": "true"}))

    def test_wiring_serves_second_call_from_cache(self):
        try:
            from gateway.service import image_generation
        except ImportError as exc:  # pragma: no cover - import env dependent
            self.skipTest(f"image_generation unavailable here: {exc}")
        import httpx

        calls = {"n": 0}

        def handler(request):
            calls["n"] += 1
            return httpx.Response(200, content=b"\x89PNG\r\n\x1a\nfake", headers={"content-type": "image/png"})

        async def run():
            image_generation._IMAGE_CACHE.clear()
            with mock.patch.dict(os.environ, {"SUPREMEAI_IMAGE_CACHE_ENABLED": "1"}), \
                    mock.patch.object(image_generation, "_api_key", return_value="test-key"):
                transport = httpx.MockTransport(handler)
                first = await image_generation.generate_images("a cat", transport=transport)
                second = await image_generation.generate_images("a cat", transport=transport)
            return first, second

        import asyncio

        first, second = asyncio.run(run())
        self.assertEqual(first[0].b64_json, second[0].b64_json)
        self.assertEqual(calls["n"], 1)

    def test_upstream_network_failure_is_a_controlled_unavailable_error(self):
        # বাংলা মন্তব্য (2027-01-02): httpx.ConnectError (DNS) আগে unhandled 500 ছিল (api-blue log)।
        try:
            from gateway.service import image_generation
        except ImportError as exc:  # pragma: no cover - import env dependent
            self.skipTest(f"image_generation unavailable here: {exc}")
        import asyncio
        import httpx

        def handler(request):
            raise httpx.ConnectError("[Errno -5] No address associated with hostname")

        async def run():
            with mock.patch.object(image_generation, "_api_key", return_value="test-key"):
                try:
                    await image_generation.generate_images(
                        "a cat", transport=httpx.MockTransport(handler)
                    )
                except image_generation.ImageGenerationUnavailable as exc:
                    return str(exc)
            return None

        message = asyncio.run(run())
        self.assertEqual(message, image_generation.MSG_UPSTREAM_UNREACHABLE)
        # route-এর public whitelist-এ থাকতে হবে, নইলে generic 503 detail-ই ফেরত
        self.assertIn(message, image_generation.PUBLIC_UNAVAILABLE_MESSAGES)


class NightlyDietTest(unittest.TestCase):
    def test_heavy_regen_arms_gated_to_weekly_tier2(self):
        yaml = __import__("yaml")
        data = yaml.safe_load((ROOT / ".github/workflows/_nightly-registries.yml").read_text())
        jobs = data["jobs"]
        for heavy in ("script-index-auto-regen", "env-example-auto-sync", "docs-auto-regen", "golden-eval-harness"):
            cond = str(jobs[heavy].get("if") or "")
            self.assertIn("0 21 * * 6", cond, heavy)
        # হালকা daily checks আগের মতোই daily schedule-এ থাকে
        light_cond = str(jobs["tracker-freshness"].get("if") or "")
        self.assertNotIn("0 21 * * 6", light_cond)
        self.assertIn("github.event_name == 'schedule'", light_cond)


class DeadEnvReportTest(unittest.TestCase):
    def test_classification_on_synthetic_tree(self):
        mod = _load_module("adoption_dead_env", "ops/ci/dead_env_report.py")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "app").mkdir()
            (root / "app" / "prod.py").write_text('import os\nKEY = os.getenv("USED_VAR")\n')
            (root / "tests").mkdir()
            (root / "tests" / "test_x.py").write_text('os.getenv("TEST_ONLY_VAR")\n')
            (root / ".env.example").write_text(
                "# comment\nUSED_VAR=\nTEST_ONLY_VAR=secret\nDEAD_VAR=\nUSED_VAR=dup\n")
            report = mod.build_report(root, root / ".env.example")
        categories = report["categories"]
        self.assertEqual(report["total_keys"], 3)
        self.assertIn("USED_VAR", categories["used"])
        self.assertIn("TEST_ONLY_VAR", categories["test_or_docs_only"])
        self.assertIn("DEAD_VAR", categories["unused_everywhere"])

    def test_real_repo_report_runs(self):
        mod = _load_module("adoption_dead_env_real", "ops/ci/dead_env_report.py")
        report = mod.build_report(ROOT, ROOT / ".env.example")
        self.assertGreater(report["total_keys"], 100)
        self.assertGreater(report["used"], 50)


if __name__ == "__main__":
    unittest.main()
