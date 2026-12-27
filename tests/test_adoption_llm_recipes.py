"""Slice 6 tests: LLM retry/failover router + recipe runner (real repo)।"""
import unittest

from core.llm.llm_gateway.retry_failover import (
    AllProvidersFailed,
    FailoverRouter,
    RetryPolicy,
    TokenMeter,
)
from core.policy.capability_seam import RoutingConfig, RoutingConfigStore
from core.skills.recipes import RecipeError, RecipeRunner, load_recipe


class FakeProvider:
    def __init__(self, name, fail_times=0, text="ঠিক আছে"):
        self.name = name
        self.fail_times = fail_times
        self.text = text
        self.calls = 0

    def complete(self, model, prompt):
        self.calls += 1
        if self.calls <= self.fail_times:
            raise RuntimeError(f"{self.name} transient fail")
        return self.text


class TestLLMRouter(unittest.TestCase):
    def _router(self, providers, sleeps=None):
        store = RoutingConfigStore(RoutingConfig(1, {"chat": "p1"}, ["p2"]))
        retry = RetryPolicy(max_attempts=3, base_delay_s=0.1,
                            sleeper=(sleeps.append if sleeps is not None else lambda s: None))
        return FailoverRouter(providers, store, retry=retry), store

    def test_retry_then_success_within_same_provider(self):
        p1 = FakeProvider("p1", fail_times=2)
        sleeps: list[float] = []
        router, _ = self._router({"p1": p1, "p2": FakeProvider("p2")}, sleeps)
        r = router.complete("chat", "হ্যালো")
        self.assertEqual(r.provider, "p1")
        self.assertEqual(p1.calls, 3)
        self.assertEqual(len(sleeps), 2)  # backoff delay দুইবার

    def test_failover_to_next_provider_after_exhausting_retries(self):
        p1 = FakeProvider("p1", fail_times=99)
        p2 = FakeProvider("p2", text="fallback উত্তর")
        router, _ = self._router({"p1": p1, "p2": p2})
        r = router.complete("chat", "হ্যালো")
        self.assertEqual(r.provider, "p2")
        self.assertEqual(r.text, "fallback উত্তর")
        self.assertEqual(p1.calls, 3)  # max_attempts পর্যন্ত চেষ্টা করে ছেড়েছে

    def test_all_providers_fail_raises_with_attempts(self):
        router, _ = self._router({"p1": FakeProvider("p1", 99), "p2": FakeProvider("p2", 99)})
        with self.assertRaises(AllProvidersFailed) as cm:
            router.complete("chat", "x")
        self.assertEqual(len(cm.exception.attempts), 6)  # 3 + 3

    def test_token_meter_and_budget(self):
        p1 = FakeProvider("p1")
        store = RoutingConfigStore(RoutingConfig(1, {"chat": "p1"}, []))
        meter = TokenMeter(budget_tokens=5)
        router = FailoverRouter({"p1": p1}, store, meter=meter, retry=RetryPolicy(sleeper=lambda s: None))
        router.complete("chat", "এটা একটা লম্বা prompt যা budget ছাড়াবে নিশ্চিতভাবে " * 3)
        self.assertTrue(meter.over_budget())
        self.assertGreater(meter.total_tokens, 5)

    def test_hot_reload_changes_provider_next_request(self):
        p1 = FakeProvider("p1", text="এক")
        p2 = FakeProvider("p2", text="দুই")
        router, store = self._router({"p1": p1, "p2": p2})
        self.assertEqual(router.complete("chat", "x").text, "এক")
        store.update({"chat": "p2"}, [])
        self.assertEqual(router.complete("chat", "x").text, "দুই")  # restart ছাড়াই


JSON_RECIPE = """
{"title": "রিপোর্ট বানানো", "description": "test",
 "parameters": [{"name": "topic", "required": true}, {"name": "count", "required": false, "default": "3"}],
 "steps": [
   {"tool": "search", "arguments": {"q": "{topic}"}},
   {"tool": "write", "arguments": {"title": "{topic} রিপোর্ট", "sections": "{count}"}}
 ]}
"""

YAML_RECIPE = """
title: রিপোর্ট বানানো
description: test yaml
parameters:
  - name: topic
    required: true
steps:
  - tool: search
    arguments:
      q: "{topic}"
"""


class TestRecipes(unittest.TestCase):
    def test_json_recipe_run_with_substitution(self):
        recipe = load_recipe(JSON_RECIPE)
        seen = {}

        def fake_search(args):
            seen["q"] = args["q"]
            return ["result-1"]

        def fake_write(args):
            seen["title"] = args["title"]
            seen["sections"] = args["sections"]
            return "written"

        runner = RecipeRunner({"search": fake_search, "write": fake_write})
        record = runner.run(recipe, {"topic": "অর্থনীতি"})
        self.assertTrue(record.completed)
        self.assertEqual(seen["q"], "অর্থনীতি")
        self.assertEqual(seen["title"], "অর্থনীতি রিপোর্ট")
        self.assertEqual(seen["sections"], "3")  # default parameter

    def test_missing_required_parameter_rejected_before_run(self):
        recipe = load_recipe(JSON_RECIPE)
        runner = RecipeRunner({"search": lambda a: [], "write": lambda a: ""})
        with self.assertRaises(RecipeError):
            runner.run(recipe, {})

    def test_yaml_recipe_loads(self):
        recipe = load_recipe(YAML_RECIPE)
        self.assertEqual(recipe.title, "রিপোর্ট বানানো")
        record = RecipeRunner({"search": lambda a: a["q"]}).run(recipe, {"topic": "বাজেট"})
        self.assertTrue(record.completed)

    def test_step_failure_propagates_not_silent(self):
        recipe = load_recipe(JSON_RECIPE)

        def boom(args):
            raise RuntimeError("search ভেঙেছে")

        runner = RecipeRunner({"search": boom, "write": lambda a: ""})
        with self.assertRaises(RuntimeError):
            runner.run(recipe, {"topic": "x"})

    def test_missing_handler_rejected(self):
        recipe = load_recipe(JSON_RECIPE)
        runner = RecipeRunner({})
        with self.assertRaises(RecipeError):
            runner.run(recipe, {"topic": "x"})


if __name__ == "__main__":
    unittest.main()
