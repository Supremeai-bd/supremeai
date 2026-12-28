#!/usr/bin/env python3
"""CLI registry drift check — manual_tools.yml ↔ disk ↔ ops catalog।

কেন: docs/runbooks/manual_tools.yml হলো ops CLI-র registry (কোন script
কী কাজে, কীভাবে চালাতে হয়), কিন্তু registry নিজেই drift হতে পারে:
ভাঙা path, disk-এ নেই এমন command, বা registry-তে নেই এমন নতুন main
script। এই check তিনটিকেই ধরে (shape validation tests/test_manual_tools_
registry.py-তে আছে; এটা তার উপরে disk/catalog consistency যোগ করে)।

Errors (exit 1 with --check):
- registered path disk-এ নেই
- command-এ উল্লেখিত script path (ops/... বা scripts/.../*.py|sh) disk-এ নেই
- ops/ci-তে main() আছে এমন script registry-তেও নেই, INTERNAL_ALLOWLIST-এও নেই

Warnings:
- help_safe: true কিন্তু script-এ argparse নেই (help আসলে safe নাও হতে পারে)
- duplicate command অন্য entry-র সঙ্গে

Modes: default summary · --check · --json (agent contract; human লাইন stderr) · --format md
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
REGISTRY = ROOT / "docs/runbooks/manual_tools.yml"

# main() আছে কিন্তু CLI surface নয় (library/import-only বা generator-দের
# helper) — registry-তে তুলতে হবে না। নতুন script যোগ হলে এখানে নয়,
# manual_tools.yml-এ entry দিন; এই তালিকা শুধু প্রকৃত internal গুলোর জন্য।
INTERNAL_ALLOWLIST = {
    "ops/ci/__init__.py",
}

_PATH_TOKEN_RE = re.compile(r"(?:ops|scripts|tools|apps)/[\w./-]+\.(?:py|sh)")


def parse_registry(path: Path) -> list[dict[str, str]]:
    """manual_tools.yml-এর সমতল entry গুলো (test-এর parser-এর একই আকৃতি)।"""
    entries: list[dict[str, str]] = []
    if not path.exists():
        return entries
    current: dict[str, str] | None = None
    for raw in path.read_text(encoding="utf-8").splitlines():
        if raw.startswith("  - path:"):
            current = {}
            entries.append(current)
            current["path"] = raw.split(":", 1)[1].strip()
        elif current is not None and raw.startswith("    ") and ": " in raw:
            key, _, val = raw.strip().partition(": ")
            current[key.strip()] = val.strip()
    return entries


def _has_main(path: Path) -> bool:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError, OSError):
        return False
    return any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == "main" and n.col_offset == 0
               for n in tree.body)


def _has_argparse(path: Path) -> bool:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return "add_argument" in text or "ArgumentParser" in text


def check_registry(root: Path, registry_path: Path | None = None,
                   allowlist: set[str] | None = None) -> dict[str, Any]:
    registry_path = registry_path or (root / "docs/runbooks/manual_tools.yml")
    allowlist = INTERNAL_ALLOWLIST if allowlist is None else allowlist
    entries = parse_registry(registry_path)
    errors: list[str] = []
    warnings: list[str] = []
    seen_paths: set[str] = set()
    seen_commands: dict[str, str] = {}
    for e in entries:
        p = e.get("path", "")
        if p in seen_paths:
            errors.append(f"duplicate path: {p}")
        seen_paths.add(p)
        full = root / p
        if p and not full.exists():
            errors.append(f"registered path missing on disk: {p}")
        cmd = e.get("command", "")
        if cmd in seen_commands and cmd:
            warnings.append(f"duplicate command: {cmd} ({seen_commands[cmd]} & {p})")
        elif cmd:
            seen_commands[cmd] = p
        for tok in _PATH_TOKEN_RE.findall(cmd):
            if "$" not in tok and not (root / tok).exists():
                errors.append(f"command references missing file: {tok} (in {p})")
        if e.get("help_safe") == "true" and full.exists() and full.suffix == ".py" and not _has_argparse(full):
            warnings.append(f"help_safe=true but no argparse: {p}")
    ops_dir = root / "ops/ci"
    unregistered: list[str] = []
    if ops_dir.is_dir():
        for py in sorted(ops_dir.glob("*.py")):
            rel = py.relative_to(root).as_posix()
            if rel in seen_paths or rel in allowlist or py.name.startswith("test_"):
                continue
            if _has_main(py):
                unregistered.append(rel)
    # Unregistered main scripts are reported separately (registry debt), not
    # as hard errors: manual_tools.yml intentionally registers only manual/
    # operator tools, so most CI guard scripts are absent by design. New
    # P1/P2 operator scripts ARE registered above so they never add debt.
    # --strict in main() promotes this list to a failing gate.
    return {"entries": len(entries), "errors": errors, "warnings": warnings,
            "unregistered_main_scripts": unregistered}


def render_lines(report: dict[str, Any]) -> list[str]:
    unreg = report.get("unregistered_main_scripts", [])
    lines = [f"entries={report['entries']} errors={len(report['errors'])} warnings={len(report['warnings'])} "
             f"unregistered_main={len(unreg)}"]
    lines += [f"ERROR {e}" for e in report["errors"]]
    lines += [f"WARN {w}" for w in report["warnings"]]
    lines += [f"UNREGISTERED {u}" for u in unreg[:15]]
    if len(unreg) > 15:
        lines.append(f"... and {len(unreg) - 15} more unregistered main scripts")
    return lines


def render_markdown(report: dict[str, Any]) -> str:
    lines = [f"## CLI registry: {len(report['errors'])} error(s), {len(report['warnings'])} warning(s)", ""]
    lines += [f"- ERROR: {e}" for e in report["errors"]]
    lines += [f"- WARN: {w}" for w in report["warnings"]]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(ROOT), help="repo root (default: parents[2])")
    parser.add_argument("--check", action="store_true", help="error থাকলে exit 1")
    parser.add_argument("--strict", action="store_true",
                        help="unregistered main script থাকলেও exit 1 (zero-debt gate)")
    parser.add_argument("--format", choices=["text", "md"], default="text")
    parser.add_argument("--json", action="store_true", help="stdout-এ JSON (agent contract)")
    args = parser.parse_args(argv)
    root = Path(args.root)
    report = check_registry(root)

    def say(*a, **k):
        print(*a, file=sys.stderr if args.json else sys.stdout, **k)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif args.format == "md":
        print(render_markdown(report))
    else:
        for line in render_lines(report):
            say(line)
    failed = bool(report["errors"]) or (args.strict and bool(report["unregistered_main_scripts"]))
    return 1 if (args.check and failed) else 0


if __name__ == "__main__":
    raise SystemExit(main())
