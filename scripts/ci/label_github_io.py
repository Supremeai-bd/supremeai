#!/usr/bin/env python3
"""লেবেল-সংশ্লিষ্ট GitHub I/O — guard ও migration-এর একমাত্র পথ (#2049)।

বাংলা মন্তব্য
=============
`label_invariant_guard.py` (যে মাপে) আর `label_migrate.py` (যে ঠিক করে) — দুটোই
একই দুই কাজ করে: খোলা আইটেম পড়া, আর একটি লেবেল যোগ/মুছা। প্রথম সংস্করণে দুটোই
নিজের কপি রাখত, আর `detect_new_duplicates` ঠিকই ধরেছিল
(`label_invariant_guard.py:172-180 ↔ label_migrate.py:111-119`)। গার্ডের কোড
নকল হলে এক পাশে বাগ ঠিক করে অন্য পাশে ভুলে যাওয়া স্বাভাবিক — তাই I/O এক জায়গায়।

নীতি
----
* **শুধুই পাঠ/একক-লেবেল লেখা**: কোনো ইস্যু close, claim, বা assignee বদল নয়।
* **fail-closed**: `gh` ব্যর্থ হলে `RuntimeError`, নীরব খালি তালিকা নয় (নাহলে
  "০ লঙ্ঘন" আর "API ডাউন" একই উত্তর হতো)।
* **404 = সফল মোছা**: লেবেলটা ছিলই না — কাজ হয়ে গেছে।
"""

from __future__ import annotations

import json
import subprocess  # nosec B404 - static list-argv gh invocation only
from urllib.parse import quote

#: বাংলা: gh-এর এই gh-সংস্করণে `--slurp` নেই, তাই পেজগুলো আলাদা JSON লাইন হিসেবে আসে।
ISSUES_QUERY = "repos/{repo}/issues?state=open&per_page=100"


def fetch_open_items(repo: str, *, timeout: int = 120) -> list[dict]:
    """বাংলা: খোলা ইস্যু+PR — `{"number": int, "labels": [str]}` তালিকা।

    pagination নিজে করি: `gh api --paginate` প্রতি পেজে একটি JSON অ্যারে দেয়, লাইন-প্রতি।
    """
    cmd = ["gh", "api", "--paginate", ISSUES_QUERY.format(repo=repo)]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)  # nosec B603
    if result.returncode != 0:
        raise RuntimeError(f"gh api failed: {result.stderr.strip()[:300]}")

    items: list[dict] = []
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        parsed = json.loads(line)
        for item in parsed if isinstance(parsed, list) else [parsed]:
            if isinstance(item, dict) and "number" in item:
                items.append({
                    "number": item["number"],
                    "labels": [label["name"] for label in item.get("labels") or []
                               if isinstance(label, dict) and label.get("name")],
                })
    return items


def add_label(repo: str, number: int, label: str, *, timeout: int = 60) -> None:
    """বাংলা: একটি লেবেল যোগ — ব্যর্থ হলে raise (নীরব নয়)।"""
    result = subprocess.run(  # nosec B603
        ["gh", "api", "-X", "POST", f"repos/{repo}/issues/{number}/labels", "-f", f"labels[]={label}"],
        capture_output=True, text=True, timeout=timeout, check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"add {label} to #{number} failed: {result.stderr.strip()[:200]}")


def remove_label(repo: str, number: int, label: str, *, timeout: int = 60) -> None:
    """বাংলা: একটি লেবেল মোছা — লেবেলটা না থাকলে (404) সেটাই সফল ফলাফল।"""
    result = subprocess.run(  # nosec B603
        ["gh", "api", "-X", "DELETE",
         f"repos/{repo}/issues/{number}/labels/{quote(label, safe='')}"],
        capture_output=True, text=True, timeout=timeout, check=False,
    )
    if result.returncode != 0 and "404" not in (result.stderr or ""):
        raise RuntimeError(f"remove {label} from #{number} failed: {result.stderr.strip()[:200]}")


# ── queue-state লেবেলের এক সত্য (#2049) ──────────────────────────────────────
# বাংলা: `queue:needs-fix` SSOT-এ **retired** (উত্তরসূরি `hold:needs-fix`), কিন্তু
# পাঁচটি মডিউল নিজের কপিতে পুরনো নাম লিখত। ফল: sync চললেই `queue:needs-fix` আর
# `hold:needs-fix` একসাথে বসে (লাইভে #2014-এ ঘটেছে)। এখন সবাই SSOT পড়ে।
def canonical_labels(*names: str) -> tuple[str, ...]:
    """বাংলা: প্রতিটি নামের ক্যানন রূপ (alias হলে উত্তরসূরি), ক্রম অপরিবর্তিত।"""
    try:
        from label_invariant_guard import Policy
        policy = Policy.load()
    except Exception:  # noqa: BLE001 - SSOT পড়া না গেলে নাম অপরিবর্তিত (fail-open নয়, নীরবও নয়)
        return tuple(names)
    return tuple(policy.canonical(name) for name in names)


def retired_labels(axis: str | None = None) -> tuple[str, ...]:
    """বাংলা: SSOT-এ অবসর ঘোষিত নাম — **পড়ার** তালিকায় এগুলো থাকতেই হবে।

    লেখার নাম ক্যানন (`canonical_labels`), কিন্তু ফিল্ডে পুরনো নাম এখনো থাকতে পারে;
    সেটি উপেক্ষা করা মানে একটি hold-করা PR-কে "সুস্থ" বলে ঘোষণা করা — ঠিক এই বাগটাই
    দুবার ঘটেছে (parallel-CI + landing guard)।
    """
    try:
        from label_invariant_guard import Policy
        return tuple(sorted(Policy.load().retired_names(axis)))
    except Exception:  # noqa: BLE001 - SSOT পড়া না গেলে খালি (নীরব নয়: কলকারীর default থাকে)
        return ()
