"""TypeScript/JS Repo Map + definition lookup (Aider Repo Map-এর TS analogue)।

Python-এর জন্য repo_map.py আছে; public frontend (supremeai-public) হলো TS/React,
তাই সেখানকার কাঠামো বোঝার জন্য এই module: export/function/class/interface/component
symbol তুলে graph বানায় এবং symbol-এর definition কোথায় তা খুঁজে দেয় (LSP-ধাঁচের lookup)।

Tree-sitter ছাড়া typed-AST parse হয় না — তাই এটি regex-ভিত্তিক হালকা extractor
(prototype-এর জন্য যথেষ্ট; production-এ tree-sitter provider একই interface-এ বসবে)।
"""

from __future__ import annotations

# --- SupremeAI feature-flag pattern (agent_tool_policy-এর মতো: surface-এ flag চেক। ২০২৬-১২-২৯ audit P1 triage: default ON — শুধু explicit "0/false/no/off" বন্ধ করে) ---
import os as _os

FEATURE_FLAG = "SUPREMEAI_TS_REPO_MAP_ENABLED"


def _feature_enabled() -> bool:
    return _os.environ.get(FEATURE_FLAG, "").strip().lower() not in ("0", "false", "no", "off")

import re
from collections import Counter
from pathlib import Path

from core.knowledge.context_compaction import estimate_tokens

TS_SUFFIXES = {".ts", ".tsx", ".js", ".jsx"}
SKIP_DIRS = {"node_modules", "dist", "build", ".git", "__pycache__"}

_EXPORT_RE = re.compile(
    r"^\s*export\s+(?:default\s+)?(?:async\s+)?(?:function|class|const|let|interface|type|enum)\s+([A-Za-z_$][\w$]*)",
    re.M,
)
_DECL_RE = re.compile(
    r"^\s*(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\("
    r"|^\s*class\s+([A-Za-z_$][\w$]*)"
    r"|^\s*interface\s+([A-Za-z_$][\w$]*)",
    re.M,
)
_IMPORT_RE = re.compile(r"""from\s+['"]([^'"]+)['"]|import\s+['"]([^'"]+)['"]""")


def iter_ts_files(root: str | Path) -> list[Path]:
    root = Path(root)
    return [p for p in sorted(root.rglob("*"))
            if p.is_file() and p.suffix in TS_SUFFIXES
            and not any(part in SKIP_DIRS for part in p.parts)]


def _line_of(text_before: str) -> int:
    return text_before.count("\n") + 1


def extract_symbols(path: Path, root: Path) -> tuple[list[str], list[str]]:
    """(symbols_with_line, import_sources) ফেরত দেয়।"""
    text = path.read_text(encoding="utf-8", errors="ignore")
    symbols: list[str] = []
    seen: set[str] = set()
    for m in _EXPORT_RE.finditer(text):
        name = m.group(1)
        key = f"{name}:{_line_of(text[:m.start()])}"
        if key not in seen:
            seen.add(key)
            symbols.append(key)
    for m in _DECL_RE.finditer(text):
        name = next(g for g in m.groups() if g)
        key = f"{name}:{_line_of(text[:m.start()])}"
        if key not in seen:
            seen.add(key)
            symbols.append(key)
    imports = [a or b for a, b in _IMPORT_RE.findall(text)]
    return symbols, imports


def build_ts_graph(root: str | Path) -> dict:
    root = Path(root)
    files = iter_ts_files(root)
    nodes, edges, definitions = [], [], {}
    for p in files:
        rel = str(p.relative_to(root))
        nodes.append({"id": f"file:{rel}", "type": "file", "path": rel, "name": rel})
        symbols, _imports = extract_symbols(p, root)
        for sym in symbols:
            nodes.append({"id": f"symbol:{rel}:{sym}", "type": "symbol", "path": rel, "name": sym})
            edges.append({"source": f"file:{rel}", "target": f"symbol:{rel}:{sym}", "type": "defines"})
            sym_name = sym.rsplit(":", 1)[0]
            definitions.setdefault(sym_name, []).append({"path": rel, "symbol": sym})
    return {
        "metadata": {"indexed": bool(nodes), "nodesCount": len(nodes), "edgesCount": len(edges),
                     "fileCount": len(files), "generatedBy": "supremeai-adoption ts_repo_map (regex)"},
        "nodes": nodes,
        "edges": edges,
        "definitions": definitions,
    }


def find_definitions(root: str | Path, symbol: str) -> list[dict]:
    """LSP definition-ধাঁচের lookup: symbol কোথায় সংজ্ঞায়িত।"""
    graph = build_ts_graph(root)
    return graph["definitions"].get(symbol, [])


def render_ts_repo_map(root: str | Path, max_tokens: int = 2_000) -> str:
    root = Path(root)
    files = iter_ts_files(root)
    per_file = []
    import_counter: Counter[str] = Counter()
    parsed = {}
    for p in files:
        symbols, imports = extract_symbols(p, root)
        rel = str(p.relative_to(root))
        parsed[rel] = symbols
        for imp in imports:
            import_counter[imp] += 1
            per_file.append(rel)
    # গুরুত্ব: নিজের নামে কতবার import হয় + নিজের symbol সংখ্যা (সরল rank)
    def score(rel: str) -> int:
        stem = Path(rel).stem
        return import_counter.get(stem, 0) * 10 + len(parsed.get(rel, []))

    ranked = sorted(parsed.keys(), key=lambda r: -score(r))
    lines = [f"# TS Repo Map — {len(files)} files (token budget {max_tokens})"]
    for rel in ranked:
        line = f"{rel}  {', '.join(parsed[rel][:10])}".rstrip()
        if estimate_tokens("\n".join(lines + [line])) > max_tokens:
            lines.append("… (budget শেষ)")
            break
        lines.append(line)
    return "\n".join(lines)
