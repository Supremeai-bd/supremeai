"""Slice 3 tests: Lazy 1-line skills catalog + real manifest adapter (real repo)।"""
import unittest

from core.agents.skill_catalog import LazySkillsCatalog, SkillEntry


class TestLazySkillsCatalog(unittest.TestCase):
    def setUp(self):
        self.cat = LazySkillsCatalog([
            SkillEntry(name="code-review", summary="PR review করার নিয়মাবলি",
                       body="CODE REVIEW BODY " * 500, source="core"),
            SkillEntry(name="bengali-writer", summary="বাংলা লেখার স্টাইল নির্দেশনা",
                       body="BENGALI BODY " * 500, source="local"),
        ])

    def test_catalog_only_one_line_no_body(self):
        rows = self.cat.catalog()
        self.assertEqual(len(rows), 2)
        for r in rows:
            self.assertNotIn("BODY", str(r))
            self.assertLessEqual(len(r["summary"]), 140)

    def test_catalog_much_smaller_than_full_bodies(self):
        self.assertLess(self.cat.catalog_tokens_estimate(), self.cat.full_bodies_tokens_estimate() // 4)

    def test_load_on_demand_and_counts(self):
        loaded = self.cat.load("code-review")
        self.assertIn("CODE REVIEW BODY", loaded.entry.body)
        self.assertTrue(loaded.entry.instruction_bearing)
        self.assertEqual(self.cat.load_counts["code-review"], 1)

    def test_load_unknown_raises_with_available_list(self):
        with self.assertRaises(KeyError):
            self.cat.load("nonexistent")

    def test_search_returns_catalog_only(self):
        hits = self.cat.search_catalog("বাংলা")
        self.assertEqual([h["name"] for h in hits], ["bengali-writer"])
        self.assertNotIn("BODY", str(hits))


if __name__ == "__main__":
    unittest.main()


class TestManifestAdapter(unittest.TestCase):
    def test_from_real_manifest_dict_shape(self):
        manifests = [
            {"skill_id": "browser-reader", "name": "Browser Reader",
             "description": "ওয়েব পেজ পড়ে সারসংক্ষেপ দেয়\nদ্বিতীয় লাইন বাদ যাবে",
             "version": "2.0.0", "source_url": "https://example.com/skills/browser-reader"},
            {"name": "nameless-id-skill", "description": "শুধু নাম আছে", "instructions": "পূর্ণ নির্দেশনা"},
            {"description": "নাম নেই — skip হতে হবে"},
        ]
        catalog = LazySkillsCatalog.from_manifest_dicts(manifests)
        names = [c["name"] for c in catalog.catalog()]
        self.assertEqual(names, ["browser-reader", "nameless-id-skill"])
        first = catalog.catalog()[0]
        self.assertNotIn("\n", first["summary"])  # ১ লাইনই থাকে
        self.assertEqual(catalog.load("nameless-id-skill").entry.body, "পূর্ণ নির্দেশনা")
        self.assertEqual(catalog.load("browser-reader").entry.body, "")  # সৎ খালি
