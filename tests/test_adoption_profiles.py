"""Slice 8 tests: layered profiles + plugin catalog (env-ref only) (real repo)।"""
import unittest

from core.policy.profiles import (
    Profile,
    ProfileRegistry,
    deep_merge,
    default_catalog,
)


class TestProfiles(unittest.TestCase):
    def test_deep_merge_override_wins(self):
        base = {"a": 1, "nested": {"x": 1, "y": 2}}
        out = deep_merge(base, {"nested": {"y": 99}, "b": 2})
        self.assertEqual(out["nested"], {"x": 1, "y": 99})
        self.assertEqual(base["nested"]["y"], 2)  # base mutate হয়নি

    def test_layered_profile_chain(self):
        reg = ProfileRegistry()
        reg.register(Profile("base", {"model": "m1", "ui": {"theme": "dark"}}, ["health_read"]))
        reg.register(Profile("web", {"ui": {"theme": "light"}}, ["chat"]))
        reg.register(Profile("sdk", {}, ["api"]))
        cfg, caps = reg.resolve(["base", "web"])
        self.assertEqual(cfg["model"], "m1")       # base থেকে
        self.assertEqual(cfg["ui"]["theme"], "light")  # override জিতেছে
        self.assertEqual(caps, ["health_read", "chat"])
        with self.assertRaises(KeyError):
            reg.resolve(["ghost"])

    def test_plugin_catalog_never_contains_secrets(self):
        cat = default_catalog()
        rows = cat.list_plugins()
        ids = {r["id"] for r in rows}
        self.assertTrue({"github", "telegram", "web-search", "google-drive", "notion"} <= ids)
        for r in rows:
            for f in r["credentialFields"]:
                self.assertIn("env_ref", f)  # শুধু env reference-এর SPEC
