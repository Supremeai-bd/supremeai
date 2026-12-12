#!/usr/bin/env python3
"""B2 shim inventory — re-measurement for issue #2074 (shim retirement Phase 2).

The issue forbids trusting the inventory number: "execution-time remeasure বাধ্যতামূলক".
This script is that remeasurement. It is read-only and import-free (AST + text scan),
so it can run in CI and in the PR's decision procedure.

Definition used (deliberately narrow, then widened on purpose):

  1. A *shim candidate* is a Python module that declares itself one — its module
     docstring carries a facade/bridge/re-export marker ("Facade — canonical
     implementation moved to …", "Compatibility bridge", "Re-export SSOT for …", …).
  2. It must actually BE a re-export surface: every top-level statement is an
     import (or a `__all__`/alias assignment). A module with real logic is never
     a shim, whatever its docstring says.
  3. *Refs* are the number of distinct in-repo files that import it — via
     `from <mod> import …`, `import <mod>` (dot or `from … import module` form),
     `importlib.import_module("<mod>")`, or the literal string "<mod>".

Usage:
    python scripts/ci/b2_shim_inventory.py                 # summary + buckets
    python scripts/ci/b2_shim_inventory.py --json          # machine-readable
    python scripts/ci/b2_shim_inventory.py --max-refs 2    # the #2074 ≤2-ref set
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess  # nosec B404 - list-argv git reads for provenance stamp only
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache",
             ".pytest_cache", ".ruff_cache", "build", "dist", ".tox", ".nox"}

MARKERS = re.compile(
    r"(facade\b|compatibility bridge|re-?export|shim\b|thin wrapper|"
    r"canonical implementation moved|deprecated\b.*\bimport)",
    re.IGNORECASE,
)
# Self-declaration must be in the module docstring, not in a comment about a test.
SELF_DECLARING = re.compile(
    r"(facade\b|compatibility\s+(bridge|shim|layer|module)|re-?exports?\b|"
    r"thin\s+(wrapper|bridge|shim)|canonical\s+implementation\s+moved|"
    r"deprecated\s+shim|shim\s*:)",
    re.IGNORECASE,
)


def _provenance(root: Path | None = None) -> dict:
    """#2120: SHA provenance + execution-time freshness stamp.

    একটি inventory-র সংখ্যা তখনই ভরসাযোগ্য যখন প্রমাণ থাকে কোন commit/tree-এ
    মাপা হলো এবং কখন মাপা হলো — পুরনো inventory কখনোই deletion decision
    নিতে পারবে না। Best-effort: git না থাকলেও টুল ক্র্যাশ করবে না, ঘাটতি স্পষ্ট
    থাকবে (null ফিল্ড)। subprocess-ই শেষ — মডিউল আগের মতোই third-party
    import-free (AST + text scan doctrine)।
    """
    prov: dict = {"head_sha": None, "head_ref": None,
                  "executed_at_utc": None, "tree_dirty": None}
    prov["executed_at_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    cwd = str(root or REPO)
    try:
        head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True,
                              text=True, check=False, cwd=cwd, timeout=10)  # nosec B603,B404
        if head.returncode == 0:
            prov["head_sha"] = head.stdout.strip() or None
        ref = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"],
                             capture_output=True, text=True, check=False,
                             cwd=cwd, timeout=10)  # nosec B603,B404
        if ref.returncode == 0:
            prov["head_ref"] = ref.stdout.strip() or None
        dirty = subprocess.run(["git", "status", "--porcelain"], capture_output=True,
                               text=True, check=False, cwd=cwd, timeout=10)  # nosec B603,B404
        if dirty.returncode == 0:
            prov["tree_dirty"] = bool(dirty.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        pass  # provenance হলো best-effort মেটাডেটা — measurement নিজে ব্যর্থ হবে না
    return prov


def rel(path: Path) -> str:
    return path.relative_to(REPO).as_posix()


def iter_py() -> list[Path]:
    out: list[Path] = []
    for path in REPO.rglob("*.py"):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        out.append(path)
    return out


def module_name(path: Path) -> str:
    parts = list(path.relative_to(REPO).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def is_reexport_only(tree: ast.Module) -> tuple[bool, list[str]]:
    """True when every top-level statement is import/`__all__`/alias plumbing."""
    allowed = (ast.Import, ast.ImportFrom, ast.Expr)
    names: list[str] = []
    saw_import = False
    for node in tree.body:
        if isinstance(node, allowed):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                saw_import = True
                for alias in node.names:
                    names.append(alias.asname or alias.name.split(".")[-1])
            continue
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if all(isinstance(t, ast.Name) and t.id == "__all__" for t in targets):
                continue
            # `Name = OtherName` alias plumbing is still a re-export surface.
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Name):
                names.append(getattr(node.targets[0], "id", ""))
                continue
            return False, names
        if isinstance(node, (ast.If, ast.Try)):  # `if TYPE_CHECKING:` / fallback-import guards
            continue
        return False, names
    return saw_import, names


@dataclass
class Shim:
    path: str
    module: str
    refs: int = 0
    referrers: list[str] = field(default_factory=list)
    doc_referrers: list[str] = field(default_factory=list)
    exported: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"path": self.path, "module": self.module, "refs": self.refs,
                "referrers": sorted(self.referrers),
                "doc_referrers": sorted(self.doc_referrers),
                "exported": self.exported}


def collect_shims() -> list[Shim]:
    shims: list[Shim] = []
    for path in iter_py():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        doc = ast.get_docstring(tree) or ""
        if not SELF_DECLARING.search(doc):
            continue
        ok, names = is_reexport_only(tree)
        if not ok:
            continue
        shims.append(Shim(path=rel(path), module=module_name(path), exported=names))
    return shims


# pytest.ini puts BOTH the repo root and `core/` on sys.path, so a module is
# importable under more than one name: `core.brain.api_router` AND
# `brain.api_router`. Missing the short form silently undercounts refs — and a
# refcount is exactly what decides "delete or keep", so it is measured honestly.
PATH_ROOTS = ("", "core")

DOC_SUFFIXES = {".md", ".json", ".mmd", ".txt", ".yaml", ".yml"}
CODE_SUFFIXES = {".py", ".ts", ".tsx", ".js", ".mjs", ".cjs", ".sh"}


def import_aliases(path: str) -> list[str]:
    """Every dotted name this file can be imported by (long + short form)."""
    p = Path(path)
    parts = list(p.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    aliases = {".".join(parts)}
    for root in PATH_ROOTS:
        prefix = list(Path(root).parts) if root else []
        if prefix and parts[: len(prefix)] == prefix:
            short = ".".join(parts[len(prefix):])
            if len(short.split(".")) > 1:  # a bare single module name is too noisy
                aliases.add(short)
    return sorted(aliases)


def _pkg_of(path: str) -> str:
    """Dotted package a file lives in (`pkg/__init__.py` itself counts as pkg)."""
    parts = list(Path(path).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    else:
        parts = parts[:-1]
    return ".".join(parts)


def relative_aliases(importer: str, text: str) -> set[str]:
    """Resolve `from .x import y` / `from ..pkg.x import y` against the importer.

    Relative imports are the form a refcount scanner most easily misses — and a
    missed ref means deleting a module another module still imports. Resolve
    level dots to the importer's package, exactly like Python does.
    """
    pkg = _pkg_of(importer)
    found: set[str] = set()
    for m in re.finditer(r"^\s*from\s+(\.+)([\w.]*)\s+import\b", text, re.MULTILINE):
        dots, rest = m.group(1), m.group(2)
        base = pkg.split(".") if pkg else []
        up = len(dots) - 1
        base = base[: len(base) - up] if up else base
        tail = [part for part in rest.split(".") if part]
        if tail:
            found.add(".".join(base + tail))
            found.add(".".join(base + tail + ["__init__"]))
    return found


def build_referrers(shims: list[Shim], corpus: dict[str, str]) -> None:
    shim_aliases = {shim.path: set(import_aliases(shim.path)) for shim in shims}
    relative_hits: dict[str, set[str]] = {shim.path: set() for shim in shims}
    for importer, text in corpus.items():
        if not importer.endswith(".py"):
            continue
        relative_hits_local = relative_aliases(importer, text)
        if not relative_hits_local:
            continue
        for shim in shims:
            if shim.path == importer:
                continue
            # `from .healing import ...` inside core/api/routes resolves to the
            # package's module; accept both `pkg.mod` and `pkg.mod.__init__` forms.
            if relative_hits_local & shim_aliases[shim.path]:
                relative_hits[shim.path].add(importer)
            # `importlib.import_module(".healing", package=__name__)` style —
            # dotted-string literals inside the shim's own package.
            elif Path(importer).parent == Path(shim.path).parent:
                stem = re.escape(Path(shim.path).stem)
                if re.search(rf"[\"']\.{stem}[\"']", text):
                    relative_hits[shim.path].add(importer)
    for shim in shims:
        patterns = []
        for alias in import_aliases(shim.path):
            mod = re.escape(alias)
            patterns += [
                re.compile(rf"^\s*from\s+{mod}(?:\.\w+)?\s+import\b", re.MULTILINE),
                re.compile(rf"^\s*import\s+{mod}(?:\s|$|,|\.)", re.MULTILINE),
                re.compile(rf"import_module\(\s*[\"']{mod}(?:\.\w+)?[\"']"),
                re.compile(rf"[\"']{mod}[\"']"),
            ]
        for other_path, text in corpus.items():
            if other_path == shim.path:
                continue
            if any(p.search(text) for p in patterns) or other_path in relative_hits[shim.path]:
                if other_path not in shim.referrers:
                    shim.referrers.append(other_path)
        code = [r for r in shim.referrers if Path(r).suffix in CODE_SUFFIXES]
        docs = [r for r in shim.referrers if Path(r).suffix in DOC_SUFFIXES]
        shim.refs = len(code)
        shim.doc_referrers = docs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="B2 re-export shim inventory (#2074)")
    ap.add_argument("--json", action="store_true", help="emit JSON")
    ap.add_argument("--max-refs", type=int, default=None,
                    help="only show shims with at most N referencing files")
    ap.add_argument("--fail-if-over", type=int, default=None,
                    help="exit 1 when the count of shims in the bucket exceeds N")
    ap.add_argument("--self-test", action="store_true",
                    help="exercise the detectors on synthetic fixtures (no repo state)")
    args = ap.parse_args(argv)

    if args.self_test:
        return _self_test()

    shims = collect_shims()
    corpus = {}
    for path in REPO.rglob("*"):
        if not path.is_file() or any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.suffix not in (CODE_SUFFIXES | DOC_SUFFIXES):
            continue
        if path.stat().st_size > 2_000_000:
            continue
        corpus[rel(path)] = path.read_text(encoding="utf-8", errors="replace")
    build_referrers(shims, corpus)
    shims.sort(key=lambda s: (s.refs, s.path))

    if args.max_refs is not None:
        shims = [s for s in shims if s.refs <= args.max_refs]

    # #2120: প্রতিটি রান তার নিজের SHA provenance + execution-time freshness
    # বহন করবে। JSON stdout shape অপরিবর্তিত (bare list — existing consumer
    # pin) — provenance যায় stderr-এ (machine-readable, আলাদা স্ট্রিম)।
    provenance = _provenance()
    if args.json:
        print(json.dumps(provenance), file=sys.stderr)
        print(json.dumps([s.as_dict() for s in shims], indent=2))
    else:
        print(f"PROVENANCE {json.dumps(provenance, ensure_ascii=False)}")
        buckets: dict[str, int] = {}
        for s in shims:
            key = "0 refs" if s.refs == 0 else "1 ref" if s.refs == 1 else "2 refs" if s.refs == 2 else ">2 refs"
            buckets[key] = buckets.get(key, 0) + 1
        print(f"B2 shim inventory — {len(shims)} re-export-only module(s) with a self-declared marker")
        for key in ("0 refs", "1 ref", "2 refs", ">2 refs"):
            if key in buckets:
                print(f"  {key:>8}: {buckets[key]}")
        print()
        for s in shims:
            print(f"  [{s.refs}] {s.path}")
            for ref in sorted(s.referrers):
                print(f"        ← {ref}")
            if s.doc_referrers:
                print(f"        (docs only: {len(s.doc_referrers)})")

    if args.fail_if_over is not None and len(shims) > args.fail_if_over:
        print(f"\nFAIL: {len(shims)} shim(s) in bucket > allowed {args.fail_if_over}", file=sys.stderr)
        return 1
    return 0




def _self_test() -> int:
    """Synthetic fixtures: prove each detector still fires (and still refuses).

    A refcount tool that silently stops counting is worse than none — it would
    green-light deleting a module that still has importers. Each case below pins
    one way that could happen: short-name imports (`core/` is on sys.path),
    relative imports, literal-string / dynamic consumers, and real logic being
    mistaken for a shim.
    """
    import tempfile

    global REPO
    failures: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "pkg" / "sub").mkdir(parents=True)
        (root / "pkg" / "__init__.py").write_text("")
        (root / "pkg" / "sub" / "__init__.py").write_text("")
        (root / "pkg" / "shim.py").write_text(
            '"""Compatibility bridge: re-export all from canonical."""\n'
            "from pkg.canonical import Thing  # noqa: F401\n"
            '__all__ = ["Thing"]\n'
        )
        (root / "pkg" / "canonical.py").write_text("class Thing: pass\n")
        (root / "pkg" / "logic.py").write_text(
            '"""Facade — canonical implementation moved here."""\nimport os\n\ndef real():\n    return 1\n'
        )
        (root / "pkg" / "long_name.py").write_text("from pkg.shim import Thing  # noqa: F401\n")
        (root / "pkg" / "sub" / "rel_user.py").write_text("from ..shim import Thing  # noqa: F401\n")
        (root / "pkg" / "short_name.py").write_text("import pkg.shim\n")
        (root / "a.js").write_text('const m = import("pkg.shim");\n')

        saved = REPO
        REPO = root
        try:
            ok, names = is_reexport_only(ast.parse((root / "pkg" / "shim.py").read_text()))
            if not ok or "Thing" not in names:
                failures.append("re-export detector missed a pure re-export module")
            if is_reexport_only(ast.parse((root / "pkg" / "logic.py").read_text()))[0]:
                failures.append("re-export detector accepted a module with real logic")

            aliases = import_aliases("core/brain/api_router.py")
            if "brain.api_router" not in aliases:
                failures.append(f"short (core/ sys.path) alias missing: {aliases}")

            rel = relative_aliases("pkg/sub/rel_user.py", (root / "pkg" / "sub" / "rel_user.py").read_text())
            if "pkg.shim" not in rel:
                failures.append(f"relative import not resolved: {rel}")

            corpus = {
                p.relative_to(root).as_posix(): p.read_text()
                for p in root.rglob("*")
                if p.is_file() and p.suffix in (CODE_SUFFIXES | DOC_SUFFIXES)
            }
            found = Shim(path="pkg/shim.py", module="pkg.shim")
            build_referrers([found], corpus)
            for expected in ("pkg/long_name.py", "pkg/sub/rel_user.py", "pkg/short_name.py", "a.js"):
                if expected not in found.referrers:
                    failures.append(f"referrer missed: {expected} (got {found.referrers})")
        finally:
            REPO = saved

    if failures:
        for f in failures:
            print(f"  FAIL: {f}", file=sys.stderr)
        return 1
    print("b2_shim_inventory self-test: all detectors fire (re-export, aliases, relative, string)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
