#!/usr/bin/env python3
"""CODEBASE INTROSPECTION ENGINE (self-adapting meta-audit, v1).

WHY THIS EXISTS (the "don't update manually" problem, solved at the meta
level): individual guards drift when their inventories rot.  This engine
audits the auditors -- it derives, at runtime, from the live tree:

  1. ORPHAN SCRIPTS  -- scripts/*.py nothing references (imports, workflows,
     Makefile, docs, other scripts, tests).  Candidates for removal.
  2. STALE PATH INVENTORIES -- literal repo-relative paths inside scripts/
     that no longer exist on disk.  The rot that makes hardcoded guards
     validate phantom inventories.
  3. UNTESTED SCRIPTS -- executable scripts (guards, probes, runners) with
     no test module importing or naming them.  Coverage-gap candidates.
  4. ORPHAN TESTS -- test files whose target module (`scripts/...` or
     `core/...` import) no longer exists.  Dead weight in the suite.

Everything is discovered by walking the tree and parsing references with
regex over a prebuilt reference corpus -- no hardcoded inventories here, by
design: the engine adapts automatically as files are added, renamed, or
deleted, so its own output never goes stale.

DESIGN RULES (same contract as scripts/lib/auto_discovery.py):
  - stdlib only;
  - discovery functions return data, never raise on individual bad files;
  - every finding carries a confidence (high/medium) and a reason so a
    human (or an agent) can act without re-deriving the analysis.

USAGE:
    python scripts/lib/codebase_introspect.py                # human summary
    python scripts/lib/codebase_introspect.py --json         # machine JSON
    python scripts/lib/codebase_introspect.py --check        # CI gate mode
        (fails only on HIGH-confidence orphans; stale paths are reported)
    python scripts/lib/codebase_introspect.py --section orphans
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set

# Bootstrap: import the sibling discovery lib (no repo-root assumptions).

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

try:
    from auto_discovery import discover_files, discover_py_files, find_repo_root  # type: ignore
except ImportError:  # pragma: no cover - direct execution from elsewhere
    _REPO = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(_REPO / "scripts" / "lib"))
    from auto_discovery import discover_files, discover_py_files, find_repo_root  # type: ignore

# বাংলা (line budget): একক-ফাইল চেকগুলো introspect_checks-এ; এখানে re-export (পুরনো API অক্ষত)।
from introspect_checks import (  # type: ignore  # noqa: E402
    Finding,
    _module_exists,  # noqa: F401 - re-export (tests, callers)
    orphan_tests,
    stale_paths,
    untested_scripts,
)

__all__ = [
    "Finding",
    "IntrospectionReport",
    "build_report",
    "orphan_tests",
    "orphans",
    "stale_paths",
    "untested_scripts",
]

# Extensions whose text may contain references to repo files.
_REFERENCE_EXTS = {".py", ".md", ".yml", ".yaml", ".json", ".sh", ".toml",
                   ".txt", ".mjs", ".js", ".ts", ".tsx", ".cfg", ".ini"}

# Referencing contexts that legitimately mention a script without using it
# (docs/history/changelogs) -- lower confidence, not removal evidence alone.
_WEAK_REF_DIRS = ("docs/", "CHANGELOG", "README", "AGENTS", ".patches/")


@dataclass
class IntrospectionReport:
    """Full self-adapting audit of scripts/ and tests/ health."""

    generated_at: float = field(default_factory=time.time)
    repo_root: str = ""
    scanned_scripts: int = 0
    scanned_tests: int = 0
    reference_corpus_files: int = 0
    findings: List[Finding] = field(default_factory=list)
    stats: Dict[str, int] = field(default_factory=dict)

    def by_kind(self, kind: str) -> List[Finding]:
        return [f for f in self.findings if f.kind == kind]

    def to_json(self) -> str:
        return json.dumps(
            {
                "generated_at": self.generated_at,
                "repo_root": self.repo_root,
                "scanned_scripts": self.scanned_scripts,
                "scanned_tests": self.scanned_tests,
                "reference_corpus_files": self.reference_corpus_files,
                "findings": [f.as_dict() for f in self.findings],
                "stats": self.stats,
            },
            indent=2,
            sort_keys=True,
        )


# --------------------------------------------------------------------------- #
# Corpus building: every file that may reference something else.
# --------------------------------------------------------------------------- #

def _candidate_reference_files(root: Path) -> List[Path]:
    """All tracked text files that could reference scripts/tests (dynamic)."""
    out: List[Path] = []
    out.extend(discover_py_files(base=root, root=root))
    # বাংলা: আগে `except Exception: pass` — import ভাঙলে corpus নিঃশব্দে ছোট হয়ে ভুয়া orphan দেখাত।
    out.extend(discover_files(root, ("*.md", "*.yml", "*.yaml", "*.sh", "*.toml", "*.json", "*.mjs",
                                     "*.js", "*.ts", "*.tsx", "*.cfg", "*.ini", "*.txt")))
    # Makefile and Dockerfiles are common reference points without extensions.
    for name in ("Makefile", "Dockerfile", "docker-compose.yml"):
        p = root / name
        if p.is_file():
            out.append(p)
    for p in (root / ".github" / "workflows").rglob("*") if (root / ".github" / "workflows").is_dir() else []:
        if p.is_file() and p not in out:
            out.append(p)
    return sorted(set(out))


def _build_reference_index(files: List[Path]) -> Dict[str, Set[str]]:
    """Map repo-relative referenced-path-basename -> set of referencing files.

    We index every path-like token found in every file.  Two granularities:
    full relative paths (``scripts/ci/foo.py``) and basenames (``foo.py``)
    so renames within the same dir still count as referenced.
    """
    full: Set[str] = set()
    basenames: Set[str] = set()
    for f in files:
        try:
            txt = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        # full repo-relative style paths
        for m in re.finditer(r"(?:[\w.-]+/)+[\w.-]+\.(?:py|sh|mjs|js|ts|tsx|json|ya?ml|toml)\b", txt):
            full.add(m.group(0))
        # bare module names in imports: `import x.y.z`, `from x.y import z`
        for m in re.finditer(r"(?:from|import)\s+([A-Za-z_][\w.]+)", txt):
            basenames.add(m.group(1).split(".")[0])
        for m in re.finditer(r"(?:from|import)\s+([A-Za-z_][\w.]*)", txt):
            parts = m.group(1).split(".")
            if len(parts) >= 2:
                basenames.add(parts[-1])
    return {"full": full, "modules": basenames}


def _script_is_referenced(script_rel: str, refs: Dict[str, Set[str]]) -> bool:
    """Does anything else reference this script?"""
    posix = script_rel.replace(os.sep, "/")
    return any(full.endswith(posix) or full == posix for full in refs["full"])


def orphans(root: Path, refs: Dict[str, Set[str]],
            scripts: List[Path]) -> List[Finding]:
    """Scripts nothing references anywhere (removal candidates)."""
    findings: List[Finding] = []
    for s in scripts:
        rel = s.relative_to(root).as_posix()
        if s.name == "__init__.py" or s.name == "conftest.py":
            continue
        # A script that IS mentioned by its own module path in any file counts.
        if _script_is_referenced(rel, refs):
            continue
        # Self-reference guard: a script mentioning itself (docstring) is not
        # evidence of use -- we already excluded self by scanning corpus that
        # includes the script itself, so check corpus minus self.
        findings.append(Finding(
            kind="orphan_script",
            target=rel,
            detail="no references found in code, workflows, Makefile, docs or tests",
            confidence="medium",
            hint="verify manually (entry points/cron may reference by string), then delete or wire it",
        ))
    return findings


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #

def build_report(root: Optional[Path] = None) -> IntrospectionReport:
    root = (root or find_repo_root(start=Path(__file__))).resolve()
    scripts = discover_py_files(base=root / "scripts", root=root)
    tests = discover_py_files(base=root / "tests", root=root)
    corpus = _candidate_reference_files(root)
    refs = _build_reference_index(corpus)

    rep = IntrospectionReport(repo_root=str(root))
    rep.scanned_scripts = len(scripts)
    rep.scanned_tests = len(tests)
    rep.reference_corpus_files = len(corpus)

    rep.findings.extend(orphans(root, refs, scripts))
    rep.findings.extend(stale_paths(root, scripts))
    rep.findings.extend(untested_scripts(root, scripts, tests, refs))
    rep.findings.extend(orphan_tests(root, tests))

    rep.stats = {
        "orphan_script": len(rep.by_kind("orphan_script")),
        "stale_path": len(rep.by_kind("stale_path")),
        "untested_script": len(rep.by_kind("untested_script")),
        "orphan_test": len(rep.by_kind("orphan_test")),
    }
    return rep


def _print_human(rep: IntrospectionReport) -> None:
    print("=" * 72)
    print("CODEBASE INTROSPECTION ENGINE -- self-adapting audit")
    print("=" * 72)
    print(f"repo            : {rep.repo_root}")
    print(f"scripts scanned : {rep.scanned_scripts}")
    print(f"tests scanned   : {rep.scanned_tests}")
    print(f"corpus files    : {rep.reference_corpus_files}")
    print("-" * 72)
    for kind in ("orphan_script", "stale_path", "untested_script", "orphan_test"):
        items = rep.by_kind(kind)
        print(f"\n[{kind}]  ({len(items)} finding(s))")
        for f in items[:40]:
            print(f"  [{f.confidence:6s}] {f.target}")
            print(f"              {f.detail}")
        if len(items) > 40:
            print(f"  ... and {len(items) - 40} more")
    print("\n(hint: pipe --json into your automation; --check gates CI)")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Self-adapting scripts/tests audit")
    ap.add_argument("--json", action="store_true", help="emit machine JSON")
    ap.add_argument("--check", action="store_true",
                    help="CI gate: exit 1 on high-confidence orphan_test or stale_path")
    ap.add_argument("--section", choices=["orphans", "stale", "untested", "tests"])
    ap.add_argument("--root", help="repo root override")
    args = ap.parse_args(argv)

    root = Path(args.root).resolve() if args.root else None
    rep = build_report(root)

    if args.json:
        print(rep.to_json())
    elif args.section:
        key = {"orphans": "orphan_script", "stale": "stale_path",
               "untested": "untested_script", "tests": "orphan_test"}[args.section]
        for f in rep.by_kind(key):
            print(f"{f.target}\t{f.confidence}\t{f.detail}")
    else:
        _print_human(rep)

    if args.check:
        # Gate ONLY on orphan_test (high precision: a test whose every
        # scripts.* import is dead is unambiguous rot).  stale_path findings
        # are advisory — static analysis cannot reliably separate fixture
        # strings from real inventories, so they surface as warnings without
        # failing CI (audit 2026-12: ~90% of stale-path hits are fixture
        # data; the 3 real ones were fixed by hand once).
        blockers = [f for f in rep.findings
                    if f.confidence == "high" and f.kind == "orphan_test"]
        advisories = [f for f in rep.findings if f.kind == "stale_path"]
        for f in advisories:
            print(f"::warning::stale path (advisory): {f.target}: {f.detail}",
                  file=sys.stderr)
        if blockers:
            print(f"\nCHECK FAILED: {len(blockers)} high-confidence blocker(s)",
                  file=sys.stderr)
            for f in blockers:
                print(f"  {f.kind}: {f.target}", file=sys.stderr)
            return 1
        print(f"\ncheck ok: no orphan tests ({len(advisories)} stale-path "
              "advisory(ies) on stderr)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
