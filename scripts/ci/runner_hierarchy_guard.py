#!/usr/bin/env python3
"""Enforce Universal 4-Level Runner Hierarchy guard (constitutional, warn-only default)."""
from __future__ import annotations

import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WF = ROOT / ".github" / "workflows"
DEPLOY_NAME_RE = re.compile(r"deploy|release-publish|publish-release|cloudflare|vercel|render.*service|no-render-deploy|verify.*render.*service|attest", re.IGNORECASE)
ALLOW = {"evaluate-audit-timing", "detect-changes", "resolve-execution-tier"}

def split_jobs(text):
    jobs = {}
    for m in re.finditer(r"^  ([a-zA-Z0-9_-]+):\s*$", text, re.MULTILINE):
        name = m.group(1); start = m.end()
        n = re.search(r"^  [a-zA-Z0-9_-]+:\s*$", text[start:], re.MULTILINE)
        jobs[name] = text[start:start + n.start() if n else None]
    return jobs

CALL_RE = re.compile(r"^\s*uses:\s*\./\.github/workflows/([\w.-]+\.ya?ml)\s*$", re.MULTILINE)
NEEDS_RE = re.compile(r"^\s*needs:\s*(.+)$", re.MULTILINE)


def tier_gated_reusables(texts: dict[str, str]) -> set[str]:
    """বাংলা: reusable (`workflow_call`) ফাইলের job-এ preflight-এর নাম থাকে না — tier output caller-এর
    `with:` দিয়ে `inputs.*` হয়ে আসে। তাই ফাইলটা gated গণ্য শুধু যদি তার *প্রতিটি* caller job
    `needs`-এ resolve-execution-tier রাখে (একটাও ungated caller থাকলে নয়)।"""
    callers: dict[str, list[bool]] = {}
    for text in texts.values():
        for block in split_jobs(text).values():
            call = CALL_RE.search(block)
            if call:
                needs = NEEDS_RE.search(block)
                callers.setdefault(call.group(1), []).append(bool(needs and "resolve-execution-tier" in needs.group(1)))
    return {name for name, gates in callers.items() if gates and all(gates)}


def main() -> int:
    ap = argparse.ArgumentParser(); ap.add_argument("--strict", action="store_true"); args = ap.parse_args()
    issues = []
    texts = {p.name: p.read_text(encoding="utf-8", errors="ignore") for p in sorted(WF.glob("*.yml"))}
    tier_files = tier_gated_reusables(texts)
    for name_, t in texts.items():
        p = WF / name_
        has_preflight = ("resolve-execution-tier" in t) or ("resolve_execution_tier" in t)
        for name, block in split_jobs(t).items():
            if p.name in tier_files:
                continue  # বাংলা: প্রতিটি caller-ই resolve-execution-tier-এর পরে চলে — gate caller-এ
            runs = re.search(r"^\s*runs-on:\s*(.+)$", block, re.MULTILINE)
            if not runs or "ubuntu" not in runs.group(1): continue
            tm = re.search(r"^\s*timeout-minutes:\s*(\d+)", block, re.MULTILINE)
            minutes = int(tm.group(1)) if tm else 0
            gated = ("resolve-execution-tier" in block) or ("hierarchy-exception:" in block)
            if minutes >= 15 and not gated and not DEPLOY_NAME_RE.search(name) and name not in ALLOW:
                issues.append(f"{p.name}:{name} ubuntu timeout={minutes}m missing hierarchy gate/exception")
            if has_preflight and minutes >= 30 and "resolve-execution-tier" not in block and "hierarchy-exception:" not in block and not DEPLOY_NAME_RE.search(name):
                issues.append(f"{p.name}:{name} heavy({minutes}m) on ubuntu without resolve-execution-tier dependency")
    for i in issues: print(("ERROR" if args.strict else "WARN") + ": " + i)
    print(f"runner_hierarchy_guard: {len(issues)} issue(s) ({'strict' if args.strict else 'warn-only'})")
    return 1 if (issues and args.strict) else 0

if __name__ == "__main__": raise SystemExit(main())
