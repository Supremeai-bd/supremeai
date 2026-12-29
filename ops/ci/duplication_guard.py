#!/usr/bin/env python3
"""Guard canonical HealthStatus/TaskType declarations without importing production code.

বাংলা মন্তব্য (#1102): canonical vocabulary আবার স্থানীয়ভাবে সংজ্ঞায়িত হলে
clone-token gate সেটি নাও ধরতে পারে। এই ছোট gate সেই migration contract ধরে;
এটি legacy baseline-এর সব duplicate/mirror/line-ending audit পুনর্নির্মাণ নয়।
"""
from __future__ import annotations

import argparse
import ast
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parents[2]
CANONICAL_HOMES = dict.fromkeys(
    ("HealthStatus", "TaskType"), "apps/core/contracts/canonical_status.py"
)
SCAN_ROOTS = ("apps/core", "apps/gateway", "apps/browser", "ops/ci")
EXCLUDED = {"tests", "test", "archive", "__pycache__", ".venv", "venv", "node_modules"}


def _canonical_home_ok(name: str, paths: Iterable[str], root: Path = ROOT) -> bool:
    # বাংলা মন্তব্য: ফাইল থাকাই exemption নয়—আসল enum declaration-ও থাকতে হবে।
    home = CANONICAL_HOMES.get(name)
    if home is None or home not in paths:
        return False
    try:
        tree = ast.parse((root / home).read_bytes())
    except (OSError, SyntaxError, UnicodeError):
        return False
    declarations = [node for node in ast.walk(tree) if isinstance(node, ast.ClassDef) and node.name == name]
    if len(declarations) != 1:
        return False
    return any(
        node is declarations[0]
        and any(
            (isinstance(base, ast.Name) and base.id in {"Enum", "StrEnum", "IntEnum"})
            or (isinstance(base, ast.Attribute) and base.attr in {"Enum", "StrEnum", "IntEnum"})
            for base in node.bases
        )
        for node in tree.body
    )


def production_files(root: Path) -> Iterable[Path]:
    for folder in SCAN_ROOTS:
        for path in sorted((root / folder).rglob("*.py")):
            rel = path.relative_to(root)
            if not EXCLUDED.intersection(rel.parts) and not path.name.startswith(("test_", "conftest")):
                yield path


def check(root: Path = ROOT) -> list[str]:
    violations = []
    for name, home in CANONICAL_HOMES.items():
        if not _canonical_home_ok(name, [home], root):
            violations.append(f"{home}: missing or invalid canonical enum {name}")
    for path in production_files(root):
        rel = path.relative_to(root).as_posix()
        try:
            tree = ast.parse(path.read_bytes(), filename=rel)
        except (OSError, SyntaxError, UnicodeError) as exc:
            violations.append(f"{rel}: cannot inspect source ({type(exc).__name__})")
            continue
        # বাংলা মন্তব্য: if/try/function-এর ভেতরের লুকানো definition-ও বাদ যাবে না।
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name in CANONICAL_HOMES:
                home = CANONICAL_HOMES[node.name]
                if rel != home:
                    violations.append(f"{rel}:{node.lineno}: {node.name} must be imported from {home}")
    return violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="read-only canonical vocabulary gate")
    parser.add_argument("--root", type=Path, default=ROOT, help="repository root (offline fixtures supported)")
    args = parser.parse_args(argv)
    violations = check(args.root)
    for violation in violations:
        print(f"[canonical-duplication] {violation}")
    if violations:
        return 1
    print("[canonical-duplication] PASS: canonical homes valid; no local HealthStatus/TaskType redefinitions")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
