#!/usr/bin/env python3
"""Artifact preview — generated artifact গুলোর নিরাপদ সারাংশ preview।

কেন: docs/generated/-এর বড় JSON/MD/MMD artifact agent সরাসরি পড়লে
context ভরে যায়। এই preview read-only ভাবে প্রতিটি artifact-এর schema
সারাংশ দেয়: JSON-এর top-level keys ও list দৈর্ঘ্য, MD-এর শিরোনাম ও
লাইন সংখ্যা, MMD-এর node সংখ্যা — capped ও truncated সহ।

Modes: (default) docs/generated/-এর সব artifact ·
       paths... (এক বা একাধিক ফাইল যুক্তি হিসেবে) ·
       --json (agent contract; human লাইন stderr-এ)
আকার সীমা: ফাইল >2MB হলে preview skip করে note দেয়।
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 15
MAX_LINES = 60


def _json_summary(data: Any, depth: int = 0) -> Any:
    if depth > 2:
        return "..."
    if isinstance(data, dict):
        return {"type": "object", "keys": sorted(data)[:20],
                "preview": {k: _json_summary(v, depth + 1) for k, v in list(data.items())[:10]}}
    if isinstance(data, list):
        sample = data[0] if data else None
        return {"type": "list", "length": len(data),
                "item": _json_summary(sample, depth + 1) if sample is not None else None,
                "first_rows": [_json_summary(r, depth + 1) for r in data[:MAX_ROWS]] if data and not isinstance(data[0], dict) else
                              [(_json_summary(r, depth + 1) if not isinstance(r, dict) else
                                {k: r.get(k) for k in list(r)[:6]}) for r in data[:MAX_ROWS]]}
    if isinstance(data, str):
        return data[:120]
    return data


def preview_file(path: Path, root: Path) -> dict[str, Any]:
    rel = path.relative_to(root).as_posix() if path.is_relative_to(root) else path.name
    entry: dict[str, Any] = {"path": rel, "bytes": path.stat().st_size if path.exists() else 0}
    if not path.exists():
        entry["status"] = "missing"
        return entry
    if entry["bytes"] > MAX_BYTES:
        entry["status"] = "skipped-large"
        return entry
    entry["status"] = "ok"
    suffix = path.suffix.lower()
    text = path.read_text(encoding="utf-8", errors="replace")
    if suffix == ".json":
        try:
            entry["summary"] = _json_summary(json.loads(text))
        except json.JSONDecodeError as exc:
            entry["status"] = "invalid-json"
            entry["summary"] = str(exc)[:160]
    elif suffix == ".md":
        lines = text.splitlines()
        headings = [l for l in lines if l.startswith("#")][:10]
        entry["summary"] = {"type": "markdown", "lines": len(lines),
                            "headings": headings, "first_lines": lines[:MAX_LINES]}
    elif suffix == ".mmd":
        nodes = re.findall(r"\[([^\]]+)\]", text)
        entry["summary"] = {"type": "mermaid", "lines": len(text.splitlines()),
                            "node_labels": nodes[:MAX_ROWS], "node_count": len(nodes)}
    else:
        lines = text.splitlines()
        entry["summary"] = {"type": "text", "lines": len(lines), "first_lines": lines[:MAX_LINES]}
    return entry


def build_preview(root: Path, targets: list[Path] | None = None) -> dict[str, Any]:
    gen_dir = root / "docs/generated"
    paths = targets or (sorted(p for p in gen_dir.iterdir() if p.is_file()) if gen_dir.is_dir() else [])
    previews = [preview_file(p, root) for p in paths]
    return {"schema": 1, "artifacts": previews,
            "summary": {"total": len(previews),
                        "ok": sum(p["status"] == "ok" for p in previews),
                        "skipped": sum(p["status"] != "ok" for p in previews)}}


def render_markdown(report: dict[str, Any]) -> str:
    lines = [f"## Generated artifacts: {report['summary']['ok']}/{report['summary']['total']} previewable", ""]
    for p in report["artifacts"]:
        lines.append(f"- `{p['path']}` ({p['bytes']} B) — {p['status']}")
        summ = p.get("summary")
        if isinstance(summ, dict) and summ.get("type") == "list":
            lines.append(f"  - list length: {summ.get('length')}")
        elif isinstance(summ, dict) and summ.get("type") == "object":
            lines.append(f"  - keys: {', '.join(summ.get('keys', [])[:10])}")
        elif isinstance(summ, dict):
            lines.append(f"  - type: {summ.get('type')}, lines: {summ.get('lines')}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", help="preview করার ফাইল (ডিফল্ট: docs/generated/*)")
    parser.add_argument("--root", default=str(ROOT), help="repo root (default: parents[2])")
    parser.add_argument("--format", choices=["text", "md"], default="text")
    parser.add_argument("--json", action="store_true", help="stdout-এ JSON (agent contract)")
    args = parser.parse_args(argv)
    root = Path(args.root)
    targets = [Path(p) if Path(p).is_absolute() else root / p for p in args.paths] or None
    report = build_preview(root, targets)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif args.format == "md":
        print(render_markdown(report))
    else:
        for p in report["artifacts"]:
            print(f"[{p['status']}] {p['path']} ({p['bytes']} B)")
        print(f"artifacts: ok={report['summary']['ok']}/{report['summary']['total']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
