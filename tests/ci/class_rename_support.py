"""Shared support for the #1102 class-rename contract tests.

বাংলা: #1102 সিরিজের প্রতিটি rename-টেস্ট (Finding, Evidence, ReportGenerator, ...)
একই AST-স্ক্যান কোড কপি করছিল — যা duplicate-regression guard-কে বারবার লাল করে এবং
প্রতিটি নতুন rename-PR-কে আটকে দেয়। এক জায়গায় রাখা হলো (SSOT), যাতে নতুন rename-টেস্ট
শুধু নিজের RENAMED-তালিকা ও ডোমেইন-নির্দিষ্ট assertion লেখে।
"""

from __future__ import annotations

import ast
from collections.abc import Iterable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SKIP_PARTS = frozenset({
    "__pycache__", ".git", "node_modules", "dist", "build", "target",
    "venv", ".venv", "gen", "out", "tests", "generated",
})


def classes_in(rel: str) -> set[str]:
    """Names of every class declared (at any depth) in the repo-relative module."""
    tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
    return {node.name for node in ast.walk(tree) if isinstance(node, ast.ClassDef)}


def modules_declaring(class_name: str) -> list[str]:
    """Repo-relative paths of every non-test module that declares ``class_name``."""
    found: list[str] = []
    for path in ROOT.rglob("*.py"):
        if any(part in SKIP_PARTS for part in path.parts):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, OSError, ValueError):
            continue
        if any(isinstance(node, ast.ClassDef) and node.name == class_name for node in ast.walk(tree)):
            found.append(path.relative_to(ROOT).as_posix())
    return sorted(found)


def cross_imports(modules: Iterable[str]) -> list[tuple[str, str]]:
    """(importer, imported) pairs where one renamed module imports another by stem.

    The justification for renaming instead of merging is that the modules are
    independent; any pair returned here is the signal to reconsider consolidating.
    """
    rels = list(modules)
    pairs: list[tuple[str, str]] = []
    for rel in rels:
        src = (ROOT / rel).read_text(encoding="utf-8")
        for other in rels:
            if other != rel and f"from {Path(other).stem} import" in src:
                pairs.append((rel, other))
    return pairs
