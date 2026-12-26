#!/usr/bin/env python3
"""Adoption AST tools (Phase 0 fallback generator) — thin CLI wrapper over evaluation modules.

বাস্তব repo-তে এর কাজ: ops/ci/sync_graph_to_memory.py / architecture_gap_guardian.py
CI-তে চালিয়ে graph.json + architecture_gap_baseline.json artifact তোলা।
ডুপ্লিকেশন এড়াতে সরাসরি apps.core.evaluation.{repo_map,gap_baseline} পুনর্ব্যবহার করে।

ব্যবহার:
  python3 ops/ci/adoption_ast_tools.py graph <repo-root> --out graph.json
  python3 ops/ci/adoption_ast_tools.py baseline <repo-root> --out architecture_gap_baseline.json
  python3 ops/ci/adoption_ast_tools.py baseline <repo-root> --check-against architecture_gap_baseline.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (str(_REPO_ROOT), str(_REPO_ROOT / "apps")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from apps.core.evaluation.gap_baseline import (
    ENTRYPOINT_NAMES,
    analyze_gaps,
    check_ratchet,
    write_baseline,
)
from apps.core.evaluation.repo_map import (
    FEATURE_FLAG,
    SKIP_DIRS,
    FileSymbols,
    _feature_enabled,
    build_graph,
    iter_python_files,
    parse_file,
    render_repo_map,
    write_graph,
)

__all__ = [
    "ENTRYPOINT_NAMES",
    "FEATURE_FLAG",
    "SKIP_DIRS",
    "FileSymbols",
    "_feature_enabled",
    "analyze_gaps",
    "build_graph",
    "check_ratchet",
    "iter_python_files",
    "parse_file",
    "render_repo_map",
    "write_baseline",
    "write_graph",
]


def _self_test() -> bool:
    """Smoke test (run_all_guards roster-এর জন্য): tiny synthetic package-এ
    graph + gaps পুরোপুরি চললে True — offline, deterministic, দ্রুত।"""
    import tempfile

    try:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text("import b\n\ndef f():\n    return b.g()\n", encoding="utf-8")
            (root / "b.py").write_text("def g():\n    return 1\n", encoding="utf-8")
            graph = build_graph(root)
            meta = graph.get("metadata") or {}
            gaps = analyze_gaps(root)
            return bool(meta.get("indexed")) and int(meta.get("nodesCount") or 0) >= 4 and "counts" in gaps
    except Exception:
        return False


if __name__ == "__main__":
    if "--self-test" in sys.argv[1:]:
        raise SystemExit(0 if _self_test() else 1)
    import argparse

    parser = argparse.ArgumentParser(description="Adoption AST tools (Phase 0)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("graph")
    g.add_argument("root")
    g.add_argument("--out", default="graph.json")
    b = sub.add_parser("baseline")
    b.add_argument("root")
    b.add_argument("--out", default="architecture_gap_baseline.json")
    b.add_argument("--check-against", default=None)
    args = parser.parse_args()
    if args.cmd == "graph":
        gdata = write_graph(args.root, args.out)
        print("graph:", gdata["metadata"])
    else:
        bdata = write_baseline(args.root, args.out)
        print("baseline counts:", bdata["counts"])
        if args.check_against:
            old = json.loads(Path(args.check_against).read_text(encoding="utf-8"))
            regs = check_ratchet(bdata, old)
            if regs:
                print("RATCHET REGRESSION:", regs)
                raise SystemExit(1)
            print("ratchet OK")
