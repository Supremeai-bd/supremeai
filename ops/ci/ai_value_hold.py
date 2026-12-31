#!/usr/bin/env python3
"""Low-benefit AI verdict holds the PR like a CI failure (owner decision, 2026-12-11).

বাংলা: AI-র **উপকার**-score `low_value_hold`-এর (ডিফল্ট ৪০) নিচে হলে PR-এ `hold:needs-fix` + মার্কার `ai:low-value`।
trusted landing guard (`active_review_hold`), queue rank ও consolidation সবাই `hold:needs-fix` মানে → merge হয় না,
আলাদা থাকে; `ai:low-value` দিয়ে admin সব low-value PR এক filter-এ দেখেন। সিদ্ধান্ত: **Close** = বন্ধ; **Approve** =
override (owner_approval দুটোই সরায়; একই diff-এ AI আর hold দেয় না)। নতুন commit-এ উপকার ≥ সীমা হলে AI নিজেই সরায়।
মার্কার = মালিকানা: মার্কার ছাড়া (মানুষের দেওয়া) `hold:needs-fix` কখনো সরানো হয় না। AI রায় না পেলে অবস্থা অক্ষত।
"""

from __future__ import annotations

import base64
import json
import re
from urllib.parse import quote
from typing import Any, Callable

LABEL = "hold:needs-fix"
MARKER_LABEL = "ai:low-value"
DATA_PREFIX = "<!-- ai-pr-review-data:"


def read_data(body: str) -> dict | None:
    """বাংলা: AI-comment-এর base64 JSON (diff, ci, review, model, hold) — ভাঙা/অনুপস্থিত হলে None।"""
    found = re.search(re.escape(DATA_PREFIX) + r"([A-Za-z0-9+/=]+) -->", str(body or ""))
    try:
        data = json.loads(base64.b64decode(found.group(1)).decode("utf-8")) if found else None
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def decide(value: int | None, threshold: int, diff_fp: str, prior_hold: str, labels: set[str]) -> tuple[str, str]:
    """Pure: (action, hold-record)। action ∈ add | remove | clear | none; record = যে diff-এ AI hold দিয়েছে।

    বাংলা: clear = শুধু মার্কার সরানো (admin এই diff-এ `hold:needs-fix` সরিয়ে override করেছেন)।
    """
    if value is None:
        return "none", prior_hold  # বাংলা: LLM রায় নেই → আগের অবস্থা অক্ষত (hold ছাড়াও নয়, নতুনও নয়)
    if threshold > 0 and value < threshold:
        if prior_hold == diff_fp and LABEL not in labels:
            return ("clear" if MARKER_LABEL in labels else "none"), diff_fp  # বাংলা: override মান্য
        return ("none" if {LABEL, MARKER_LABEL} <= labels else "add"), diff_fp
    return ("remove" if MARKER_LABEL in labels else "none"), ""


def note(value: int, threshold: int) -> str:
    # বাংলা (fix(ci) #3166, future-work #4): শ্রেণি-স্পষ্টীকরণ — এটি AI low-value
    # **Admin-Approval Hold** (failed-CI নয়); আচরণ অপরিবর্তিত (merge-block + queue-বাইরে)।
    return (f"⛔ উপকার {value}/100 (<{threshold}) — AI low-value **Admin-Approval Hold** (`{LABEL}`): "
            "failed-CI নয়, তবে merge আটকানো ও queue/bundle-এর বাইরে। "
            "সিদ্ধান্ত: **Close** করুন, অথবা merge চাইলে org owner **Approve** করুন (এই diff-এ AI আর hold দেবে না)।")


def apply(repo: str, number: int, action: str, run: Callable[[list[str]], Any]) -> bool:
    """বাংলা: শুধু এই দুটি label যোগ/সরানো — আর কিছু নয় (approve/close/merge কখনো নয়)। সব সফল হলে True।"""
    cmds = []
    if action == "add":
        cmds.append(["gh", "api", "-X", "POST", f"repos/{repo}/issues/{number}/labels",
                     "-f", f"labels[]={LABEL}", "-f", f"labels[]={MARKER_LABEL}"])
    for label in {"remove": (MARKER_LABEL, LABEL), "clear": (MARKER_LABEL,)}.get(action, ()):
        cmds.append(["gh", "api", "-X", "DELETE", f"repos/{repo}/issues/{number}/labels/{quote(label, safe='')}"])
    return all(getattr(run(cmd), "returncode", 1) == 0 for cmd in cmds)


def settle(value: int | None, threshold: int, diff_fp: str, prior: dict | None, labels: set[str],
           applier: Callable[[str], bool]) -> tuple[str, str]:
    """বাংলা: সিদ্ধান্ত + label প্রয়োগ → (comment-এ লেখার hold-record, comment-এর নোট বা "")।

    label যোগ ব্যর্থ হলে record খালি — নইলে পরের রান সেটাকে admin-override ভেবে hold আর দিত না।
    """
    action, hold = decide(value, threshold, diff_fp, str((prior or {}).get("hold") or ""), labels)
    if action != "none" and not applier(action) and action == "add":
        return "", ""
    held = action == "add" or (action == "none" and LABEL in labels and MARKER_LABEL in labels)
    return hold, (note(int(value), threshold) if value is not None and hold and held else "")
