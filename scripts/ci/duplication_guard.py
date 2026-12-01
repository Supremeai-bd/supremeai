#!/usr/bin/env python3
"""
scripts/ci/duplication_guard.py — permanent guards against re-introducing the
duplication classes found in the 2026-12-01 root audit (Issues #1085, #1102).

WHY THIS IS NOT A ONE-TIME FIX
    The audit found 245 class names defined in more than one production file,
    eight path-mirrored modules, and five incompatible `HealthStatus` enums.
    Fixing them by hand fixes today. These guards make the *classes* impossible
    to re-introduce, so the same shape cannot come back tomorrow.

THE FOUR GUARDS
    line-endings      CRLF/LF mixing. `diff` calls a CRLF-vs-LF pair 100%
                        changed while the true difference is a dozen lines —
                        and jscpd sees them as different files, so the
                        duplicate detector goes blind. (See --explain.)
    class-names       One class name defined in N>1 production files, with a
                        frozen baseline that may only fall.
    enum-vocabulary   The same enum name whose VALUE SETS disagree across
                        files — the `HealthStatus` / `TaskType` defect class.
    mirrors           Files whose content is near-identical across directories
                        but which are NOT registered in mirror_registry.json.
    report            Regenerate docs/generated/duplication_registry.md —
                        automated documentation of every known duplicate.

DESIGN
    Ratchet, not big-bang. Every counter is frozen at its measured value and
    may only decrease. A guard that fails on 245 pre-existing violations would
    be disabled on day one; a guard that fails on the 246th works forever.

    Pure decision cores + injected file lists, so every rule is replayable
    offline with zero network (house pattern: #2344/#621).

USAGE
    python scripts/ci/duplication_guard.py --all
    python scripts/ci/duplication_guard.py --guard line-endings --explain
    python scripts/ci/duplication_guard.py --guard class-names --json
    python scripts/ci/duplication_guard.py --guard report --write
    python scripts/ci/duplication_guard.py --self-test

EXIT  0 = clean · 1 = violation · 2 = usage/IO error
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys
import hashlib
import difflib
from collections import Counter, defaultdict
from pathlib import Path

# ── Configuration ───────────────────────────────────────────────────────────

SCAN_ROOTS = ("core", "gateway", "browser", "infrastructure", "scripts", "skills")
SKIP_DIRS = {
    "__pycache__", ".git", "node_modules", "dist", "build", "target",
    "venv", ".venv", "gen", "out", "tests", "test", ".pytest_cache",
}
# A class name re-used inside tests (Fake*, TestHelpers) is idiomatic, not a defect.
TEST_NAME_RE = re.compile(r"^(Fake|Mock|Stub|Dummy|Test|_Test)")
BASELINE_PATH = Path("scripts/ops/duplication_baseline.json")
REGISTRY_PATH = Path("docs/generated/duplication_registry.md")
MIRROR_REGISTRY = Path("scripts/ci/mirror_registry.json")

# Files legitimately allowed to repeat a class name (protocol/interface mirrors,
# versioned migrations, provider adapters with a shared shape).
CLASS_ALLOWLIST: dict[str, set[str]] = {
    "ResponseFormat": {"core/tools/mcp/"},          # MCP tool response envelopes
    "InputSanitizer": {"core/security/"},           # pending #1098 consolidation
}


def iter_py(roots=SCAN_ROOTS, base: Path = Path(".")) -> list[Path]:
    out: list[Path] = []
    for r in roots:
        p = base / r
        if not p.is_dir():
            continue
        for f in p.rglob("*.py"):
            if any(part in SKIP_DIRS for part in f.parts):
                continue
            out.append(f)
    return sorted(out)


def rel(p: Path, base: Path = Path(".")) -> str:
    try:
        return str(p.relative_to(base)).replace(os.sep, "/")
    except ValueError:
        return str(p).replace(os.sep, "/")


# ── Guard 1: line endings ───────────────────────────────────────────────────

def scan_line_endings(files: list[Path], base: Path = Path(".")) -> dict:
    """Detect CRLF, lone CR, mixed endings, and missing final newline.

    Mixed endings inside ONE file are the worst case: every tool downstream
    disagrees about what changed.
    """
    crlf, mixed, lone_cr, no_final_nl = [], [], [], []
    for f in files:
        try:
            raw = f.read_bytes()
        except OSError:
            continue
        if not raw:
            continue
        n_crlf = raw.count(b"\r\n")
        n_lf = raw.count(b"\n") - n_crlf
        n_cr = raw.count(b"\r") - n_crlf
        if n_cr:
            lone_cr.append(rel(f, base))
        if n_crlf and n_lf:
            mixed.append((rel(f, base), n_crlf, n_lf))
        elif n_crlf:
            crlf.append(rel(f, base))
        if not raw.endswith(b"\n"):
            no_final_nl.append(rel(f, base))
    return {
        "crlf_only": crlf,
        "mixed": mixed,
        "lone_cr": lone_cr,
        "no_final_newline": no_final_nl,
        "counts": {
            "crlf_only": len(crlf),
            "mixed": len(mixed),
            "lone_cr": len(lone_cr),
            "no_final_newline": len(no_final_nl),
        },
    }


def explain_line_endings() -> str:
    return """\
THE `diff` 100% / `similarity` 0.98 MYSTERY — SOLVED
=====================================================

A CRLF-vs-LF pair of the SAME file. Nothing else differs.

    core/    225 lines, each ending  \\r\\n   (Windows)
    gateway/ 225 lines, each ending  \\n      (Unix)
    ------------------------------------------------
    the ONLY difference is 225 '\\r' characters

Three tools, three different answers — and only one is right:

  MEASURE              ANSWER    WHY
  -------------------  --------  -------------------------------------------
  `diff` (line-based)  100%      every line's terminator differs, so every
                                 line is reported as changed
  `zip()` position     89%       one inserted line shifts every later pair;
                                 position-based comparison is not alignment
  SequenceMatcher      0.965     true, alignment-aware ratio
    .ratio()
  SequenceMatcher      12        the ACTUAL changed line count
    .get_opcodes()

`quick_ratio()` (character multiset) would say ~0.999: 225 '\\r' out of
~18 000 characters is 1.2%.

WHY IT MATTERS BEYOND COSMETICS
  • `detect_new_duplicates.py` (jscpd) compares at BYTE level. A CRLF-vs-LF
    pair is two different files, so the duplicate detector goes BLIND —
    exactly why eight mirrored modules survived unnoticed.
  • Reviewers see "the whole file changed" and approve or reject on noise.
  • Merge conflicts appear on every unrelated edit.

THE PERMANENT FIX
  1. `.gitattributes`  ->  `* text=auto eol=lf`
  2. `git add --renormalize .`   (one-time, in a dedicated commit)
  3. This guard fails CI if a CRLF-only or mixed-ending file returns.

VERIFY ANY PAIR YOURSELF
  diff <(tr -d '\\r' < a) <(tr -d '\\r' < b)      # real difference
  file a b                                         # what the tools see
"""


# ── Guard 2: duplicate class names ──────────────────────────────────────────

def _classes_in(path: Path) -> list[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except (SyntaxError, OSError):
        return []
    return [n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]


def scan_class_names(files: list[Path], base: Path = Path(".")) -> dict[str, list[str]]:
    """Map class name -> production files that define it (test fakes excluded)."""
    where: dict[str, list[str]] = defaultdict(list)
    for f in files:
        r = rel(f, base)
        if "/tests/" in r or "/test/" in r or Path(r).name.startswith("test_"):
            continue
        for name in _classes_in(f):
            if TEST_NAME_RE.match(name):
                continue
            where[name].append(r)
    return {k: sorted(v) for k, v in where.items() if len(v) > 1}


def _allowed(name: str, paths: list[str]) -> bool:
    prefixes = CLASS_ALLOWLIST.get(name)
    return bool(prefixes) and all(any(p.startswith(x) for x in prefixes) for p in paths)


def check_class_names(where: dict[str, list[str]], baseline: dict) -> list[str]:
    violations: list[str] = []
    live = {k: v for k, v in where.items() if not _allowed(k, v)}
    frozen = set(baseline.get("duplicate_class_names", []))
    ceiling = baseline.get("counts", {}).get("duplicate_class_names")

    new = sorted(set(live) - frozen)
    for name in new:
        violations.append(
            f"NEW duplicate class name '{name}' in {len(live[name])} files: "
            f"{live[name]} — reuse the existing definition or add it to "
            f"CLASS_ALLOWLIST with a reason"
        )
    if ceiling is not None and len(live) > ceiling:
        violations.append(
            f"duplicate class-name count grew: {len(live)} > baseline {ceiling}"
        )
    return violations


# ── Guard 3: enum vocabulary divergence ─────────────────────────────────────

def scan_enums(files: list[Path], base: Path = Path(".")) -> dict[str, dict]:
    """Map enum class name -> {file: {member values}} for cross-file comparison.

    Catches the `HealthStatus` defect: the same enum name with different value
    sets (and different CASE) in different modules, so `status == "healthy"`
    never matches `"HEALTHY"`.
    """
    found: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for f in files:
        r = rel(f, base)
        if "/tests/" in r or Path(r).name.startswith("test_"):
            continue
        try:
            tree = ast.parse(f.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, OSError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            bases = {ast.unparse(b).split(".")[-1] for b in node.bases}
            if not ({"StrEnum", "IntEnum", "Enum"} & bases):
                continue
            for stmt in node.body:
                if isinstance(stmt, ast.Assign):
                    for t in stmt.targets:
                        if isinstance(t, ast.Name):
                            v = stmt.value
                            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                                found[node.name][r].add(v.value)
                elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                    v = stmt.value
                    if isinstance(v, ast.Constant) and isinstance(v.value, str):
                        found[node.name][r].add(v.value)
    return {k: dict(v) for k, v in found.items() if len(v) > 1}


def check_enum_vocabulary(enums: dict[str, dict], baseline: dict) -> tuple[list[str], list[str]]:
    """Return (violations, warnings).

    Hard violation: a NEW enum name with divergent value sets.
    Warning: a KNOWN one still divergent (tracked, ratcheted, not yet fixed).
    """
    violations: list[str] = []
    warnings: list[str] = []
    known = set(baseline.get("divergent_enums", []))

    for name, by_file in sorted(enums.items()):
        sets = {frozenset(v) for v in by_file.values()}
        if len(sets) < 2:
            continue  # all files agree — healthy
        detail = "; ".join(
            f"{f}={sorted(v)}" for f, v in sorted(by_file.items())
        )
        if name in known:
            warnings.append(f"known divergent enum '{name}': {detail}")
        else:
            violations.append(
                f"NEW divergent enum '{name}' — value sets disagree across files: {detail}. "
                f"Declare ONE canonical enum in core/contracts/canonical.py."
            )
    return violations, warnings


# ── Guard 4: unregistered mirrors ───────────────────────────────────────────

def scan_mirrors(files: list[Path], base: Path = Path("."), threshold: float = 0.90) -> list[tuple[str, str, float]]:
    """Near-identical files in DIFFERENT top-level trees = a mirror.

    Mirrors are fine — unregistered mirrors are not. `url_policy.py` is a model
    citizen: byte-identical across trees but registered in mirror_registry.json
    with a proving test.
    """
    def digest(p: Path) -> str:
        # Normalise line endings first: a CRLF-vs-LF pair is the same file.
        return hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()

    by_name: dict[str, list[Path]] = defaultdict(list)
    for f in files:
        by_name[f.name].append(f)

    registered: set[tuple[str, str]] = set()
    try:
        reg = json.loads(MIRROR_REGISTRY.read_text(encoding="utf-8"))
        for e in reg.get("entries", []):
            s, c = e.get("source_ssot"), e.get("consumer")
            if s and c:
                registered.add((s, c))
                registered.add((c, s))
    except (OSError, json.JSONDecodeError, AttributeError):
        pass

    def tree_of(p: Path) -> str:
        """Top-level directory RELATIVE to the repo root.

        `p.parts[0]` is wrong: for an absolute path it is '/', so every file
        looks like it lives in the same tree and cross-tree mirrors are never
        detected. Compare the first component of the repo-relative path.
        """
        r = rel(p, base)
        return r.split("/", 1)[0] if "/" in r else ""

    out: list[tuple[str, str, float]] = []
    for name, paths in by_name.items():
        if name == "__init__.py" or len(paths) < 2:
            continue
        trees = {tree_of(p) for p in paths}
        if len(trees) < 2:
            continue  # same tree = not a cross-tree mirror
        seen: dict[str, Path] = {}
        for p in paths:
            h = digest(p)
            if h in seen:
                a, b = rel(seen[h], base), rel(p, base)
                if (a, b) not in registered:
                    out.append((a, b, 1.0))
            seen[h] = p
        # near-miss: same name, different tree, high line similarity
        for i, p1 in enumerate(paths):
            for p2 in paths[i + 1:]:
                if tree_of(p1) == tree_of(p2):
                    continue
                a, b = rel(p1, base), rel(p2, base)
                if (a, b) in registered:
                    continue
                try:
                    la = p1.read_text(encoding="utf-8", errors="replace").splitlines()
                    lb = p2.read_text(encoding="utf-8", errors="replace").splitlines()
                except OSError:
                    continue
                if not la or not lb:
                    continue
                r = difflib.SequenceMatcher(None, la, lb).ratio()
                if r >= threshold:
                    out.append((a, b, round(r, 3)))
    return sorted(set(out), key=lambda x: -x[2])


# ── Report generator (automated documentation) ──────────────────────────────

def write_report(classes, enums, mirrors, endings, base: Path = Path(".")) -> str:
    lines = [
        "# 🧬 Duplication Registry (auto-generated)",
        "",
        "> **DO NOT EDIT.** Regenerated by `scripts/ci/duplication_guard.py --guard report --write`.",
        "> Owner: the duplication guard. Source of truth for every known duplicate.",
        "",
        f"_generated by: `{Path(__file__).name}`_",
        "",
        "## Counters",
        "",
        "| metric | value |",
        "|---|---|",
        f"| duplicate class names (production) | {len(classes)} |",
        f"| divergent enums | {sum(1 for n, b in enums.items() if len({frozenset(v) for v in b.values()}) > 1)} |",
        f"| unregistered cross-tree mirrors | {len(mirrors)} |",
        f"| files with CRLF-only endings | {endings['counts']['crlf_only']} |",
        f"| files with mixed endings | {endings['counts']['mixed']} |",
        "",
        "## Duplicate class names",
        "",
        "Same class name defined in more than one production file.",
        "",
        "| class | files |",
        "|---|---|",
    ]
    for name, paths in sorted(classes.items(), key=lambda x: -len(x[1])):
        lines.append(f"| `{name}` | {'<br>'.join('`'+p+'`' for p in paths)} |")

    lines += ["", "## Divergent enums", "",
              "The same enum name with DIFFERENT value sets across files.",
              "This is the `HealthStatus` / `TaskType` defect class.",
              "",
              "| enum | file | values |", "|---|---|---|"]
    for name, by_file in sorted(enums.items()):
        if len({frozenset(v) for v in by_file.values()}) < 2:
            continue
        for f, vals in sorted(by_file.items()):
            lines.append(f"| `{name}` | `{f}` | {sorted(vals)} |")

    lines += ["", "## Unregistered mirrors", "",
              "Near-identical files across trees that are NOT in `mirror_registry.json`.",
              "Register them with a `proving_test` (see `url_policy.py` for the model).",
              "",
              "| file A | file B | similarity |", "|---|---|---|"]
    for a, b, r in mirrors:
        lines.append(f"| `{a}` | `{b}` | {r} |")

    lines += ["", "## Line endings", "",
              f"- CRLF-only: {endings['counts']['crlf_only']}",
              f"- mixed: {endings['counts']['mixed']}",
              f"- lone CR: {endings['counts']['lone_cr']}",
              f"- no final newline: {endings['counts']['no_final_newline']}",
              ""]

    text = "\n".join(lines) + "\n"
    if base == Path("."):
        REGISTRY_PATH.parent.mkdir(parents=True, exist_ok=True)
        REGISTRY_PATH.write_text(text, encoding="utf-8")
    return text


# ── Self-test (offline fixtures) ────────────────────────────────────────────

def self_test() -> int:
    import tempfile
    checks: list[tuple[str, bool]] = []

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "core").mkdir()
        (root / "gateway").mkdir()

        # CRLF vs LF, otherwise identical
        (root / "core" / "a.py").write_bytes(b"class X:\n    pass\n")
        (root / "gateway" / "a.py").write_bytes(b"class X:\r\n    pass\r\n")
        e = scan_line_endings(iter_py(("core", "gateway"), root), root)
        checks.append(("CRLF-only file detected", e["counts"]["crlf_only"] == 1))

        # mixed endings inside one file
        (root / "core" / "b.py").write_bytes(b"x = 1\r\ny = 2\n")
        e = scan_line_endings(iter_py(("core",), root), root)
        checks.append(("mixed endings detected", e["counts"]["mixed"] == 1))

        # duplicate class name across trees
        (root / "core" / "c.py").write_text("class Dup:\n    pass\n", encoding="utf-8")
        (root / "gateway" / "c.py").write_text("class Dup:\n    pass\n", encoding="utf-8")
        where = scan_class_names(iter_py(("core", "gateway"), root), root)
        checks.append(("duplicate class detected", "Dup" in where))

        # test fakes are NOT flagged
        (root / "core" / "t.py").write_text("class FakeDup:\n    pass\n", encoding="utf-8")
        (root / "gateway" / "t.py").write_text("class FakeDup:\n    pass\n", encoding="utf-8")
        where = scan_class_names(iter_py(("core", "gateway"), root), root)
        checks.append(("Fake* not flagged", "FakeDup" not in where))

        # divergent enum detected
        (root / "core" / "e1.py").write_text(
            "from enum import StrEnum\nclass HS(StrEnum):\n    A='healthy'\n", encoding="utf-8")
        (root / "gateway" / "e2.py").write_text(
            "from enum import StrEnum\nclass HS(StrEnum):\n    A='HEALTHY'\n", encoding="utf-8")
        enums = scan_enums(iter_py(("core", "gateway"), root), root)
        v, w = check_enum_vocabulary(enums, {"divergent_enums": []})
        checks.append(("divergent enum flagged", any("HS" in x for x in v)))

        # agreeing enum is NOT flagged
        (root / "gateway" / "e2.py").write_text(
            "from enum import StrEnum\nclass HS(StrEnum):\n    A='healthy'\n", encoding="utf-8")
        enums = scan_enums(iter_py(("core", "gateway"), root), root)
        v, _ = check_enum_vocabulary(enums, {"divergent_enums": []})
        checks.append(("agreeing enum not flagged", not any("HS" in x for x in v)))

        # baseline suppresses a known duplicate (ratchet behaviour)
        v = check_class_names({"Dup": ["core/c.py", "gateway/c.py"]},
                              {"duplicate_class_names": ["Dup"], "counts": {"duplicate_class_names": 1}})
        checks.append(("baseline suppresses known duplicate", v == []))

        # but a NEW one still fails
        v = check_class_names(
            {"Dup": ["a", "b"], "Brand": ["c", "d"]},
            {"duplicate_class_names": ["Dup"], "counts": {"duplicate_class_names": 1}})
        checks.append(("new duplicate still fails", any("Brand" in x for x in v)))

        # explain text carries the answer
        checks.append(("--explain documents the diff mystery",
                       "quick_ratio" in explain_line_endings() and "0.965" in explain_line_endings()))

    failed = [n for n, ok in checks if not ok]
    for n, ok in checks:
        print(f"{'PASS' if ok else 'FAIL'}  {n}")
    print(f"\n{len(checks)-len(failed)}/{len(checks)} self-test checks passed")
    return 1 if failed else 0


# ── Main ────────────────────────────────────────────────────────────────────

def load_baseline(base: Path) -> dict:
    p = base / BASELINE_PATH
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
    return {}


def main() -> int:
    ap = argparse.ArgumentParser(description="Permanent duplication guards (#1085/#1102)")
    ap.add_argument("--guard", choices=["line-endings", "class-names", "enum-vocabulary",
                                        "mirrors", "report", "all"], default="all")
    ap.add_argument("--all", action="store_true", help="run every guard")
    ap.add_argument("--explain", action="store_true", help="print the CRLF/diff explainer")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--write", action="store_true", help="write the registry report")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--repo-root", default=".")
    args = ap.parse_args()

    if args.self_test:
        return self_test()
    if args.explain:
        print(explain_line_endings())
        return 0

    base = Path(args.repo_root).resolve()
    files = iter_py(SCAN_ROOTS, base)
    baseline = load_baseline(base)
    want = "all" if args.all else args.guard
    result: dict = {"files_scanned": len(files), "violations": [], "warnings": {}}

    endings = scan_line_endings(files, base)
    classes = scan_class_names(files, base)
    enums = scan_enums(files, base)
    mirrors = scan_mirrors(files, base)

    if want in ("line-endings", "all"):
        # Ratchet, not hard-fail: the repo already carries pre-existing CRLF and
        # mixed-ending files. Failing on those would get the guard disabled on
        # day one; failing on the NEXT one keeps the debt from growing.
        known_mixed = set(baseline.get("mixed_ending_files", []))
        new_mixed = [(f, c, l) for f, c, l in endings["mixed"] if f not in known_mixed]
        for f, c, l in new_mixed[:20]:
            result["violations"].append(
                f"NEW mixed line endings in {f} ({c} CRLF + {l} LF) — "
                f"run `git add --renormalize {f}`"
            )
        for f, c, l in endings["mixed"]:
            if f in known_mixed:
                result["warnings"].setdefault("line-endings", []).append(
                    f"known mixed endings: {f} ({c} CRLF + {l} LF)"
                )

        ceiling = baseline.get("counts", {}).get("crlf_only")
        n = endings["counts"]["crlf_only"]
        if ceiling is not None and n > ceiling:
            result["violations"].append(f"CRLF-only files grew: {n} > baseline {ceiling}")
        elif ceiling is None and n:
            result["warnings"].setdefault("line-endings", []).append(
                f"{n} CRLF-only files (no baseline yet — record it)")
        result["counts_line_endings"] = endings["counts"]

    if want in ("class-names", "all"):
        result["violations"] += check_class_names(classes, baseline)

    if want in ("enum-vocabulary", "all"):
        v, w = check_enum_vocabulary(enums, baseline)
        result["violations"] += v
        if w:
            result["warnings"]["enum-vocabulary"] = w

    if want in ("mirrors", "all"):
        unreg = [m for m in mirrors if m[2] >= 0.99]
        ceiling = baseline.get("counts", {}).get("unregistered_mirrors")
        if ceiling is not None and len(unreg) > ceiling:
            result["violations"].append(
                f"unregistered mirrors grew: {len(unreg)} > baseline {ceiling}")
        for a, b, r in unreg[:10]:
            result["warnings"].setdefault("mirrors", []).append(f"{a} ~= {b} ({r})")

    if want in ("report", "all") or args.write:
        result["report"] = write_report(classes, enums, mirrors, endings, base if args.write else Path("."))

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False)[:12000])
    else:
        print(f"files scanned: {result['files_scanned']}")
        print(f"  duplicate class names : {len(classes)}")
        print(f"  divergent enums       : {sum(1 for n,b in enums.items() if len({frozenset(v) for v in b.values()})>1)}")
        print(f"  unregistered mirrors  : {len([m for m in mirrors if m[2]>=0.99])}")
        print(f"  CRLF-only files       : {endings['counts']['crlf_only']}")
        print(f"  mixed endings         : {endings['counts']['mixed']}")
        for w in result["warnings"].get("enum-vocabulary", [])[:5]:
            print(f"::warning title=Divergent enum::{w}")
        for v in result["violations"]:
            print(f"::error title=Duplication guard::{v}")

    if result["violations"]:
        print(f"\n{len(result['violations'])} violation(s).")
        return 1
    print("\n✅ Duplication guards passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
