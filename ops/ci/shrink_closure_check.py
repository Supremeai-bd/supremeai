"""shrink_closure_check.py — import-graph closure proof for shrink batches.

Why this exists: a string-pattern closure check (basename/path substrings)
produced false "dead" verdicts — it missed sibling bare imports
(``from claim_order import ...``), ``lib.``-prefixed imports (``ops/`` on
sys.path), relative imports (``from . import x``), lazy imports inside
functions, ``.github/scripts/`` intermediaries, shell-script executors,
pre-commit entries and constitution references. This harness instead
builds a real import graph (AST + literal ``.py`` string edges + shell
execution edges), seeds it from every entrypoint registry (workflows,
actions, Makefiles, manual_tools, pre-commit, constitution, AGENTS/config),
and reports ops scripts with NO import path from any seed.

Modes:
  --dead              list closure-dead ops scripts (+ their test referrers)
  --def-count         count test functions (sync+async), total and excl. tests/ci
  --check             fail if def-count < baseline or NEW dead scripts appear
  --write-baseline    (re)write the baseline JSON (defs + known-dead list)
  --json              machine-readable payload

Baseline default: docs/audit/2026-12-30-shrink_baseline.json
Exit: 0 ok, 1 invariant violation, 2 usage/environment error.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASELINE_DEFAULT = "docs/audit/2026-12-30-shrink_baseline.json"
SPECIAL_ROOTS = ("ops/ci", "ops/lib", "ops/ops", "ops", "ops/agents",
                 "ops/monitoring", "ops/advanced_analysis")


def _tracked() -> list[str]:
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files"],
                         capture_output=True, text=True, timeout=120)
    if out.returncode != 0:
        raise RuntimeError(f"git ls-files failed: {out.stderr[:200]}")
    return [ln for ln in out.stdout.splitlines() if ln]


def _read(rel: str) -> str:
    try:
        return (ROOT / rel).read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def _imports_from_text(text: str) -> list[tuple[str, int]]:
    """(module, level) pairs from AST; regex fallback on SyntaxError."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return [(m, 0) for m in re.findall(
            r"(?m)^[ \t]*(?:from|import)[ \t]+([\w.]+)", text)]
    found: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend((a.name, 0) for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            found.append((mod, node.level))
            for a in node.names:
                if a.name != "*":
                    found.append(((mod + "." + a.name) if mod else a.name,
                                  node.level))
    return found


def _resolve(importer_rel: str, module: str, level: int,
             known: set[str]) -> str | None:
    if not module:
        return None
    parts = module.split(".")
    bases: list[Path] = []
    imp_dir = (ROOT / importer_rel).parent
    if level > 0:
        base = imp_dir
        for _ in range(level - 1):
            base = base.parent
        bases.append(base)
    cur = imp_dir
    while True:
        bases.append(cur)
        if cur == ROOT or cur.parent == cur:
            break
        cur = cur.parent
    if len(parts) == 1:
        bases.extend(ROOT / r for r in SPECIAL_ROOTS)
        ops_root = ROOT / "ops"
        if ops_root.is_dir():
            bases.extend(sorted(p for p in ops_root.iterdir() if p.is_dir()))
    for b in bases:
        for cand in ("/".join(parts) + ".py",
                     "/".join(parts) + "/__init__.py"):
            rel = os.path.relpath(b / cand, ROOT)
            if rel in known:
                return rel
    return None


_PYSTR = re.compile(r"""['\"]([\w./-]+\.py)['\"]""")
_SH_PY = re.compile(r"python3?\s+([^\s;|&]+\.py)")
_SH_IMP = re.compile(r"(?m)^[ \t]*(?:from|import)[ \t]+([\w.]+)")


def build_graph(files: list[str]) -> dict[str, set[str]]:
    known = set(files)
    edges: dict[str, set[str]] = {f: set() for f in files}
    for f in files:
        if not f.endswith((".py", ".sh")):
            continue
        text = _read(f)
        mods: list[tuple[str, int]] = []
        if f.endswith(".py"):
            mods = _imports_from_text(text)
            for m in _PYSTR.findall(text):
                cand = None
                rel_root = os.path.normpath(m).replace("\\", "/")
                if rel_root in known:
                    cand = rel_root
                else:
                    rel_imp = os.path.normpath(
                        os.path.join(os.path.dirname(f), m)).replace("\\", "/")
                    if rel_imp in known:
                        cand = rel_imp
                    else:
                        hits = [k for k in known
                                if os.path.basename(k) == os.path.basename(m)]
                        if len(hits) == 1:
                            cand = hits[0]
                if cand:
                    edges[f].add(cand)
        else:
            mods = [(m, 0) for m in _SH_IMP.findall(text)]
            for m in _SH_PY.findall(text):
                rel = os.path.normpath(m).replace("\\", "/")
                if rel in known:
                    edges[f].add(rel)
                else:
                    t = _resolve(f, rel[:-3].replace("/", "."), 0, known)
                    if t:
                        edges[f].add(t)
        for mod, level in mods:
            t = _resolve(f, mod, level, known)
            if t and t != f:
                edges[f].add(t)
    return edges


def _patterns(rel: str) -> set[str]:
    noext = rel[:-3] if rel.endswith(".py") else rel
    return {os.path.basename(rel), noext, noext.replace("/", ".")}


def seed_nodes(files: list[str]) -> set[str]:
    corpus_files = [f for f in files
                    if f.startswith((".github/workflows/", ".github/actions/",
                                     "config/"))
                    or f in ("docs/runbooks/manual_tools.yml",
                             ".pre-commit-config.yaml",
                             ".github/constitution/rules.yml", "AGENTS.md")
                    or os.path.basename(f).lower() in
                    ("makefile", "gnumakefile", "justfile")]
    corpus = "\n".join(_read(f) for f in corpus_files)
    seeds = set()
    for f in files:
        if f.endswith((".py", ".sh")) and any(p in corpus
                                              for p in _patterns(f)):
            seeds.add(f)
    return seeds


def closure_dead(files: list[str], edges: dict[str, set[str]]) -> list[str]:
    live = seed_nodes(files)
    stack = list(live)
    while stack:
        cur = stack.pop()
        for tgt in edges.get(cur, ()):
            if tgt not in live:
                live.add(tgt)
                stack.append(tgt)
    return sorted(f for f in files
                  if f.startswith("ops/") and f.endswith(".py")
                  and f not in live)


def test_referrers(dead: list[str],
                   edges: dict[str, set[str]]) -> dict[str, list[str]]:
    rev: dict[str, list[str]] = {}
    for src, tgts in edges.items():
        if "/tests/" in src or src.startswith("tests/") or \
                os.path.basename(src).startswith("test_"):
            for t in tgts:
                rev.setdefault(t, []).append(src)
    return {d: sorted(rev.get(d, [])) for d in dead}


def def_counts(files: list[str]) -> tuple[int, int]:
    pat = re.compile(r"(?m)^[ \t]*(?:async[ \t]+)?def test_\w+")
    total = excl = 0
    for f in files:
        b = os.path.basename(f)
        if not f.endswith(".py") or not (b.startswith("test_")
                                         or b.endswith("_test.py")):
            continue
        n = len(pat.findall(_read(f)))
        total += n
        if not f.startswith("tests/ci/"):
            excl += n
    return total, excl


def _baseline_path(arg: str | None) -> Path:
    return (ROOT / arg) if arg else (ROOT / BASELINE_DEFAULT)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    g = ap.add_mutually_exclusive_group(required=False)
    g.add_argument("--dead", action="store_true",
                   help="list closure-dead ops scripts")
    g.add_argument("--def-count", action="store_true",
                   help="print test-function counts")
    g.add_argument("--check", action="store_true",
                   help="fail if def-count < baseline or new dead appear")
    g.add_argument("--write-baseline", action="store_true",
                   help="(re)write baseline JSON from current tree")
    ap.add_argument("--baseline", default=None,
                    help=f"baseline JSON path (default {BASELINE_DEFAULT})")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    try:
        files = _tracked()
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    edges = build_graph(files)
    dead = closure_dead(files, edges)
    refs = test_referrers(dead, edges)
    total, excl = def_counts(files)
    dead_rows = [{"path": d, "lines": len(_read(d).splitlines()),
                  "test_refs": refs.get(d, [])} for d in dead]
    payload = {"def_total": total, "def_excl_tests_ci": excl,
               "dead_count": len(dead),
               "dead_lines": sum(r["lines"] for r in dead_rows),
               "dead": dead_rows}

    if args.write_baseline:
        bp = _baseline_path(args.baseline)
        bp.parent.mkdir(parents=True, exist_ok=True)
        bp.write_text(json.dumps({
            "def_total": total, "def_excl_tests_ci": excl,
            "dead_ops": sorted(dead),
            "note": "Shrink Batch-0 baseline (AST import-graph closure). "
                    "Regenerate with: python3 ops/ci/shrink_closure_check.py "
                    "--write-baseline",
        }, indent=1) + "\n", encoding="utf-8")
        print(f"baseline written: {bp.relative_to(ROOT)} "
              f"(defs={total}, dead={len(dead)})")
        return 0

    if args.check:
        bp = _baseline_path(args.baseline)
        if not bp.exists():
            print(f"error: baseline missing: {bp.relative_to(ROOT)} "
                  "(run --write-baseline)", file=sys.stderr)
            return 2
        base = json.loads(bp.read_text(encoding="utf-8"))
        problems = []
        if total < int(base.get("def_total", 0)):
            problems.append(f"def_total dropped {base.get('def_total')} -> {total}")
        if excl < int(base.get("def_excl_tests_ci", 0)):
            problems.append(
                f"def_excl_tests_ci dropped {base.get('def_excl_tests_ci')} -> {excl}")
        known_dead = set(base.get("dead_ops", []))
        new_dead = sorted(set(dead) - known_dead)
        if new_dead:
            problems.append(f"new closure-dead scripts: {new_dead}")
        if args.json:
            print(json.dumps({**payload, "ok": not problems,
                              "problems": problems}))
        elif problems:
            for p in problems:
                print(f"FAIL: {p}")
        else:
            print(f"OK: defs={total} (excl-ci={excl}), "
                  f"dead={len(dead)} (all baselined)")
        return 1 if problems else 0

    if args.json or args.dead or args.def_count:
        if args.json:
            print(json.dumps(payload))
        elif args.def_count:
            print(f"def_total={total} def_excl_tests_ci={excl}")
        else:
            for r in dead_rows:
                t = ",".join(r["test_refs"]) or "-"
                print(f"{r['path']} | {r['lines']} lines | tests: {t}")
            print(f"dead_count={len(dead)} dead_lines={payload['dead_lines']}")
        return 0

    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
