#!/usr/bin/env python3
"""Impact-based test selection — changed files → affected tests (stdlib AST)।

বাংলা (adoption roadmap Phase 2): পুরো test battery প্রতিটা PR-এ চালানো সবচেয়ে
বড় CI খরচ। এই tool changed Python files-এর reverse import closure বের করে
শুধু প্রভাবিত test files তালিকায় দেয় — `git diff` + AST import graph (repo_map-এর
একই ধারণা, এখানে standalone ও হালকা)। Full-suite nightly অপরিবর্তিত থাকে;
selection শুধু PR-লেনের গতি বাড়ায়।

ব্যবহার:
    python ops/ci/select_tests.py --files apps/core/x.py ops/ci/y.py
    python ops/ci/select_tests.py --git-diff origin/main
আউটপুট: প্রতি লাইনে একটা test file path (sorted)। কোনো match না হলে খালি output
— caller-এর সিদ্ধান্ত তখন full suite চালানো (fail-open নয়, স্পষ্ট)।
"""

from __future__ import annotations

import argparse
import ast
import subprocess  # nosec B404 - fixed argv, no shell
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# import resolve-এর candidate roots: repo layouts অনুযায়ী (apps.core.*, core.*, ops.*)
_CANDIDATE_ROOTS = [".", "apps", "apps/core", "apps/gateway", "ops", "infra/tiny-brain-distill"]
_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".next"}
_MAX_FILES = 20000


def _is_test_file(path: Path) -> bool:
    return "tests" in path.parts or path.name.startswith("test_") or path.name.endswith("_test.py")


def _resolve_import(name: str, root: Path) -> Path | None:
    rel = name.replace(".", "/")
    for cand in _CANDIDATE_ROOTS:
        base = root / cand
        for candidate in (base / f"{rel}.py", base / rel / "__init__.py"):
            if candidate.is_file():
                return candidate.resolve()
    return None


def _imports_of(path: Path, root: Path) -> set[Path]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
    except (OSError, SyntaxError):
        return set()
    found: set[Path] = set()
    package_parts = list(path.relative_to(root).with_suffix("").parts)[:-1]
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package_parts[: len(package_parts) - (node.level - 1)] if node.level > 1 else package_parts
                prefix = ".".join(base + ([node.module] if node.module else []))
                names = [prefix] if prefix else []
            elif node.module:
                names = [node.module]
        for name in names:
            resolved = _resolve_import(name, root)
            if resolved is not None and resolved != path.resolve():
                found.add(resolved)
    return found


def build_reverse_graph(root: Path, py_files: list[Path]) -> dict[Path, set[Path]]:
    """imported-file → importers (reverse edges), resolved in-tree edges only।"""
    reverse: dict[Path, set[Path]] = {}
    for path in py_files:
        for target in _imports_of(path, root):
            reverse.setdefault(target, set()).add(path.resolve())
    return reverse


def reverse_closure(reverse: dict[Path, set[Path]], changed: list[Path]) -> set[Path]:
    """changed files থেকে reverse-import transitive closure (bounded BFS)।"""
    seen: set[Path] = set()
    stack = [c.resolve() for c in changed]
    while stack:
        node = stack.pop()
        if node in seen:
            continue
        seen.add(node)
        stack.extend(reverse.get(node, ()))
        if len(seen) > _MAX_FILES:
            break
    return seen


def select_tests(changed: list[str], root: Path = ROOT) -> list[str]:
    """changed (repo-relative paths) → আক্রান্ত test files (sorted, repo-relative)।"""
    py_files = _tracked_py_files(root)
    changed_paths = [p for p in (root / c for c in changed) if p.suffix == ".py"]
    if not changed_paths:
        return []
    reverse = build_reverse_graph(root, py_files)
    closure = reverse_closure(reverse, changed_paths)
    selected = sorted(
        str(p.relative_to(root)) for p in closure if _is_test_file(p.relative_to(root))
    )
    return selected


def _tracked_py_files(root: Path) -> list[Path]:
    proc = subprocess.run(  # nosec B603 - fixed argv
        ["git", "ls-files", "*.py"], cwd=root, capture_output=True, text=True, timeout=120, check=False
    )
    if proc.returncode == 0 and proc.stdout.strip():
        return [(root / line).resolve() for line in proc.stdout.splitlines() if line.strip()]
    fallback: list[Path] = []
    for base in ("apps", "ops", "tests", "infra"):
        for path in (root / base).rglob("*.py"):
            if not (set(path.parts) & _SKIP_DIRS):
                fallback.append(path.resolve())
    return fallback[:_MAX_FILES]


def _changed_from_git(ref: str, root: Path) -> list[str]:
    proc = subprocess.run(  # nosec B603 - fixed argv
        ["git", "diff", "--name-only", ref], cwd=root, capture_output=True, text=True, timeout=120, check=False
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git diff failed: {proc.stderr.strip()[:200]}")
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def _self_test() -> int:
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "pkg").mkdir()
        (root / "pkg" / "a.py").write_text("def f():\n    return 1\n", encoding="utf-8")
        (root / "pkg" / "b.py").write_text("from pkg.a import f\n\ndef g():\n    return f()\n", encoding="utf-8")
        (root / "pkg" / "unrelated.py").write_text("X = 1\n", encoding="utf-8")
        tests = root / "tests"
        tests.mkdir()
        (tests / "test_a.py").write_text("from pkg.a import f\n", encoding="utf-8")
        (tests / "test_b.py").write_text("from pkg.b import g\n", encoding="utf-8")
        (tests / "test_unrelated.py").write_text("from pkg.unrelated import X\n", encoding="utf-8")
        # git ls-files নেই এমন tmp tree-তেও চলুক: tracked অনুমান fallback rglob
        py_files = [p.resolve() for p in root.rglob("*.py")]
        reverse = build_reverse_graph(root, py_files)
        closure = reverse_closure(reverse, [root / "pkg" / "a.py"])
        selected = {p.name for p in closure if _is_test_file(p.relative_to(root))}
    ok = selected == {"test_a.py", "test_b.py"}
    print("select_tests self-test:", "OK" if ok else f"FAIL got={sorted(selected)}")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Select tests affected by changed files")
    parser.add_argument("--files", nargs="*", default=[], help="changed repo-relative files")
    parser.add_argument("--git-diff", metavar="REF", default="", help="changed files vs REF (git diff --name-only)")
    parser.add_argument("--self-test", action="store_true", help="run built-in smoke checks and exit")
    args = parser.parse_args(argv)

    if args.self_test:
        return _self_test()
    try:
        changed = list(args.files)
        if args.git_diff:
            changed += _changed_from_git(args.git_diff, ROOT)
    except RuntimeError as exc:
        print(f"select_tests error: {exc}", file=sys.stderr)
        return 2
    for test_file in select_tests(changed):
        print(test_file)
    return 0


if __name__ == "__main__":
    sys.exit(main())
