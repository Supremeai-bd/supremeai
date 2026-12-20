#!/usr/bin/env python3
"""script_health_auditor — স্ক্রিপ্ট-পুলের স্বয়ংক্রিয় স্বাস্থ্য-অডিট (auto-adapting)।

বাংলা: এই রিপোতে ৪০০+ স্ক্রিপ্ট; কোনগুলো বয়লারপ্লেট-ভারী (smart_common মাইগ্রেশনের
প্রার্থী), কোনগুলো ফুলে উঠছে (size-র‍্যাচেট ভাঙছে) — হাতে খুঁজলে বাসি হয়। এই অডিটর
প্রতি রানে লাইভ স্ক্যান করে র‍্যাঙ্ক-তালিকা দেয়, তাই কোডবেস বদলালে প্রার্থী-তালিকাও
নিজে থেকেই বদলায় — ম্যানুয়াল আপডেট দরকার নেই।

ব্যবহার:
    python scripts/quality/script_health_auditor.py            # টার্মিনাল রিপোর্ট
    python scripts/quality/script_health_auditor.py --json     | মেশিন-পাঠ্য
    python scripts/quality/script_health_auditor.py --check    | baseline-এর বিপরীতে র‍্যাচেট
    python scripts/quality/script_health_auditor.py --rebase   | baseline নতুন করে পিন
"""
from __future__ import annotations

import json
import re
import sys

__import__("sys").path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1])); from lib.smart_common import ROOT, SCRIPTS, cli, log, ok, write_json, die, read_json  # noqa: E402,E702

BASELINE = ROOT / "config" / "ci" / "script_health_baseline.json"

# বয়লারপ্লেট-মার্কার ও ওজন — বেশি ওজন = মাইগ্রেশনে বড় সাশ্রয়
MARKERS = {
    "path_parents": (re.compile(r"Path\(__file__\)\.resolve\(\)\.parents"), 2),
    "sys_path_insert": (re.compile(r"sys\.path\.insert"), 3),
    "inline_subprocess": (re.compile(r"subprocess\.run\("), 1),
    "argparse_boiler": (re.compile(r"argparse\.ArgumentParser\("), 1),
    "manual_which": (re.compile(r"shutil\.which"), 2),
    "manual_logfn": (re.compile(r"def (log|_log|print_status)\("), 2),
}
THRESHOLD = 6          # এর চেয়ে বেশি স্কোর = মাইগ্রেশন-প্রার্থী
TOP_N = 15             # রিপোর্টে সর্বোচ্চ প্রার্থী


def score_file(text: str) -> dict:
    """এক ফাইলের বয়লারপ্লেট-স্কোর — মার্কার-কাউন্ট × ওজনের যোগফল।"""
    hits: dict[str, int] = {}
    total = 0
    for name, (pat, weight) in MARKERS.items():
        n = len(pat.findall(text))
        if n:
            hits[name] = n
            total += n * weight
    return {"score": total, "hits": hits}


def audit() -> list[dict]:
    """পুরো scripts/ পুল স্ক্যান — git-ট্র্যাকড .py, র‍্যাঙ্কড ফল।"""
    rows: list[dict] = []
    for py in sorted(SCRIPTS.rglob("*.py")):
        if "__pycache__" in py.parts:
            continue
        try:
            text = py.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        s = score_file(text)
        rows.append({
            "path": py.relative_to(ROOT).as_posix(),
            "lines": len(text.splitlines()),
            **s,
        })
    return rows


def top_candidates(rows: list[dict]) -> list[dict]:
    return [r for r in rows if r["score"] >= THRESHOLD and "lib/smart_common" not in r["path"]]


def write_report(rows: list[dict], candidates: list[dict]) -> None:
    total_lines = sum(r["lines"] for r in rows)
    log(f"স্ক্যান: {len(rows)} স্ক্রিপ্ট, মোট {total_lines} লাইন")
    log(f"মাইগ্রেশন-প্রার্থী (স্কোর≥{THRESHOLD}): {len(candidates)} টি")
    for r in sorted(candidates, key=lambda x: -x["score"])[:TOP_N]:
        log(f"  [{r['score']:>3}] {r['path']} ({r['lines']}L) {r['hits']}")
    quick = sum(1 for r in rows if r["score"] == 0)
    log(f"পরিষ্কার স্ক্রিপ্ট (স্কোর ০): {quick}")


def do_check(candidates: list[dict], rows: list[dict]) -> None:
    """র‍্যাচেট: baseline থেকে স্কোর/পাঙ্কতি বাড়লে ব্যর্থ — ফাইল বাড়তে দেয় না।"""
    try:
        base = read_json(BASELINE, default=None)
    except Exception:
        die(f"baseline {BASELINE} নেই/ভাঙা — আগে --rebase চালাও")
    new = {c["path"]: c["score"] for c in candidates}
    total_score = sum(r["score"] for r in rows)
    grew = {p: (new.get(p, 0), s) for p, s in base.get("scores", {}).items()
            if new.get(p, 0) > s}
    added = sorted(set(new) - set(base.get("scores", {})))
    if grew or added or total_score > base.get("total_score", 0):
        print("[script] ❌ স্বাস্থ্য-র‍্যাচেট ভাঙল:", file=sys.stderr)
        for p, (n, s) in sorted(grew.items()):
            print(f"  বৃদ্ধি: {p} ({s}→{n})", file=sys.stderr)
        for p in added:
            print(f"  নতুন প্রার্থী: {p} (স্কোর {new[p]})", file=sys.stderr)
        if total_score > base.get("total_score", 0):
            print(f"  মোট স্কোর: {base.get('total_score')}→{total_score}", file=sys.stderr)
        die("বয়লারপ্লেট বাড়িয়েছ — smart_common-এ মাইগ্রেট করো বা --rebase যুক্তিসঙ্গত হলে চালাও")
    ok(f"র‍্যাচেট ঠিক: মোট স্কোর {total_score} ≤ {base.get('total_score')}")


def do_rebase(candidates: list[dict], rows: list[dict]) -> None:
    write_json(BASELINE, {
        "note": "script_health_auditor --rebase দিয়ে তৈরি; প্রার্থী-স্কোর র‍্যাচেট-বেসলাইন",
        "total_score": sum(r["score"] for r in rows),
        "scores": {c["path"]: c["score"] for c in candidates},
    })
    ok(f"baseline পিন হলো: {BASELINE.relative_to(ROOT)}")


def main() -> None:
    args = cli({"--json": bool, "--check": bool, "--rebase": bool}, desc="স্ক্রিপ্ট স্বাস্থ্য-অডিট")
    rows = audit()
    candidates = top_candidates(rows)
    if args.json:
        print(json.dumps({"candidates": candidates, "total_files": len(rows)}, indent=2))
        return
    write_report(rows, candidates)
    if args.rebase:
        do_rebase(candidates, rows)
    elif args.check:
        do_check(candidates, rows)


if __name__ == "__main__":
    main()
