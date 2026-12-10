#!/usr/bin/env python3
"""বাংলা: landing guard (`tiny_brain_pr_guard.py --recheck-candidate`) log থেকে block-কারণ পড়া।

guard এক লাইনে JSON (`{"decision": ..., "reason": ...}`) ছাপে; log-এ অন্য লাইনও থাকে (notice, gh output)।
কারণ শুধু JSON লাইন থেকে — শেষ বৈধ JSON-এর `reason`; কোনো মুক্ত-লেখা grep নয়, তাই অন্য লাইনে একই শব্দ থাকলেও
সিদ্ধান্ত বদলায় না। কিছু না পেলে খালি স্ট্রিং (caller তখন আগের মতোই লাল থাকে — fail-closed)।
"""
from __future__ import annotations

import json
import sys


def block_reason(lines: list[str]) -> str:
    reason = ""
    for line in lines:
        text = line.strip()
        if not text.startswith("{"):
            continue
        try:
            data = json.loads(text)
        except ValueError:
            continue
        if isinstance(data, dict) and "decision" in data:
            reason = str(data.get("reason") or "")
    return reason


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: landing_block_reason.py <recheck-log>", file=sys.stderr)
        return 2
    try:
        with open(args[0], encoding="utf-8", errors="replace") as stream:
            print(block_reason(stream.readlines()))
    except OSError:
        print("")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
