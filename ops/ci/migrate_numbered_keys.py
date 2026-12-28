"""Migrate GEMINI/GROQ/OPENROUTER base-key reads to resolve_numbered_key.

Probe-before-mutate (C2): ডিফল্ট এখন dry-run — কোন ফাইলগুলো বদলাবে তা
রিপোর্ট করে, কিছু লেখে না। আসল লেখা শুধু `--apply`-তে; drift আছে কিনা
`--check` (বদলাবে এমন ফাইল থাকলে exit 1)। আগের আচরণ (সরাসরি লেখা) শুধু
`--apply` দিলেই হয়।
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

FAMILIES = ["GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY"]
IMPORT_LINE = "from apps.core.utils.api_key_resolver import resolve_numbered_key"
DEFAULT_ROOTS = ["core", "gateway", "scripts"]


def _transform(src: str) -> str:
    """একটি ফাইলের source → migrated source (pure; লেখে না)।"""
    import re

    orig = src
    for fam in FAMILIES:
        # os.environ.get("FAM") -> resolve_numbered_key("FAM")
        src = re.sub(
            r'os\.environ\.get\("' + fam + r'"\)',
            'resolve_numbered_key("' + fam + '")',
            src,
        )
        # os.getenv("FAM") -> resolve_numbered_key("FAM")
        src = re.sub(
            r'os\.getenv\("' + fam + r'"\)',
            'resolve_numbered_key("' + fam + '")',
            src,
        )
        # os.environ.get("FAM", "") -> resolve_numbered_key("FAM")
        src = re.sub(
            r'os\.environ\.get\("' + fam + r'",\s*""\)',
            'resolve_numbered_key("' + fam + '")',
            src,
        )
        # os.getenv("FAM", "") -> resolve_numbered_key("FAM")
        src = re.sub(
            r'os\.getenv\("' + fam + r'",\s*""\)',
            'resolve_numbered_key("' + fam + '")',
            src,
        )
    # add import if changed and not already present
    if src != orig and IMPORT_LINE not in src:
        # insert after first import line
        lines = src.splitlines(keepends=True)
        # find a good insertion point: after the last 'from core.' or 'import' at top
        insert_idx = 0
        for i, line in enumerate(lines):
            if line.startswith(("import ", "from ")):
                insert_idx = i + 1
            else:
                # stop at first non-import, non-blank, non-comment line
                if line.strip() and not line.strip().startswith("#"):
                    break
        lines.insert(insert_idx, IMPORT_LINE + "\n")
        src = "".join(lines)
    return src


def plan_file(path) -> tuple[bool, str | None]:
    """(would_change, new_source) — পড়ে মাত্র, লেখে না (probe)।"""
    src = open(path, encoding="utf-8", errors="replace").read()
    new_src = _transform(src)
    if new_src != src:
        return True, new_src
    return False, None


def migrate_file(path) -> bool:
    """Backward-compat: বদলালে লিখে True ফেরত দেয়।"""
    changed, new_src = plan_file(path)
    if changed and new_src is not None:
        open(path, "w", encoding="utf-8").write(new_src)
        return True
    return False


def collect_files(root: Path, roots: list[str]) -> list[Path]:
    files: list[Path] = []
    for rel in roots:
        base = root / rel
        if not base.is_dir():
            continue
        for dp, _, fs in os.walk(base):
            for fn in fs:
                if fn.endswith(".py"):
                    files.append(Path(dp) / fn)
    return sorted(files)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".", help="repo/app root যেখান থেকে roots walk হবে")
    parser.add_argument("--roots", default=",".join(DEFAULT_ROOTS),
                        help=f"comma-separated subdirs (default: {','.join(DEFAULT_ROOTS)})")
    parser.add_argument("--apply", action="store_true", help="সত্যিই ফাইলগুলো লেখো (ডিফল্ট dry-run)")
    parser.add_argument("--check", action="store_true", help="would-change ফাইল থাকলে exit 1")
    parser.add_argument("--format", choices=["text", "md"], default="text")
    parser.add_argument("--json", action="store_true", help="stdout-এ JSON (agent contract)")
    args = parser.parse_args(argv)
    root = Path(args.root)
    roots = [r.strip() for r in args.roots.split(",") if r.strip()]

    def say(*a, **k):
        print(*a, file=sys.stderr if args.json else sys.stdout, **k)

    files = collect_files(root, roots)
    planned: list[tuple[Path, str]] = []
    for f in files:
        changed, new_src = plan_file(f)
        if changed and new_src is not None:
            planned.append((f, new_src))
    applied: list[str] = []
    if args.apply:
        for f, new_src in planned:
            open(f, "w", encoding="utf-8").write(new_src)
            applied.append(f.relative_to(root).as_posix() if f.is_relative_to(root) else str(f))
    would = [f.relative_to(root).as_posix() if f.is_relative_to(root) else str(f) for f, _ in planned]
    report = {"mode": "apply" if args.apply else "dry-run",
              "files_scanned": len(files), "would_change": would, "changed": applied}
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif args.format == "md":
        print(f"## migrate_numbered_keys ({report['mode']})")
        print(f"- scanned: {len(files)}, would change: {len(would)}, changed: {len(applied)}")
        for rel in (applied or would):
            print(f"- {'changed' if args.apply else 'would migrate'}: {rel}")
    else:
        for rel in (applied or would):
            say(f"{'changed' if args.apply else 'would migrate'}: {rel}")
        say(f"files changed: {len(applied) if args.apply else 0} "
            f"(dry-run would change: {len(would)} of {len(files)} scanned)")
    if args.check and would and not args.apply:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
