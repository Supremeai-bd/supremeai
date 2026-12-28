#!/usr/bin/env python3
"""New-tool scaffold — ops/ci-তে নতুন script যোগের 7-phase SOP-এর generator।

কেন (C5): নতুন guardian/script যোগ করার নিয়মগুলো (argparse contract,
--json purity, registry entry, catalog regen) প্রতি বার হাতে মনে রাখতে
হয়। এই scaffold skeleton তৈরি করে দেয়: docstring, --json/--check/
--format contract, stderr `say()` pattern, main() → int, আর manual_tools
registry entry-র stub (print করে — ফাইল নিজে বদলায় না)।

নিরাপত্তা: overwrite কখনো করে না (আগে থাকলে exit 1); নাম শুধু bare
filename হতে পারে (path traversal নেই); ডিফল্ট dry-run (লেখে না)।

Modes: NAME [--purpose "..."] [--write] [--json]  ·  --help সবসময় safe
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SKELETON = '''#!/usr/bin/env python3
"""PURPOSE_LINE

কেন: (এখানে সমস্যার এক-দুই লাইন ব্যাখ্যা — কেন এই tool দরকার।)

Modes: default summary · --check (problem থাকলে exit 1) ·
       --json (agent contract; human লাইন stderr-এ) · --format md
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="problem থাকলে exit 1")
    parser.add_argument("--format", choices=["text", "md"], default="text")
    parser.add_argument("--json", action="store_true", help="stdout-এ JSON (agent contract)")
    args = parser.parse_args(argv)

    def say(*a, **k):
        print(*a, file=sys.stderr if args.json else sys.stdout, **k)

    result = {"ok": True}  # TODO: আসল probe
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        say(f"ok={result['ok']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''

REGISTRY_STUB = """  - path: ops/ci/{name}
    category: ops
    purpose: {purpose}
    when: TODO কখন চালাতে হয়
    command: python3 ops/ci/{name} --check
    requires: Python 3.11+
    help_safe: true"""


def scaffold(name: str, purpose: str) -> tuple[str, str]:
    clean = Path(name).name
    if not clean.endswith(".py") or clean != name.strip() or ".." in clean:
        raise ValueError(f"name must be a bare .py filename, got: {name!r}")
    body = SKELETON.replace("PURPOSE_LINE", purpose or "TODO: এক লাইনে purpose")
    stub = REGISTRY_STUB.format(name=clean, purpose=(purpose or "TODO purpose"))
    return clean, body, stub


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", help="নতুন script-এর filename (bare .py, যেমন my_check.py)")
    parser.add_argument("--purpose", default="", help="এক লাইনের purpose (docstring + registry-তে যায়)")
    parser.add_argument("--write", action="store_true", help="সত্যিই ops/ci/<name> লেখো (ডিফল্ট dry-run)")
    parser.add_argument("--root", default=str(ROOT), help="repo root (default: parents[2])")
    parser.add_argument("--json", action="store_true", help="stdout-এ JSON (agent contract)")
    args = parser.parse_args(argv)
    out_stream = sys.stderr if args.json else sys.stdout

    try:
        clean, body, stub = scaffold(args.name, args.purpose)
    except ValueError as exc:
        print(f"error: {exc}", file=out_stream)
        return 2
    target = Path(args.root) / "ops/ci" / clean
    rel = f"ops/ci/{clean}"
    if target.exists():
        print(f"refusing to overwrite existing file: {rel}", file=out_stream)
        return 1
    written = False
    if args.write:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
        written = True
    report = {"path": rel, "written": written, "dry_run": not written,
              "registry_stub": stub,
              "next_steps": ["manual_tools.yml-এ registry stub যোগ করুন",
                             "tests/ci/-এ contract test লিখুন",
                             "python3 ops/ci/generate_agent_catalog.py --write",
                             "python3 ops/ci/repo_surface_manifest.py --write"]}
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"{'wrote' if written else 'dry-run (no file written)'}: {rel}", file=out_stream)
        print("registry stub (manual_tools.yml-এ যোগ করুন):", file=out_stream)
        print(stub, file=out_stream)
        print("next steps:", file=out_stream)
        for step in report["next_steps"]:
            print(f"  - {step}", file=out_stream)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
