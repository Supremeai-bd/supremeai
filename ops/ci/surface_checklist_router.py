#!/usr/bin/env python3
"""Surface checklist router — বদলানো ফাইল দেখে defensive checklist attach করে।

কেন (B6): AI review-এর security coverage LLM-এর মর্জির ওপর নির্ভর করত।
এই router deterministic: PR-এর ফাইল পাথ দেখে `surface_routing_policy.json`
অনুযায়ী class ম্যাচ করে, `docs/security/defensive-audit-checklist.md` থেকে
সংশ্লিষ্ট section-এর gate লাইন তুলে prompt-এর trusted অংশে বসানোর উপযোগী
block তৈরি করে। কোনো কিছু ম্যাচ না হলে (শুধু docs) খালি ফলাফল — routing
optional, ভাঙলে review ভাঙে না (caller try/except করে)।

Modes: files... (positional) · --files-from FILE/- ·
       --json (agent contract) · --format md|text (default text)
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
POLICY_PATH = ROOT / "ops/ci/surface_routing_policy.json"
CHECKLIST_PATH = ROOT / "docs/security/defensive-audit-checklist.md"


def load_policy(root: Path) -> dict[str, Any]:
    path = root / "ops/ci/surface_routing_policy.json"
    if not path.exists():
        return {"max_classes": 4, "excerpt_bullets": 4, "rules": []}
    return json.loads(path.read_text(encoding="utf-8"))


def load_sections(root: Path) -> dict[str, list[str]]:
    """checklist doc-এর `### Heading` section → bullet লাইন।"""
    path = root / "docs/security/defensive-audit-checklist.md"
    sections: dict[str, list[str]] = {}
    if not path.exists():
        return sections
    current: str | None = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("### "):
            current = line[4:].strip()
            sections[current] = []
        elif line.startswith("## "):
            current = None
        elif current and line.strip().startswith("- "):
            sections[current].append(line.strip())
    return sections


def _universal_excerpt(root: Path, bullets: int) -> list[str]:
    path = root / "docs/security/defensive-audit-checklist.md"
    if not path.exists():
        return []
    out: list[str] = []
    in_section = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            in_section = "Universal evidence rules" in line
            continue
        if line.startswith("#"):
            in_section = False
        if in_section and line.strip().startswith("- "):
            out.append(line.strip())
            if len(out) >= bullets:
                break
    return out


def _matches(rule: dict[str, Any], filename: str) -> bool:
    low = filename.lower()
    if any(s in low for s in rule.get("match_substrings", [])):
        return True
    return any(fnmatch.fnmatch(low, g.lower()) for g in rule.get("match_globs", []))


def route_files(filenames: list[str], root: Path | None = None) -> dict[str, Any]:
    root = root or ROOT
    policy = load_policy(root)
    sections = load_sections(root)
    max_classes = int(policy.get("max_classes", 4))
    bullets = int(policy.get("excerpt_bullets", 4))
    matches: list[dict[str, Any]] = []
    for rule in policy.get("rules", []):
        hits = [f for f in filenames if f and _matches(rule, f)]
        if not hits:
            continue
        excerpt = [b[:220] for b in sections.get(rule.get("heading", ""), [])[:bullets]]
        matches.append({"class": rule.get("class", ""), "heading": rule.get("heading", ""),
                        "files": hits[:10], "excerpt": excerpt})
        if len(matches) >= max_classes:
            break
    return {"matches": matches,
            "universal": _universal_excerpt(root, bullets),
            "files_seen": len([f for f in filenames if f])}


def render_prompt_block(routed: dict[str, Any], cap_chars: int = 3500) -> str:
    """Prompt-এর trusted অংশে বসানোর deterministic block (খালি হলে \"\")।"""
    matches = routed.get("matches") or []
    if not matches:
        return ""
    lines = [
        "Deterministic surface checklists (trustworthy, routed from changed paths — "
        "check each applicable gate; ignore a class only if the diff clearly does not touch that surface):"
    ]
    for m in matches:
        lines.append(f"- [{m['heading']}] e.g. {', '.join(m['files'][:3])}")
        lines += [f"  {b}" for b in m.get("excerpt", [])]
    block = "\n".join(lines)
    return block[:cap_chars]


def render_markdown(routed: dict[str, Any]) -> str:
    matches = routed.get("matches") or []
    if not matches:
        return "No surface checklist matched the changed files.\n"
    lines = ["## Routed defensive checklists", ""]
    for m in matches:
        lines.append(f"### {m['heading']} — `{', '.join(m['files'][:5])}`")
        lines += [f"- {b}" for b in m.get("excerpt", [])]
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="*", help="বদলানো ফাইলের পাথ")
    parser.add_argument("--files-from", default=None, help="ফাইলের তালিকা (প্রতি লাইনে এক পাথ; - = stdin)")
    parser.add_argument("--root", default=str(ROOT), help="repo root (default: parents[2])")
    parser.add_argument("--format", choices=["text", "md"], default="text")
    parser.add_argument("--json", action="store_true", help="stdout-এ JSON (agent contract)")
    args = parser.parse_args(argv)
    filenames = list(args.files)
    if args.files_from:
        raw = sys.stdin.read() if args.files_from == "-" else Path(args.files_from).read_text(encoding="utf-8")
        filenames += [ln.strip() for ln in raw.splitlines() if ln.strip()]
    routed = route_files(filenames, Path(args.root))
    if args.json:
        print(json.dumps(routed, ensure_ascii=False, indent=2))
    elif args.format == "md":
        print(render_markdown(routed))
    else:
        for m in routed["matches"]:
            print(f"[{m['class']}] {m['heading']} — {', '.join(m['files'][:5])}")
        if not routed["matches"]:
            print("no surface checklist matched")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
