# বাংলা মন্তব্য: AST graph.json refresh — Phase-0 generator (adoption_ast_tools)
# চালিয়ে repo-root graph.json (Tower codebase_graph_query-এর input, gitignored
# build artifact) তৈরি/যাচাই করে। CI roster-এ self-test হিসেবে wire করা।
"""AST graph.json refresh + schema validation (P1).

Tower's `codebase_graph_query` reads a pre-built `graph.json` at the repo
root (see `apps/core/evaluation/repo_map.py`). The file is a gitignored
build artifact (root lockdown), so CI must *regenerate* it — this script
drives the canonical Phase-0 generator (`ops/ci/adoption_ast_tools.py
graph`) and validates the output schema {metadata, nodes, edges} with
count consistency.

Usage:
  python3 ops/ci/graph_refresh.py                 # regenerate ./graph.json (apps/core scope)
  python3 ops/ci/graph_refresh.py --scope apps/core ops/ci
  python3 ops/ci/graph_refresh.py --check         # regenerate to temp + validate (+drift vs existing)
  python3 ops/ci/graph_refresh.py --self-test     # synthetic-tree end-to-end (roster mode)
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GENERATOR = ROOT / "ops" / "ci" / "adoption_ast_tools.py"
OUT_PATH = ROOT / "graph.json"
DEFAULT_SCOPES = ["apps/core"]


def validate_graph(path: Path) -> list[str]:
    """Schema + count-consistency violations (empty = valid)."""
    violations: list[str] = []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # report as violation, not crash
        return [f"graph.json unreadable: {exc}"]
    if not isinstance(data, dict):
        return ["graph.json top level is not an object"]
    for key in ("metadata", "nodes", "edges"):
        if key not in data:
            violations.append(f"graph.json missing key: {key}")
    if violations:
        return violations
    nodes, edges, meta = data["nodes"], data["edges"], data["metadata"]
    if not isinstance(nodes, list) or not nodes:
        violations.append("graph.json nodes empty/not a list")
    if not isinstance(edges, list):
        violations.append("graph.json edges not a list")
    if isinstance(meta, dict):
        if meta.get("nodesCount") not in (None, len(nodes)):
            violations.append(
                f"metadata.nodesCount={meta.get('nodesCount')} != len(nodes)={len(nodes)}"
            )
        if meta.get("edgesCount") not in (None, len(edges)):
            violations.append(
                f"metadata.edgesCount={meta.get('edgesCount')} != len(edges)={len(edges)}"
            )
    return violations


def generate(scopes: list[str], out: Path, root: Path = ROOT) -> dict:
    """Run the Phase-0 generator for each scope; single-scope writes `out`.

    Multi-scope: generates per-scope temp files and merges nodes/edges into
    one graph.json (metadata counts recomputed)."""
    if len(scopes) == 1:
        proc = subprocess.run(
            [sys.executable, str(GENERATOR), "graph", scopes[0],
             "--out", str(out)],
            cwd=str(root), capture_output=True, text=True, timeout=900, check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"generator failed: {proc.stderr[-800:]}")
        return json.loads(out.read_text(encoding="utf-8"))

    merged_nodes: list = []
    merged_edges: list = []
    with tempfile.TemporaryDirectory() as td:
        for i, scope in enumerate(scopes):
            tmp_out = Path(td) / f"graph_{i}.json"
            proc = subprocess.run(
                [sys.executable, str(GENERATOR), "graph", scope,
                 "--out", str(tmp_out)],
                cwd=str(root), capture_output=True, text=True, timeout=900, check=False,
            )
            if proc.returncode != 0:
                raise RuntimeError(
                    f"generator failed for scope {scope}: {proc.stderr[-800:]}")
            part = json.loads(tmp_out.read_text(encoding="utf-8"))
            merged_nodes.extend(part.get("nodes") or [])
            merged_edges.extend(part.get("edges") or [])
    merged = {
        "metadata": {
            "indexed": True,
            "nodesCount": len(merged_nodes),
            "edgesCount": len(merged_edges),
            "fileCount": len({n.get("file") for n in merged_nodes
                              if isinstance(n, dict) and n.get("file")}),
            "generatedBy": "graph_refresh multi-scope merge",
            "provenance": "local",
            "scopes": scopes,
        },
        "nodes": merged_nodes,
        "edges": merged_edges,
    }
    out.write_text(json.dumps(merged), encoding="utf-8")
    return merged


def _counts(graph: dict) -> tuple[int, int]:
    meta = graph.get("metadata") or {}
    return int(meta.get("nodesCount") or len(graph.get("nodes") or [])), \
        int(meta.get("edgesCount") or len(graph.get("edges") or []))


def _self_test() -> int:
    ok = True
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        pkg = base / "pkg"
        pkg.mkdir()
        (pkg / "__init__.py").write_text("")
        (pkg / "a.py").write_text("import pkg.b\n\n\ndef fa() -> int:\n    return 1\n")
        (pkg / "b.py").write_text("def fb() -> int:\n    return 2\n")
        out = base / "graph.json"
        try:
            graph = generate([str(pkg)], out, root=base)
        except Exception as exc:
            print(f"self-test generation: FAIL ({exc})")
            return 1
        violations = validate_graph(out)
        nodes, edges = _counts(graph)
        symbols = {n.get("name") or n.get("id") for n in graph.get("nodes") or []}
        good = (not violations and nodes >= 4
                and ("fa" in symbols or any("fa" in str(s) for s in symbols)))
        ok = ok and good
        print(f"self-test synthetic graph: {'OK' if good else 'FAIL'} "
              f"(nodes={nodes} edges={edges} violations={violations})")
        if not good:
            print(f"  symbols sample: {sorted(str(s) for s in symbols)[:12]}")
    status = "OK" if ok else "FAIL"
    print(f"graph_refresh self-test: {status}")
    return int(not ok)


def main(argv: list[str] | None = None) -> int:
    cli_args = sys.argv[1:] if argv is None else list(argv)
    if "--self-test" in cli_args:
        return _self_test()
    argv = cli_args

    scopes = DEFAULT_SCOPES
    if "--scope" in argv:
        i = argv.index("--scope")
        scopes = argv[i + 1:]
        if not scopes:
            print("--scope needs at least one path")
            return 2

    if "--check" in argv:
        with tempfile.TemporaryDirectory() as td:
            tmp_out = Path(td) / "graph.json"
            graph = generate(scopes, tmp_out)
            violations = validate_graph(tmp_out)
            nodes, edges = _counts(graph)
            if violations:
                print(f"graph_refresh --check: FAIL ({violations})")
                return 1
            # Tower deploy wiring must stay intact:
            #  - render.yaml's buildCommand generates graph.json at build
            #    time from the full checkout via this script (a committed
            #    copy would go stale and exceeds the agent push cap);
            #  - the baseline copy baked into the Docker image must
            #    byte-match the SSOT in ops/ops/.
            tower_baseline = (ROOT / "infra" / "mcp-control-plane"
                              / "architecture_gap_baseline.json")
            src_baseline = ROOT / "ops" / "ops" / "architecture_gap_baseline.json"
            render_yaml = (ROOT / "render.yaml").read_text(encoding="utf-8")
            if "ops/ci/graph_refresh.py" not in render_yaml:
                violations.append(
                    "render.yaml buildCommand no longer generates the "
                    "Tower graph via ops/ci/graph_refresh.py (restore the "
                    "build-time generation step)")
            if not tower_baseline.is_file():
                violations.append(
                    "committed Tower baseline missing: "
                    "infra/mcp-control-plane/architecture_gap_baseline.json")
            elif tower_baseline.read_bytes() != src_baseline.read_bytes():
                violations.append(
                    "tower baseline copy differs from "
                    "ops/ops/architecture_gap_baseline.json (re-copy)")
            if violations:
                print(f"graph_refresh --check: FAIL ({violations})")
                return 1
            drift = ""
            if OUT_PATH.is_file():
                try:
                    old = json.loads(OUT_PATH.read_text(encoding="utf-8"))
                    old_nodes, old_edges = _counts(old)
                    drift = (f" | existing graph.json: nodes={old_nodes} "
                             f"edges={old_edges} (delta nodes={nodes - old_nodes:+d})")
                except Exception:  # existing artifact unreadable = regenerable
                    drift = " | existing graph.json unreadable (regenerate)"
            print(f"graph_refresh --check: OK nodes={nodes} edges={edges}{drift}")
            return 0

    graph = generate(scopes, OUT_PATH)
    violations = validate_graph(OUT_PATH)
    nodes, edges = _counts(graph)
    if violations:
        print(f"graph_refresh: generated but INVALID: {violations}")
        return 1
    print(f"graph_refresh: wrote {OUT_PATH} nodes={nodes} edges={edges} "
          f"scopes={scopes}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
