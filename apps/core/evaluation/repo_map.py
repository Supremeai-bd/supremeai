"""Repo Map + AST graph.json generator (Phase 0)।

Aider-এর Tree-sitter Repo Map প্যাটার্নের stdlib-AST analogue:
পুরো repo না পড়ে কম টোকেনে কাঠামো বোঝা। SupremeAI-তে এর বাস্তব জায়গা:
  - ops/ci/sync_graph_to_memory.py (Tower-এর diagnose-ও এটাই চালাতে বলে)
  - output graph.json: Tower-এর codebase_graph_query / deep_diagnose graph layer পড়ে

এই module দুটো জিনিস বানায়:
  1) graph.json — nodes (file/symbol) + edges (defines/imports) + counts
  2) text Repo Map — imported-by গুরুত্ব অনুযায়ী সাজিয়ে token-budget-এ fit করা মানচিত্র
"""

from __future__ import annotations

# --- SupremeAI feature-flag pattern (agent_tool_policy-এর মতো: surface-এ flag চেক। ২০২৬-১২-২৯ audit P1 triage: default ON — শুধু explicit "0/false/no/off" বন্ধ করে) ---
import os as _os

FEATURE_FLAG = "SUPREMEAI_REPO_MAP_ENABLED"


def _feature_enabled() -> bool:
    return _os.environ.get(FEATURE_FLAG, "").strip().lower() not in ("0", "false", "no", "off")

import ast
import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from core.knowledge.context_compaction import estimate_tokens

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
        elif isinstance(node, ast.ImportFrom):
            if node.module:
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
    for p, fs in zip(files, parsed, strict=True):
        rel_parts = p.relative_to(root).with_suffix("").parts
        mod = ".".join(rel_parts)
        if mod.endswith(".__init__"):
            mod = mod[: -len(".__init__")]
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
    for p, fs in zip(files, parsed, strict=True):
        mod = ".".join(p.relative_to(root).with_suffix("").parts)
        if mod.endswith(".__init__"):
            mod = mod[: -len(".__init__")]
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
