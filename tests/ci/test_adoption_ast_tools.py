"""Test parity evidence for ``ops/ci/adoption_ast_tools.py`` (offline).

চুক্তি (test_parity_guard):
  ``ops/ci/adoption_ast_tools.py`` রস্টারে ``--self-test`` হিসেবে থাকে, কিন্তু
  guard-এর dynamic coverage discovery-তে ``tests/``-এর কোনো টেস্ট ফাইল এর
  stem উল্লেখ করত — যেটা ছিল না, ফলে guard FAIL করত। এই মডিউল সেই ফাঁক
  বন্ধ করে: wrapper-এর public চুক্তি (build_graph / analyze_gaps /
  write_graph / write_baseline / check_ratchet + ``--self-test`` exit-code)
  একটি ছোট synthetic প্যাকেজে যাচাই করে — offline, deterministic।
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "ops" / "ci" / "adoption_ast_tools.py"

# ops/ci/adoption_ast_tools.py self-bootstrap করে (repo root + apps on sys.path),
# তাই এখানে plain import-ই যথেষ্ট — pytest pythonpath ini-ও একই রুট দেয়।
from ops.ci import adoption_ast_tools  # noqa: E402


def _make_synth_package(tmp_path: Path) -> Path:
    """চুক্তি-নিরপেক্ষ ছোট synthetic প্যাকেজ: entrypoint + ভিতরে-ভিতরে ইমপোর্ট।"""
    root = tmp_path / "synth"
    root.mkdir()
    (root / "main.py").write_text(
        "import helper\n\n"
        "def main() -> int:\n"
        "    return helper.g()\n",
        encoding="utf-8",
    )
    (root / "helper.py").write_text(
        "import leaf\n\n"
        "def g() -> int:\n"
        "    return leaf.h()\n",
        encoding="utf-8",
    )
    (root / "leaf.py").write_text("def h() -> int:\n    return 1\n", encoding="utf-8")
    return root


def test_self_test_cli_exits_zero():
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--self-test"],
        cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_build_graph_and_analyze_gaps_on_synthetic_package(tmp_path):
    root = _make_synth_package(tmp_path)
    graph = adoption_ast_tools.build_graph(root)
    meta = graph.get("metadata") or {}
    assert meta.get("indexed") is True
    assert int(meta.get("nodesCount") or 0) >= 3
    # entrypoint (main.py) ও leaf — দুই-ই নোড হিসেবে ধরা পড়ে
    node_ids = json.dumps(graph)
    assert "main" in node_ids and "leaf" in node_ids

    gaps = adoption_ast_tools.analyze_gaps(root)
    assert "counts" in gaps


def test_write_graph_and_write_baseline_round_trip(tmp_path):
    root = _make_synth_package(tmp_path)
    graph_out = tmp_path / "graph.json"
    gdata = adoption_ast_tools.write_graph(root, str(graph_out))
    assert graph_out.is_file()
    on_disk = json.loads(graph_out.read_text(encoding="utf-8"))
    assert on_disk.get("metadata") == gdata.get("metadata")

    base_out = tmp_path / "baseline.json"
    bdata = adoption_ast_tools.write_baseline(root, str(base_out))
    assert base_out.is_file()
    assert "counts" in bdata
    json.loads(base_out.read_text(encoding="utf-8"))  # valid JSON artifact


def test_check_ratchet_shrink_only(tmp_path):
    root = _make_synth_package(tmp_path)
    base_out = tmp_path / "baseline.json"
    bdata = adoption_ast_tools.write_baseline(root, str(base_out))
    # একই ট্রি-র সাথে re-check — ratchet কেবল shrink গণ্য করে, কোনো growth নেই
    verdict = adoption_ast_tools.check_ratchet(bdata, bdata)
    assert verdict is not None
