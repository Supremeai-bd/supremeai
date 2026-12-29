#!/usr/bin/env python3
"""generate_migration_inventory.py — alembic migration chain inventory (roadmap DB1).

বাংলা (roadmap 15 — Database & Cache, DB1 "Database schema ও migration
inventory", 2026-12-29): migration chain-এর প্রমাণভিত্তিক census — কোন revision,
কোন parent, কত branch/head। Multi-head chain পরবর্তী migration-এ fork তৈরি করে;
ইনভেন্টরি ছাড়া সেটা নীরব থাকে।

AST দিয়ে প্রতিটি versions/*.py-র `revision` / `down_revision` পড়ে (SQLAlchemy
import লাগে না — pure stdlib), chain integrity যাচাই করে:
  * unknown parent (down_revision বিদ্যমান কোনো revision-এ যায় না);
  * multiple heads (roadmap DB1 acceptance: migration parity/rollback proof
    একটাই head চায়);
  * duplicate revision id।

Output: docs/generated/migration_inventory.json (provenance stamped)।

CLI Modes:
  --write    artifact লেখো।
  --check    artifact fresh কি না + chain integrity (CI gate)।
  --self-test  synthetic chain-এ parser/integrity যাচাই।

Exit codes: 0 = pass; 1 = integrity violation/drift; 3 = malformed. Pure stdlib.
"""

from __future__ import annotations

import argparse
import ast
import json
import subprocess  # nosec B404 — static argv `git rev-parse` only
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERSIONS = ROOT / "apps" / "core" / "alembic_migrations" / "versions"
OUT_JSON = ROOT / "docs" / "generated" / "migration_inventory.json"


def _head(root: Path) -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=str(root),
            capture_output=True, text=True, check=True, timeout=15,
        ).stdout.strip() or "unknown"  # nosec B603 — list-argv, shell=False
    except Exception:
        return "unknown"


# বাংলা: পার্সিং-লজিক নিজে লিখি না — `apps/core/scripts/check_single_alembic_head.py`
# (M0-B guard) ইতিমধ্যে AnnAssign + tuple down_revision সঠিকভাবে পড়ে। Zero-New-
# Code-Clones নীতি মেনে সেই SSOT parser path-import করা হলো (pure stdlib)।
import importlib.util


def _load_head_checker():
    script = ROOT / "apps" / "core" / "scripts" / "check_single_alembic_head.py"
    spec = importlib.util.spec_from_file_location("audit_check_single_alembic_head", script)
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("audit_check_single_alembic_head", module)
    spec.loader.exec_module(module)
    return module


_head_checker = _load_head_checker()


def _file_for_revision(versions_dir: Path, root: Path, rev_id: str) -> str:
    """বাংলা: revision id → ফাইল relative path (SSOT parser ফাইল নাম রাখে না)।"""
    for path in sorted(versions_dir.glob("*.py")):
        if path.name == "__init__.py":
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
        except (OSError, SyntaxError):
            continue
        for node in tree.body:
            value = _head_checker._literal_from_assign(node, "revision")
            if value == rev_id:
                return path.relative_to(root).as_posix()
    return "(unknown file)"


def build(root: Path = ROOT) -> dict:
    versions_dir = root / "apps" / "core" / "alembic_migrations" / "versions"
    migrations: list[dict] = []
    unreadable: list[str] = []
    sql_files = sorted(p.name for p in versions_dir.glob("*.sql")) if versions_dir.is_dir() else []
    revision_map: dict[str, tuple] = {}
    if versions_dir.is_dir():
        # বাংলা: SSOT parser (check_single_alembic_head.py, M0-B) ব্যবহার — সে
        # AnnAssign ও tuple down_revision সঠিকভাবে পড়ে; duplicate/missing revision
        # হলে SystemExit দেয় (fail-loud চুক্তি এখানেও প্রযোজ্য)।
        revision_map = _head_checker.collect_revisions(versions_dir)
        for rev_id, parents in sorted(revision_map.items()):
            migrations.append({
                "revision": rev_id,
                "down_revision": list(parents),
                "file": _file_for_revision(versions_dir, root, rev_id),
            })

    revisions = [m["revision"] for m in migrations]
    duplicates = sorted({r for r in revisions if revisions.count(r) > 1})
    known = set(revisions)
    unknown_parents = sorted(
        {parent for m in migrations for parent in m["down_revision"] if parent not in known}
    )
    integrity_errors: list[str] = []
    heads: list[str] = []
    try:
        heads = sorted(_head_checker.find_heads(revision_map)) if revision_map else []
    except SystemExit as exc:
        # বাংলা: SSOT parser missing-parent পেলে SystemExit দেয় — inventory তার
        # কাজ করবে: তথ্য রেকর্ড করে integrity error হিসেবে জানানো (নীরব পাস নয়)।
        integrity_note = str(exc).strip() or "parent revision graph error"
        integrity_errors.append(integrity_note.removeprefix("ERROR: "))
        heads = []

    if len(heads) > 1:
        integrity_errors.append(f"multiple heads: {', '.join(heads)}")
    if duplicates:
        integrity_errors.append(f"duplicate revision ids: {', '.join(duplicates)}")
    if unknown_parents:
        integrity_errors.append(f"unknown down_revision parents: {', '.join(unknown_parents)}")

    return {
        "schema_version": "1.0",
        "generated_by": "ops/db/generate_migration_inventory.py (parser reused from apps/core/scripts/check_single_alembic_head.py)",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source_commit": _head(root),
        "python_migration_count": len(migrations),
        "sql_migration_count": len(sql_files),
        "sql_files": sql_files,
        "heads": heads,
        "unreadable_files": unreadable,
        "integrity_errors": integrity_errors,
        "migrations": migrations,
    }


def render_markdown(inv: dict) -> str:
    lines = [
        "# Migration inventory (roadmap DB1)",
        "",
        f"Source commit `{inv.get('source_commit', 'unknown')[:12]}` — "
        f"{inv['python_migration_count']} alembic revision(s), {inv['sql_migration_count']} SQL file(s), "
        f"{len(inv['heads'])} head(s).",
        "",
    ]
    if inv["integrity_errors"]:
        lines.append("Integrity errors (fail-closed):")
        for err in inv["integrity_errors"]:
            lines.append(f"- {err}")
        lines.append("")
    lines.append("| Revision | Parent | File |")
    lines.append("| -------- | ------ | ---- |")
    for m in inv["migrations"]:
        parent = ", ".join(m["down_revision"]) if m["down_revision"] else "(root)"
        lines.append(f"| `{m['revision']}` | `{parent}` | {m['file']} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true", help="write the inventory artifact")
    parser.add_argument("--check", action="store_true", help="chain integrity + artifact freshness")
    parser.add_argument("--self-test", action="store_true", help="validate on a synthetic chain")
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    if not (args.write or args.check):
        parser.error("choose one of --write / --check / --self-test")

    inventory = build(ROOT)
    if inventory["integrity_errors"]:
        for err in inventory["integrity_errors"]:
            print(f"::error::{err}", file=sys.stderr)
        print(f"[migration-inv] FAIL: {len(inventory['integrity_errors'])} chain integrity error(s)", file=sys.stderr)
        return 1

    if args.write:
        OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
        OUT_JSON.write_text(json.dumps(inventory, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        (OUT_JSON.with_suffix(".md")).write_text(render_markdown(inventory), encoding="utf-8")
        print(f"[migration-inv] wrote {OUT_JSON.relative_to(ROOT)} (+ .md): {inventory['python_migration_count']} revisions")
        return 0

    try:
        committed = json.loads(OUT_JSON.read_text(encoding="utf-8"))
    except FileNotFoundError:
        print(f"[migration-inv] FAIL: artifact missing — run --write", file=sys.stderr)
        return 1
    except json.JSONDecodeError as exc:
        print(f"[migration-inv] FAIL: artifact unreadable: {exc}", file=sys.stderr)
        return 3

    def mask(data: dict) -> dict:
        data = dict(data)
        data["generated_at"] = "MASKED"
        data["source_commit"] = "MASKED"
        return data

    if json.dumps(mask(committed), sort_keys=True) != json.dumps(mask(inventory), sort_keys=True):
        print("[migration-inv] FAIL: artifact stale vs current migrations — run --write", file=sys.stderr)
        return 1
    print(f"[migration-inv] PASS: {inventory['python_migration_count']} revisions, 1 head, chain intact")
    return 0


def self_test() -> int:
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        versions = root / "apps" / "core" / "alembic_migrations" / "versions"
        versions.mkdir(parents=True)
        (versions / "a_root.py").write_text('revision = "rev_a"\ndown_revision = None\n', encoding="utf-8")
        (versions / "b_child.py").write_text('revision = "rev_b"\ndown_revision = "rev_a"\n', encoding="utf-8")
        inv = build(root)
        assert inv["python_migration_count"] == 2
        assert inv["heads"] == ["rev_b"], inv["heads"]
        assert inv["integrity_errors"] == []

        (versions / "c_branch.py").write_text('revision = "rev_c"\ndown_revision = "rev_a"\n', encoding="utf-8")
        inv2 = build(root)
        assert len(inv2["heads"]) == 2 and any("multiple heads" in e for e in inv2["integrity_errors"])

        (versions / "d_orphan.py").write_text('revision = "rev_d"\ndown_revision = "ghost"\n', encoding="utf-8")
        inv3 = build(root)
        assert any("unknown down_revision" in e for e in inv3["integrity_errors"])
    print("[migration-inv] self-test PASS (parse, head detection, multi-head, unknown parent)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
