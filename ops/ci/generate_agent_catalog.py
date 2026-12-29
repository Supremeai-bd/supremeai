#!/usr/bin/env python3
"""Agent catalog generator — ops CLI + Tower tools + manual registry এক জায়গায়।

কেন: agent-এর কাছে কোন tool আছে, কীভাবে চালাতে হয় — তার SSOT এখন তিন
জায়গায় ছড়ানো (ops/ci script গুলো, infra/mcp-control-plane-এর Tower
registration, docs/runbooks/manual_tools.yml)। এই generator তিনটিকে এক
machine-readable catalog-এ (docs/generated/agent_catalog.json + .md)
merge করে — CLI-Anything-এর "auto SKILL/catalog generation" pattern।

উৎস (সবই repo-র বিদ্যমান SSOT, নতুন metadata হাতে লিখতে হয় না):
- ops CLI: ops/ci/*.py AST parse (docstring প্রথম লাইন + argparse flags +
  main আছে কিনা + --json/--format support)
- Tower tools: infra/mcp-control-plane/src/tools/*.ts-এ server.tool /
  registerTool registration (name + description)
- Manual registry: docs/runbooks/manual_tools.yml (path অনুযায়ী merge)

Modes:
  (default)   counts summary ছাপে
  --write     docs/generated/agent_catalog.{json,md} লেখে
  --check     committed catalog-এর সঙ্গে তুলনা; drift হলে exit 1
  --json      stdout-এ JSON (check মোডের human লাইন stderr-এ — agent contract)
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
OUT_JSON = ROOT / "docs/generated/agent_catalog.json"
OUT_MD = ROOT / "docs/generated/agent_catalog.md"

_TOOL_CALL_RE = re.compile(r'(?:server\.tool|registerTool)\(\s*"([^"]+)"')
_STR_RE = re.compile(r'"((?:[^"\\]|\\.)*)"')
_DESC_RE = re.compile(r'description:\s*"((?:[^"\\]|\\.)*)"')


def _clean_desc(text: str) -> str:
    text = text.replace('\\"', '"').replace("\\\\", "\\")
    return re.sub(r"\s+", " ", text).strip()[:300]


def parse_manual_tools(root: Path) -> dict[str, dict[str, str]]:
    """manual_tools.yml-এর সরল line-parser (এই ফাইলের সমতল আকৃতির জন্য)।"""
    path = root / "docs/runbooks/manual_tools.yml"
    entries: dict[str, dict[str, str]] = {}
    if not path.exists():
        return entries
    current: dict[str, str] | None = None
    for raw in path.read_text(encoding="utf-8").splitlines():
        if raw.startswith("  - path:"):
            current = {}
            entries[raw.split(":", 1)[1].strip()] = current
        elif current is not None and raw.startswith("    ") and ": " in raw:
            key, _, val = raw.strip().partition(": ")
            current[key.strip()] = val.strip()
    return entries


def parse_ops_cli(path: Path) -> dict[str, Any]:
    """একটি ops/ci script-এর AST থেকে catalog entry।"""
    entry: dict[str, Any] = {"path": path.as_posix(), "purpose": "", "flags": [],
                             "has_main": False, "supports_json": False, "has_format_flag": False}
    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
    except (SyntaxError, UnicodeDecodeError):
        entry["parse_error"] = True
        return entry
    doc = ast.get_docstring(tree) or ""
    entry["purpose"] = doc.splitlines()[0].strip() if doc.splitlines() else ""
    flags: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "main" and node.col_offset == 0:
            entry["has_main"] = True
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "add_argument":
            for arg in node.args:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value.startswith("-"):
                    if arg.value not in flags:
                        flags.append(arg.value)
                    break
    entry["flags"] = flags
    # Manual argv স্ক্যানও চেনা হয়: `"--json" in sys.argv` / `in args`
    # প্যাটার্ন (argparse ছাড়া হাতে পার্স করা script-এর জন্য)।
    entry["supports_json"] = ("--json" in flags
                           or '"--json" in' in source or "'--json' in" in source)
    entry["has_format_flag"] = "--format" in flags
    return entry


def parse_tower_tools(root: Path) -> list[dict[str, Any]]:
    """src/tools/*.ts থেকে server.tool/registerTool registration তালিকা।"""
    tools_dir = root / "infra/mcp-control-plane/src/tools"
    found: dict[str, dict[str, Any]] = {}
    if not tools_dir.is_dir():
        return []
    for ts_file in sorted(tools_dir.glob("*.ts")):
        text = ts_file.read_text(encoding="utf-8", errors="replace")
        for m in _TOOL_CALL_RE.finditer(text):
            name = m.group(1)
            if name in found:
                continue
            chunk = text[m.end(): m.end() + 700]
            desc = ""
            rest = chunk.lstrip()
            if rest.startswith(","):
                rest = rest[1:].lstrip()
                if rest.startswith('"'):
                    sm = _STR_RE.match(rest)
                    if sm:
                        desc = sm.group(1)
            if not desc:
                dm = _DESC_RE.search(chunk)
                desc = dm.group(1) if dm else ""
            found[name] = {
                "name": name,
                "wire_name": name.replace(".", "_"),
                "domain": name.split(".")[0] if "." in name else "misc",
                "description": _clean_desc(desc),
                "source_file": ts_file.name,
            }
    return [found[k] for k in sorted(found)]


def build_catalog(root: Path) -> dict[str, Any]:
    manual = parse_manual_tools(root)
    ops_entries: list[dict[str, Any]] = []
    ops_dir = root / "ops/ci"
    if ops_dir.is_dir():
        for py in sorted(ops_dir.glob("*.py")):
            rel = py.relative_to(root).as_posix()
            entry = parse_ops_cli(py)
            entry["path"] = rel
            reg = manual.get(rel)
            entry["manual"] = (
                {"category": reg.get("category", ""), "command": reg.get("command", ""),
                 "help_safe": reg.get("help_safe") == "true"}
                if reg else None
            )
            ops_entries.append(entry)
    tower = parse_tower_tools(root)
    missing = sorted(p for p in manual if not (root / p).exists())
    return {
        "generatedBy": "ops/ci/generate_agent_catalog.py",
        "counts": {"ops_cli": len(ops_entries), "tower_tools": len(tower),
                   "manual_tools": len(manual), "manual_missing_on_disk": len(missing)},
        "ops_cli": ops_entries,
        "tower_tools": tower,
        "manual_missing_on_disk": missing,
    }


def _cell(text: str, limit: int) -> str:
    return re.sub(r"\s+", " ", str(text)).replace("|", "\\|")[:limit]


def render_markdown(catalog: dict[str, Any]) -> str:
    c = catalog["counts"]
    lines = [
        "# Agent Catalog (auto-generated)",
        "",
        "> AUTO-GENERATED by `ops/ci/generate_agent_catalog.py` — DO NOT EDIT BY HAND.",
        "> Regenerate: `python3 ops/ci/generate_agent_catalog.py --write` · CI gate: `--check` (exit 1 when stale)",
        "",
        f"- Ops CLI scripts: **{c['ops_cli']}** · Tower tools: **{c['tower_tools']}** · "
        f"Manual registry entries: **{c['manual_tools']}** (missing on disk: {c['manual_missing_on_disk']})",
        "",
        "## Tower tools",
        "",
        "| Tool | Domain | Description |",
        "|---|---|---|",
    ]
    for t in catalog["tower_tools"]:
        lines.append(f"| `{t['name']}` | {t['domain']} | {_cell(t['description'], 110)} |")
    lines += ["", "## Ops CLI (ops/ci)", "", "| Script | Purpose | --json | Manual |", "|---|---|---|---|"]
    for e in catalog["ops_cli"]:
        lines.append(
            f"| `{e['path']}` | {_cell(e['purpose'], 90)} | "
            f"{'yes' if e['supports_json'] else ('--format' if e.get('has_format_flag') else 'no')} | "
            f"{'yes' if e.get('manual') else '-'} |"
        )
    lines.append("")
    return "\n".join(lines)


def _diff_lists(old: list[dict], new: list[dict], key: str) -> tuple[list[str], list[str], list[str]]:
    old_map = {str(e.get(key)): e for e in old}
    new_map = {str(e.get(key)): e for e in new}
    added = sorted(set(new_map) - set(old_map))
    removed = sorted(set(old_map) - set(new_map))
    changed = sorted(k for k in set(old_map) & set(new_map) if old_map[k] != new_map[k])
    return added, removed, changed


def diff_catalogs(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    oa, orr, oc = _diff_lists(old.get("ops_cli", []), new.get("ops_cli", []), "path")
    ta, tr, tc = _diff_lists(old.get("tower_tools", []), new.get("tower_tools", []), "name")
    return {"drift": bool(oa or orr or oc or ta or tr or tc),
            "ops_added": oa, "ops_removed": orr, "ops_changed": oc,
            "tower_added": ta, "tower_removed": tr, "tower_changed": tc}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(ROOT), help="repo root (default: script-এর parents[2])")
    parser.add_argument("--write", action="store_true", help="docs/generated/agent_catalog.{json,md} লেখো")
    parser.add_argument("--check", action="store_true", help="committed catalog-এর সঙ্গে তুলনা (drift হলে exit 1)")
    parser.add_argument("--json", action="store_true", help="stdout-এ JSON (agent contract)")
    args = parser.parse_args(argv)
    root = Path(args.root)

    def say(*a, **k):
        print(*a, file=sys.stderr if args.json else sys.stdout, **k)

    catalog = build_catalog(root)
    out_json = root / "docs/generated/agent_catalog.json"

    if args.check:
        if not out_json.exists():
            say("catalog missing — run with --write first")
            return 1
        committed = json.loads(out_json.read_text(encoding="utf-8"))
        committed.pop("generatedAt", None)
        report = diff_catalogs(committed, catalog)
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            if report["drift"]:
                for section in ("ops_added", "ops_removed", "ops_changed",
                                "tower_added", "tower_removed", "tower_changed"):
                    for item in report[section]:
                        say(f"  {section}: {item}")
                say("DRIFT: catalog stale — run `python3 ops/ci/generate_agent_catalog.py --write`")
            else:
                say("OK: agent catalog up to date")
        return 1 if report["drift"] else 0

    if args.write:
        out_json.parent.mkdir(parents=True, exist_ok=True)
        payload = {"generatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), **catalog}
        out_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        (root / "docs/generated/agent_catalog.md").write_text(render_markdown(catalog), encoding="utf-8")
        say(f"wrote {out_json.relative_to(root)} + agent_catalog.md")

    if args.json:
        print(json.dumps(catalog, ensure_ascii=False, indent=2))
    else:
        c = catalog["counts"]
        say(f"ops_cli={c['ops_cli']} tower_tools={c['tower_tools']} manual_tools={c['manual_tools']} "
            f"manual_missing_on_disk={c['manual_missing_on_disk']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
