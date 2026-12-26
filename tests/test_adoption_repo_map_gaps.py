"""Phase 0: Repo Map + graph.json + gap baseline-এর test (fixture repo দিয়ে)।"""
import json
import tempfile
import unittest
from pathlib import Path

from core.evaluation.gap_baseline import analyze_gaps, check_ratchet, write_baseline
from core.evaluation.repo_map import build_graph, render_repo_map, write_graph


def make_fixture(root: Path):
    (root / "core").mkdir(parents=True)
    (root / "core" / "router.py").write_text(
        "def route_request(x):\n    return x\n\nclass Router:\n    pass\n", encoding="utf-8")
    (root / "core" / "main.py").write_text(
        "from core.router import route_request\n\ndef main():\n    return route_request(1)\n", encoding="utf-8")
    (root / "core" / "unused_orphan.py").write_text("def helper():\n    return 1\n", encoding="utf-8")
    (root / "a").mkdir()
    (root / "b").mkdir()
    (root / "a" / "models.py").write_text("class M1:\n    pass\nimport sys\nsys.path.insert(0, '.')\n", encoding="utf-8")
    (root / "b" / "models.py").write_text("class M2:\n    pass\n", encoding="utf-8")


class TestRepoMap(unittest.TestCase):
    def test_graph_counts_and_edges(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            make_fixture(root)
            g = build_graph(root)
            m = g["metadata"]
            self.assertTrue(m["indexed"])
            self.assertEqual(m["fileCount"], 5)
            self.assertGreaterEqual(m["nodesCount"], 6)  # 5 file + symbols
            self.assertTrue(any(e["type"] == "imports" for e in g["edges"]))
            self.assertTrue(any(e["type"] == "defines" for e in g["edges"]))

    def test_write_graph_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            make_fixture(root)
            out = root / "graph.json"
            g = write_graph(root, out)
            loaded = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(loaded["metadata"]["nodesCount"], g["metadata"]["nodesCount"])

    def test_repo_map_respects_budget_and_ranks_imported_first(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            make_fixture(root)
            text = render_repo_map(root, max_tokens=300)
            self.assertIn("Repo Map", text)
            # router.py main.py থেকে import হয় — তার লাইন symbol সহ আসা উচিত
            self.assertIn("route_request", text)
            from core.knowledge.context_compaction import estimate_tokens
            self.assertLessEqual(estimate_tokens(text), 320)


class TestGaps(unittest.TestCase):
    def test_detects_duplicates_syspath_orphans(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            make_fixture(root)
            b = analyze_gaps(root)
            self.assertTrue(b["available"])
            self.assertEqual(b["counts"]["duplicateBasenames"], 1)  # models.py x2
            self.assertEqual(b["duplicateBasenames"].get("models.py"), 2)
            self.assertGreaterEqual(b["counts"]["sysPathMutations"], 1)
            self.assertIn("core/unused_orphan.py", b["orphanModulesSample"])

    def test_ratchet_regression_detection(self):
        old = {"counts": {"duplicateBasenames": 1, "sysPathMutations": 1, "orphanModules": 1}}
        new = {"counts": {"duplicateBasenames": 3, "sysPathMutations": 1, "orphanModules": 0}}
        regs = check_ratchet(new, old)
        self.assertEqual(len(regs), 1)
        self.assertIn("duplicateBasenames", regs[0])
        ok = check_ratchet(old, old)
        self.assertEqual(ok, [])

    def test_write_baseline_file(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            make_fixture(root)
            out = root / "architecture_gap_baseline.json"
            b = write_baseline(root, out)
            self.assertTrue(out.exists())
            self.assertEqual(json.loads(out.read_text())["counts"], b["counts"])


if __name__ == "__main__":
    unittest.main()
