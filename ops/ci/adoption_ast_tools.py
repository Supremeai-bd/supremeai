#!/usr/bin/env python3
"""Adoption AST tools (Phase 0 fallback generator) — standalone, কোনো core package লাগে না।

বাস্তব repo-তে এর কাজ: ops/ci/sync_graph_to_memory.py / architecture_gap_guardian.py
CI-তে চালিয়ে graph.json + architecture_gap_baseline.json artifact তোলা।
এই script সেই দুটোর stdlib-AST fallback analogue (Graphify না থাকলেও artifact তৈরি হয়)।

ব্যবহার:
  python3 ops/ci/adoption_ast_tools.py graph <repo-root> --out graph.json
  python3 ops/ci/adoption_ast_tools.py baseline <repo-root> --out architecture_gap_baseline.json
  python3 ops/ci/adoption_ast_tools.py baseline <repo-root> --check-against architecture_gap_baseline.json
"""


from __future__ import annotations

# --- SupremeAI feature-flag pattern (agent_tool_policy-এর মতো: surface-এ flag চেক, default OFF) ---
import os as _os

FEATURE_FLAG = "SUPREMEAI_REPO_MAP_ENABLED"


def _feature_enabled() -> bool:
    return _os.environ.get(FEATURE_FLAG, "").lower() in ("1", "true", "yes")

import ast
import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path


def estimate_tokens(text: str) -> int:
    return max(1, (len(text) + 3) // 4) if text else 0

SKIP_DIRS = {"__pycache__", ".git", "node_modules", ".venv", "dist", "build", ".arena"}


def iter_python_files(root: str | Path) -> list[Path]:
    root = Path(root)
    out = []
    for p in sorted(root.rglob("*.py")):
        if any(part in SKIP_DIRS for part in p.parts):
            continue
        out.append(p)
    return out


@dataclass
class FileSymbols:
    path: str
    symbols: list[str] = field(default_factory=list)      # "ClassName:L12", "func_name:L34"
    imports: list[str] = field(default_factory=list)      # module dotted names


def parse_file(path: Path, root: Path) -> FileSymbols:
    rel = str(path.relative_to(root))
    fs = FileSymbols(path=rel)
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
    except SyntaxError:
        return fs
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            fs.symbols.append(f"{node.name}:{node.lineno}")
        elif isinstance(node, ast.Import):
            fs.imports.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            fs.imports.append(node.module)
    return fs


def build_graph(root: str | Path) -> dict:
    """Tower-এর graph.json প্রত্যাশার সাথে সামঞ্জস্যপূর্ণ কাঠামো: nodes + edges + counts।"""
    root = Path(root)
    files = iter_python_files(root)
    parsed = [parse_file(p, root) for p in files]

    nodes: list[dict] = []
    edges: list[dict] = []
    # module নাম -> file path (import edge টার্গেট খুঁজতে)
    mod_to_file: dict[str, str] = {}
    for p, fs in zip(files, parsed):
        rel_parts = p.relative_to(root).with_suffix("").parts
        mod = ".".join(rel_parts)
        mod = mod.removesuffix(".__init__")
        mod_to_file[mod] = fs.path
        mod_to_file[rel_parts[-1]] = fs.path  # bare-name fallback

    for fs in parsed:
        nodes.append({"id": f"file:{fs.path}", "type": "file", "path": fs.path, "name": fs.path})
        for sym in fs.symbols:
            nodes.append({"id": f"symbol:{fs.path}:{sym}", "type": "symbol", "path": fs.path, "name": sym})
            edges.append({"source": f"file:{fs.path}", "target": f"symbol:{fs.path}:{sym}", "type": "defines"})
        for imp in fs.imports:
            target = mod_to_file.get(imp) or mod_to_file.get(imp.split(".")[0])
            if target and target != fs.path:
                edges.append({"source": f"file:{fs.path}", "target": f"file:{target}", "type": "imports", "module": imp})

    return {
        "metadata": {
            "indexed": bool(nodes),
            "nodesCount": len(nodes),
            "edgesCount": len(edges),
            "fileCount": len(files),
            "generatedBy": "supremeai-adoption repo_map (stdlib AST)",
            "provenance": "local",
        },
        "nodes": nodes,
        "edges": edges,
    }


def write_graph(root: str | Path, out_path: str | Path) -> dict:
    graph = build_graph(root)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text(json.dumps(graph, indent=1, ensure_ascii=False), encoding="utf-8")
    return graph


def render_repo_map(root: str | Path, max_tokens: int = 2_000) -> str:
    """Aider-ধাঁচের token-budgeted text map: বেশি import হওয়া ফাইল আগে।"""
    root = Path(root)
    files = iter_python_files(root)
    parsed = [parse_file(p, root) for p in files]

    # গুরুত্ব = কতগুলো ভিন্ন ফাইল এই ফাইলকে import করে (pagerank-এর সরল রূপ)
    mod_to_file: dict[str, str] = {}
    for p, fs in zip(files, parsed):
        mod = ".".join(p.relative_to(root).with_suffix("").parts)
        mod = mod.removesuffix(".__init__")
        mod_to_file[mod] = fs.path
        mod_to_file[p.stem] = fs.path
    indegree: Counter[str] = Counter()
    for fs in parsed:
        seen_targets = set()
        for imp in fs.imports:
            t = mod_to_file.get(imp) or mod_to_file.get(imp.split(".")[0])
            if t and t != fs.path and t not in seen_targets:
                indegree[t] += 1
                seen_targets.add(t)

    ranked = sorted(parsed, key=lambda fs: -indegree.get(fs.path, 0))
    lines = [f"# Repo Map — {len(files)} files (token budget {max_tokens})"]
    for fs in ranked:
        syms = ", ".join(fs.symbols[:12])
        line = f"{fs.path}  [{indegree.get(fs.path, 0)} importers]  {syms}".rstrip()
        candidate = "\n".join(lines + [line])
        if estimate_tokens(candidate) > max_tokens:
            lines.append("… (budget শেষ — বাকি ফাইল Repo Map-এর বাইরে)")
            break
        lines.append(line)
    return "\n".join(lines)






# --- SupremeAI feature-flag pattern (agent_tool_policy-এর মতো: surface-এ flag চেক, default OFF) ---
import os as _os

FEATURE_FLAG = "SUPREMEAI_GAP_BASELINE_ENABLED"


def _feature_enabled() -> bool:
    return _os.environ.get(FEATURE_FLAG, "").lower() in ("1", "true", "yes")

import json
from collections import Counter
from pathlib import Path

ENTRYPOINT_NAMES = {"main", "__main__", "manage", "app", "__init__"}


def analyze_gaps(root: str | Path) -> dict:
    root = Path(root)
    files = iter_python_files(root)

    basenames = Counter(p.name for p in files)
    duplicates = {name: c for name, c in basenames.most_common() if c > 1}

    # sys.path mutation গোনা (text scan — MODULE_MAP-এর মতো)
    sys_path_mutations = 0
    sys_path_files = 0
    imported_stems: set[str] = set()
    parsed = []
    for p in files:
        text = p.read_text(encoding="utf-8", errors="ignore")
        n = text.count("sys.path")
        if n:
            sys_path_mutations += n
            sys_path_files += 1
        fs = parse_file(p, root)
        parsed.append((p, fs))
        for imp in fs.imports:
            imported_stems.add(imp.split(".")[0])
            imported_stems.add(imp)
            for part in imp.split("."):
                imported_stems.add(part)

    # orphan = কোনো ফাইল import করে না + entrypoint নয় + নিজে __init__ নয়
    orphans: list[str] = []
    for p, _fs in parsed:
        if p.stem in ENTRYPOINT_NAMES:
            continue
        if p.stem not in imported_stems:
            orphans.append(str(p.relative_to(root)))

    return {
        "available": True,
        "root": str(root),
        "fileCount": len(files),
        "counts": {
            "duplicateBasenames": len(duplicates),
            "sysPathMutations": sys_path_mutations,
            "sysPathFiles": sys_path_files,
            "orphanModules": len(orphans),
        },
        "duplicateBasenames": dict(list(duplicates.items())[:50]),
        "orphanModulesSample": sorted(orphans)[:50],
        "generatedBy": "supremeai-adoption gaps (stdlib AST)",
    }


def write_baseline(root: str | Path, out_path: str | Path) -> dict:
    baseline = analyze_gaps(root)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text(json.dumps(baseline, indent=1, ensure_ascii=False), encoding="utf-8")
    return baseline


def check_ratchet(new: dict, old: dict) -> list[str]:
    """নতুন baseline পুরনো baseline-এর চেয়ে খারাপ হলে regression তালিকা।"""
    regressions: list[str] = []
    for key in ("duplicateBasenames", "sysPathMutations", "orphanModules"):
        if new["counts"][key] > old["counts"].get(key, 0):
            regressions.append(f"{key}: {old['counts'].get(key,0)} -> {new['counts'][key]}")
    return regressions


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


# ---------------------------------------------------------------- CLI
if __name__ == "__main__":
    import sys as _sys

    if "--self-test" in _sys.argv[1:]:
        raise SystemExit(0 if _self_test() else 1)
    import argparse as _ap
    _p = _ap.ArgumentParser(description="Adoption AST tools (Phase 0)")
    _sub = _p.add_subparsers(dest="cmd", required=True)
    _g = _sub.add_parser("graph"); _g.add_argument("root"); _g.add_argument("--out", default="graph.json")
    _b = _sub.add_parser("baseline"); _b.add_argument("root"); _b.add_argument("--out", default="architecture_gap_baseline.json")
    _b.add_argument("--check-against", default=None)
    _a = _p.parse_args()
    if _a.cmd == "graph":
        _gdata = write_graph(_a.root, _a.out)
        print("graph:", _gdata["metadata"])
    else:
        _bdata = write_baseline(_a.root, _a.out)
        print("baseline counts:", _bdata["counts"])
        if _a.check_against:
            import json as _json
            _old = _json.loads(Path(_a.check_against).read_text(encoding="utf-8"))
            _regs = check_ratchet(_bdata, _old)
            if _regs:
                print("RATCHET REGRESSION:", _regs); raise SystemExit(1)
            print("ratchet OK")
