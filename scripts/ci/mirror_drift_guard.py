"""Guard: detect mirror/duplicate script files across scripts/, scripts/ops/, scripts/security/.

Reports pairs of files sharing a basename and whether they are identical or drifted.
Exit 0 always (report-only); use --strict to fail on drift.

বাংলা (audit 2026-12-07, Batch 1.4):
  আগে এই গার্ড শুধু ops-maintenance.yml-এ "report-only" হিসেবে চলত, `--strict`
  কখনো দেওয়া হতো না — মানে drift পেলেও কখনো লাল হতো না। এখন এটা
  run_all_guards.py-এর রোস্টারে `--strict` সহ চলে।

  `__init__.py` বাদ দেওয়া হয়েছে (BULKHEAD_TRIVIAL):
  খালি `__init__.py`-দের sha সবই `e3b0c44298fc…` (empty-string sha256) — বাইট-সমান
  হলে তো কোনো drift-ই নেই; আর যেগুলো আলাদা (রিপোর্টে ১–১২ লাইনের re-export)
  সেগুলো প্যাকেজ marker, mirror-করা script নয়। basename-ভিত্তিক এই গার্ড
  `__init__.py`-কে "একই ফাইলের কপি" ভেবে ভুল করে — এবং `mirror_registry.json`-এ
  কোনো `__init__` pair নেই (grep: 0), তাই এটি সত্যিকারের mirror চুক্তির অংশ নয়।
  এটাই ছিল একমাত্র drift; এটা ছাড়া `--strict` আজই সবুজ।
"""
import argparse
import hashlib
import os
import sys
from collections import defaultdict


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


#: প্যাকেজ marker — mirror করা script নয়। basename-ভিত্তিক pairing এগুলোতে
#: অর্থহীন (উপরের docstring-এ কারণ)। নতুন বাদ যোগ করার আগে প্রমাণ লাগবে।
BULKHEAD_TRIVIAL = frozenset({"__init__.py"})


def find_mirrors(roots):
    by_name = defaultdict(list)
    for root in roots:
        if not os.path.isdir(root):
            continue
        for dirpath, _, files in os.walk(root):
            for fn in files:
                if fn.endswith(".py") and fn not in BULKHEAD_TRIVIAL:
                    by_name[fn].append(os.path.join(dirpath, fn))
    return {k: v for k, v in by_name.items() if len(v) > 1}


def self_test():
    import tempfile
    d = tempfile.mkdtemp()
    a = os.path.join(d, "a", "x.py")
    b = os.path.join(d, "b", "x.py")
    os.makedirs(os.path.dirname(a))
    os.makedirs(os.path.dirname(b))
    open(a, "w").write("same")
    open(b, "w").write("same")
    pairs = find_mirrors([os.path.join(d, "a"), os.path.join(d, "b")])
    assert "x.py" in pairs and len(pairs["x.py"]) == 2  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert sha256(pairs["x.py"][0]) == sha256(pairs["x.py"][1])  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    print("self-test: PASS (1/1)")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--roots", nargs="+", default=["scripts", "scripts/ops", "scripts/security", "scripts/ops/security", ".github/scripts"])
    ap.add_argument("--strict", action="store_true", help="exit 1 on any drift")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        return self_test()
    pairs = find_mirrors(args.roots)
    drift = 0
    for name in sorted(pairs):
        paths = pairs[name]
        hashes = [sha256(p) for p in paths]
        identical = len(set(hashes)) == 1
        status = "IDENTICAL" if identical else "DRIFT"
        if not identical:
            drift += 1
        print(f"{status}: {name}")
        for p, h in zip(paths, hashes):
            print(f"   {p}  {h[:12]}")
    print(f"\nTotal mirror groups: {len(pairs)}, drifted: {drift}")
    if args.strict and drift:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
