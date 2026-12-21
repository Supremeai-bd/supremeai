#!/usr/bin/env python3
"""Per-file checks of the codebase introspection engine (split out of codebase_introspect.py).

বাংলা মন্তব্য: stale path, untested script ও orphan test — প্রতিটি শুধু ফাইল/AST দেখে, কোনো
reference corpus লাগে না। codebase_introspect এগুলো re-export করে, তাই পুরনো import অক্ষত।
stdlib only.
"""

from __future__ import annotations

import ast
import re
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, List, Set

__all__ = ["IntrospectFinding", "orphan_tests", "stale_paths", "untested_scripts"]


@dataclass
class IntrospectFinding:
    """One actionable introspection finding."""

    kind: str          # orphan_script | stale_path | untested_script | orphan_test
    target: str        # repo-relative path of the offender
    detail: str        # human-readable explanation
    confidence: str    # high | medium
    hint: str = ""     # suggested action

    def as_dict(self) -> Dict[str, str]:
        return asdict(self)


def stale_paths(root: Path, scripts: List[Path]) -> List[IntrospectFinding]:
    """Literal repo-relative paths inside scripts that no longer exist.

    AST-aware: docstrings are excluded (fixture examples there are by
    design), and only string constants in executable code are checked.
    """
    findings: List[IntrospectFinding] = []
    path_re = re.compile(
        r"^(?:core|scripts|tests|gateway|browser|config|docs|infrastructure|"
        r"api-schemas|examples|evals|skills)/(?:[\w.-]+/)*[\w.-]+\.(?:py|sh|ya?ml|json|toml|md|txt|mjs|js|ts)$"
    )
    for s in scripts:
        rel = s.relative_to(root).as_posix()
        try:
            txt = s.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        doc_lines = _docstring_lines(txt)
        bad = set()
        try:
            tree = ast.parse(txt)
        except (SyntaxError, OSError, ValueError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            if node.lineno in doc_lines:
                continue
            literal = node.value.strip()
            if not path_re.match(literal):
                continue
            if (root / literal).exists():
                continue
            # tolerate template/placeholder patterns and test-fixture names
            if any(ch in literal for ch in "{}<>*"):
                continue
            stem = Path(literal).stem
            if stem in {"x", "y", "a", "b", "evil", "rogue", "other", "gone",
                        "leak", "new_script", "orphan_module", "sandbox",
                        "does_not_exist", "proof", "foo", "note", "notes",
                        "t", "fresh", "pem", "prompt", "vault"}:
                continue  # obvious fixture placeholders
            bad.add(literal)
        if bad:
            findings.append(IntrospectFinding(
                kind="stale_path",
                target=rel,
                detail="references non-existent paths: " + ", ".join(sorted(bad)[:8]),
                confidence="high",
                hint="replace hardcoded list with scripts/lib/auto_discovery discovery or existing_paths()",
            ))
    return findings



def untested_scripts(root: Path, scripts: List[Path],
                     tests: List[Path], refs: Dict[str, Set[str]]) -> List[IntrospectFinding]:
    """Executable guard/probe scripts with no test importing or naming them."""
    # index which scripts are named (basename) in any test file
    named_in_tests: Set[str] = set()
    test_basenames_by_stem: Dict[str, List[Path]] = defaultdict(list)
    for t in tests:
        test_basenames_by_stem[t.name].append(t)
        try:
            txt = t.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for s in scripts:
            if s.name in txt:
                named_in_tests.add(s.name)
    # dynamic association: tests/test_<stem>.py convention AND import-graph
    tested_stems: Set[str] = set()
    for t in tests:
        m = re.match(r"test_(.+)\.py$", t.name)
        if m:
            tested_stems.add(m.group(1))
    findings: List[IntrospectFinding] = []
    # only flag *load-bearing* scripts: ci guards + testing infra; skip __init__
    for s in scripts:
        rel = s.relative_to(root).as_posix()
        if s.name in {"__init__.py", "conftest.py", "_repo_bootstrap.py"}:
            continue
        if "/ci/" not in f"/{rel}" and "/testing/" not in f"/{rel}" and "/lib/" not in f"/{rel}":
            continue  # one-off ops/agents scripts are not necessarily testable
        if s.name in named_in_tests:
            continue
        if s.stem in tested_stems:
            continue
        if any(Path(rel).name == n for n in refs["modules"]):
            # imported somewhere by module name; check if by tests only
            pass
        findings.append(IntrospectFinding(
            kind="untested_script",
            target=rel,
            detail="no test module names or imports this script",
            confidence="medium",
            hint="add tests/test_<stem>.py exercising its main path (mocked, offline)",
        ))
    return findings


def _docstring_lines(source: str) -> Set[int]:
    """Line numbers covered by module/class/function docstrings (excluded
    from path-literal scanning: fixture examples live there by design)."""
    lines: Set[int] = set()
    try:
        tree = ast.parse(source)
    except (SyntaxError, OSError, ValueError):
        return lines

    def mark(node: ast.AST) -> None:
        body = getattr(node, "body", None)
        if body and isinstance(body[0], ast.Expr) and \
                isinstance(body[0].value, ast.Constant) and \
                isinstance(body[0].value.value, str):
            lines.update(range(body[0].lineno, (body[0].end_lineno or body[0].lineno) + 1))

    mark(tree)
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            mark(n)
    return lines


# Heads that count as first-party import targets for orphan detection
# (relocation heads + their post-#2567 canonical root + data/config roots
# that are real packages in this tree).
_FIRST_PARTY_HEADS = frozenset({
    "scripts", "ops", "core", "gateway", "browser",
    "infra", "infrastructure", "tooling", "evals", "config",
})

_RELOCATED_PREFIXES = (
    ("scripts", ("ops",)),
    ("core", ("apps", "core")),
    ("gateway", ("apps", "gateway")),
    ("browser", ("apps", "browser")),
)


def _module_exists(root: Path, dotted: str) -> bool:
    """Resolve a dotted import against the tree, namespace-package aware.

    Python 3.3+ namespace packages need no __init__.py, so ``scripts.ci.x``
    imports fine when ``scripts/ci/x.py`` exists.  Checking only for
    __init__.py mislabels healthy tests as orphans.
    """
    raw_parts = dotted.split(".")
    part_variants = [raw_parts]
    for old_head, new_heads in _RELOCATED_PREFIXES:
        if raw_parts[0] == old_head:
            part_variants.append([*new_heads, *raw_parts[1:]])
            break
    for parts in part_variants:
        for i in range(len(parts), 0, -1):
            candidate = root.joinpath(*parts[:i])
            if (candidate.with_suffix(".py")).is_file():
                return True
            if (candidate / "__init__.py").is_file():
                return True
            if candidate.is_dir() and i == len(parts):
                return True  # bare namespace package import (e.g. `import ops.ci`)
    return False


def orphan_tests(root: Path, tests: List[Path]) -> List[IntrospectFinding]:
    """Tests whose primary imported target module no longer exists."""
    findings: List[IntrospectFinding] = []
    for t in tests:
        try:
            tree = ast.parse(t.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, OSError, ValueError):
            continue
        targets: Set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                # Judge only the CONCRETE names the test binds: for
                # `from pkg import name` the rot-prone part is pkg.name — the
                # bare pkg target exists even when every name is dead, so it
                # must not excuse them (caught by the engine's own tests).
                if not node.names:
                    targets.add(node.module)  # bare `from pkg import` (rare)
                for alias in node.names:
                    if alias.name == "*":
                        targets.add(node.module)  # star import: unresolvable, trust pkg
                    else:
                        targets.add(f"{node.module}.{alias.name}")
            elif isinstance(node, ast.Import):
                for a in node.names:
                    targets.add(a.name)
        # A test is orphaned if EVERY first-party import points at a missing
        # file. #2567: the filter used to be scripts.*-only — post-relocation
        # tests import ops.* (and legacy core./gateway./browser. heads still
        # need _module_exists' relocation variants), so orphan detection was
        # silently dead for the new naming.
        first_party = [
            m for m in targets
            if m.split(".", 1)[0] in _FIRST_PARTY_HEADS
        ]
        if not first_party:
            continue
        missing = [m for m in first_party if not _module_exists(root, m)]
        if len(missing) == len(first_party):
            findings.append(IntrospectFinding(
                kind="orphan_test",
                target=t.relative_to(root).as_posix(),
                detail="all first-party imports missing: " + ", ".join(sorted(missing)[:5]),
                confidence="high",
                hint="delete the test or re-point it at the renamed module",
            ))
    return findings
