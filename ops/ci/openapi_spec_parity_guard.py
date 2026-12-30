#!/usr/bin/env python3
"""OpenAPI spec parity — committed `core/openapi.json` কোডের সাথে মেলে কি না (#2080)।

বাংলা: সমস্যাটা যা ছিল
======================
তিন জায়গায় তিন "সত্য", কেউ কাউকে জানে না:

  core/openapi.json     ৪১,৬৩৭ লাইন — দাবি করে "এটাই লাইভ API"
  core/API-swagger.yaml ১০,৯০২ লাইন — আলাদা করে হাতে রাখা হয়
  core/scripts/validate_openapi.py — স্কিমা জেনারেট **করত**, কিন্তু CI-তে **কখনো চলত না**

ফলে committed spec কোডের চেয়ে পিছিয়ে পড়ল, আর কেউ টের পেল না: মাপা অবস্থায়
**২৭৭টি operation** কোডে আছে কিন্তু spec-এ নেই, আর ২১টি spec-এ আছে কিন্তু কোডে নেই।

কী করে
-------
দুই স্তরে, ইচ্ছাকৃতভাবে:

  `--manifest`   লাইভ অ্যাপ না তুলেই, রুট-ম্যানিফেস্ট থেকে তুলনা (দ্রুত, ডিফল্ট)
  `--live`       আসল `validate_openapi.py --check` চালায় (ধীর, ডিপ-লেনের জন্য)

ম্যানিফেস্ট কেন আগে: FastAPI অ্যাপ import করতে ডজনখানেক ঐচ্ছিক নির্ভরতা লাগে (সুপাবেস,
ফায়ারস্টোর, ল্যাংফিউজ…)। সেই অ্যাপ **না** তুলেও এটা বলা যায় spec কোথায় পিছিয়ে —
কারণ রুটগুলো ডেকোরেটরের টেক্সটেই লেখা। তাই ডিফল্ট মোড দ্রুত আর নির্ভরতা-মুক্ত, আর
পূর্ণ সত্যের জন্য `--live`।

Usage:
    python3 ops/ci/openapi_spec_parity_guard.py --check
    python3 ops/ci/openapi_spec_parity_guard.py --check --live
    python3 ops/ci/openapi_spec_parity_guard.py --self-test
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import json
import os
import re
import subprocess  # nosec B404 - static list-argv invocation only (check_live/check_gateway)
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = ROOT / "apps/core/openapi.json"
#: বাংলা: আজকের জানা ফাঁক। নতুন ফাঁক হলে গেট লাল, আর ফাঁক কমলে বেসলাইনও কমাতে হবে
#: (নাহলে "কমে যাওয়া" অদৃশ্য থেকে যায়) — দুই দিকেই র‍্যাচেট।
BASELINE = ROOT / "config/openapi_parity_baseline.json"
#: বাংলা: স্পেকে **কোন operation ডকুমেন্টেড** ছিল তার স্মৃতি (`(METHOD path)` তালিকা)।
#: রিজেনারেশন চালালে কোনো রুট নিঃশব্দে হারালে এটাই ধরবে — deficit মেট্রিক ওটা দেখে না,
#: কারণ সরানো রুটে deficit কমে যায় (আর সেটাই "উন্নতি" মনে হয়)।
INVENTORY = ROOT / "config/openapi_operations_inventory.json"
#: বাংলা: গেটওয়ের আলাদা স্পেক। #2080-এর সিদ্ধান্ত: **দুই স্পেক, এক নয়** — কারণ
#: ইঞ্জিন দুইটা আলাদা পোর্টে চলে, আর এক স্পেকে মিলিয়ে দিলে "এই রুট কোন পোর্টে
#: সার্ভ হয়" তথ্যটা চিরতরে হারাবে (একই path দুই অ্যাপে থাকলে কে জেতে কে হারায় অজানা)।
GATEWAY_SPEC = ROOT / "apps/gateway/openapi.json"
#: বাংলা: গেটওয়ে স্পেক জেনারেটর। ম্যানিফেস্ট-মোডে কোড থেকে অনুমান না করে
#: **অ্যাপ তুলেই** তুলনা করা যায়, তাই গেটওয়ের জন্য এটাই সত্য।
GATEWAY_GENERATOR = ROOT / "apps/gateway/scripts/validate_gateway_openapi.py"
#: বাংলা: রুট ডেকোরেটর যেখানে লেখা হয় — এটাই দ্রুত-মোডের "সত্য"।
ROUTE_DIRS = ("core", "gateway")
ROUTE_PATTERNS = (
    re.compile(r"@\w*router\.(get|post|put|patch|delete|head|options)\(\s*[\"']([^\"']+)[\"']"),
    re.compile(r"@app\.(get|post|put|patch|delete|head|options)\(\s*[\"']([^\"']+)[\"']"),
)
#: বাংলা: ফাইলের নাম থেকে URL-প্রিফিক্স অনুমান করা যায় না, তাই শুধু **গণনা** করি
#: এবং committed spec-এর সাথে তুলনা করি না। এই দিকটাই সৎ: সংখ্যা কমে গেলে ফেল।
METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}


def operations(spec: dict) -> dict[tuple[str, str], str]:
    """(path, METHOD) → operationId।"""
    out: dict[tuple[str, str], str] = {}
    for path, item in (spec.get("paths") or {}).items():
        for method, op in (item or {}).items():
            if method.lower() in METHODS and isinstance(op, dict):
                out[(path, method.upper())] = op.get("operationId")
    return out


def code_route_count() -> int:
    """বাংলা: কোডে কতটি রুট-ডেকোরেটর আছে (path normalise না করে, কেবল গণনা)।"""
    total = 0
    for base in ROUTE_DIRS:
        for path in (ROOT / base).rglob("*.py"):
            if "__pycache__" in path.parts or "tests" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for pattern in ROUTE_PATTERNS:
                total += len(pattern.findall(text))
    return total


def check_live() -> int:
    """বাংলা: আসল অ্যাপ তুলে পূর্ণ তুলনা — ধীর, কিন্তু সত্য।"""
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    result = subprocess.run(  # nosec B603 - static list-argv: sys.executable + repo-owned script path, shell=False
        [sys.executable, str(ROOT / "apps/core/scripts/validate_openapi.py"), "--check"],
        cwd=ROOT, capture_output=True, text=True, timeout=600, env=env, check=False,
    )
    for line in result.stdout.splitlines():
        if any(marker in line for marker in ("committed spec", "live app", "❌", "✅", "…")):
            print(line)
    if result.returncode != 0:
        print("❌ openapi parity (live): committed spec লাইভ অ্যাপের সাথে মেলে না", file=sys.stderr)
    return result.returncode


def load_baseline() -> dict:
    """বাংলা: বেসলাইন পড়া — না থাকলে শূন্য ফাঁক ধরে নেওয়া হয় (fail-closed)।"""
    if not BASELINE.exists():
        return {}
    return json.loads(BASELINE.read_text(encoding="utf-8"))


def load_inventory() -> set[str]:
    """বাংলা: আজ পর্যন্ত ডকুমেন্টেড operation-গুলোর তালিকা।"""
    if not INVENTORY.exists():
        return set()
    data = json.loads(INVENTORY.read_text(encoding="utf-8"))
    return {f"{method} {path}" for path, method in data.get("operations", [])}


def regressions(spec_ops: dict, inventory: set[str]) -> list[str]:
    """বাংলা: ইনভেন্টরিতে ছিল, এখন স্পেকে নেই — এই রুটগুলো হারিয়েছে।

    কেন দরকার: রিজেনারেশন "defecit কমাল" দেখে বাহবা দিলে ভুল হবে যদি সে আসলে
    documented রুট **মুছে** ফেলে — যেমন `/api/admin/trusted-browsers` (gateway অ্যাপে
    সার্ভ হয়, core স্পেকে নয়)। হারানো মানে **তথ্য হারানো**, দুর্বলতা নয়।
    """
    now = {f"{method} {path}" for (path, method) in spec_ops}
    return sorted(inventory - now)


def check_manifest() -> int:
    """বাংলা: দ্রুত মোড — committed spec-এ কত operation, কোডে কত ডেকোরেটর।

    দুই সংখ্যা সমান হতেই হবে না (path-প্রিফিক্স, include_router, ভার্সন-প্রিফিক্স),
    কিন্তু spec যদি কোডের চেয়ে **উল্লেখযোগ্যভাবে কম** হয় তবেই সেটা ফাঁক।
    """
    if not SPEC.exists():
        print(f"❌ {SPEC.relative_to(ROOT)} নেই", file=sys.stderr)
        return 1
    spec_ops = operations(json.loads(SPEC.read_text(encoding="utf-8")))
    routes = code_route_count()
    print(f"committed spec : {len(spec_ops)} operations")
    print(f"code decorators: {routes} routes (core + gateway, tests excluded)")

    # বাংলা: spec-এ operation **বেশি** থাকাই স্বাভাবিক (include_router-এর নেস্টেড
    # প্রিফিক্স ডেকোরেটরে লেখা থাকে না)। বিপদটা এক দিকে: কোড বাড়ছে, spec পিছিয়ে পড়ছে।
    deficit = max(0, routes - len(spec_ops))
    baseline = load_baseline()
    known = int(baseline.get("max_deficit", 0))
    print(f"deficit        : {deficit} (baseline {known})")

    if deficit > known:
        print(f"❌ spec কোডের চেয়ে {deficit} operation পিছিয়ে, বেসলাইন {known} — "
              f"**নতুন {deficit - known}টি ফাঁক** এসেছে। `python core/scripts/validate_openapi.py` "
              "চালিয়ে spec হালনাগাদ করুন (বা সচেতন হলে বেসলাইন বাড়ান, কারণ লিখে)", file=sys.stderr)
        return 1
    if deficit < known:
        print(f"❌ ফাঁক কমেছে ({deficit} < বেসলাইন {known}) — ভালো খবর, কিন্তু বেসলাইন এখনই "
              f"কমিয়ে {deficit} করুন, নইলে ভবিষ্যতের {known - deficit}টি ফাঁক চুপচাপ ফিরে আসতে পারবে",
              file=sys.stderr)
        return 1
    lost = regressions(spec_ops, load_inventory())
    if lost:
        for entry in lost[:15]:
            print(f"  ❌ হারিয়েছে: {entry}", file=sys.stderr)
        if len(lost) > 15:
            print(f"  … আরও {len(lost) - 15}টি", file=sys.stderr)
        print(f"❌ openapi spec parity: {len(lost)}টি operation স্পেক থেকে **হারিয়েছে**। "
              "রিজেনারেশন লসি হলে (ভিন্ন অ্যাপে সার্ভ হওয়া রুট) হারানো তথ্য ফেরান — "
              "নাহলে সচেতন হলে `--write-inventory` দিয়ে সেটা লিপিবদ্ধ করুন, কারণ লিখে", file=sys.stderr)
        return 1
    print("✅ openapi spec parity: নতুন কোনো ফাঁক আসেনি, কোনো operation হারায়নি (বেসলাইন-বদ্ধ র‍্যাচেট)")
    # বাংলা: ফাঁক/হারানো ছাড়াও স্পেক **নিজে বৈধ** কিনা — ডুপ্লিকেট operationId থাকলে
    # জেনারেটর একটা অপারেশন ফেলে দেয়, আর কোনটা টিকবে তা হ্যাশ-নির্ভর।
    unique = check_unique_operation_ids(SPEC, "core স্পেক")
    missing = optional_route_gaps()
    if missing:
        print(f"  ⚠️ ঐচ্ছিক প্যাকেজ অনুপস্থিত: {', '.join(missing)} — এই মেশিনে উৎপন্ন "
              "স্পেকে ওই প্যাকেজ-নির্ভর রুট (যেমন `/api/admin/metrics`) থাকবে না। "
              "কমে যাওয়া deficit-কে উন্নতি ভেবো না; স্পেক লিখবে CI/প্রোডাকশন লেআউটে "
              "(`pip install -r core/requirements.txt`)।")
    gateway = check_gateway(allow_missing_fastapi=True)
    return max(unique, gateway)


def duplicate_operation_ids(spec: dict) -> dict[str, list[str]]:
    """বাংলা: একই `operationId` একাধিক operation-এ — OpenAPI-তে এটা অবৈধ।

    কেন আলাদা করে পাহারা: স্পেকে ডুপ্লিকেট operationId থাকলে ক্লায়েন্ট (OpenAPI→কোড
    জেনারেটর) একটা operation **হারায়** — আর কোনটা টিকবে তা `PYTHONHASHSEED`-নির্ভর।
    অর্থাৎ স্পেক নিজেই নন-ডিটারমিনিস্টিক হয়, `core/openapi.json`-এর diff প্রতিবার
    বদলায়। #2080 Phase 3-এ সত্যিই মাপা: `methods=["GET","HEAD"]` রুটে GET আর HEAD
    দুটোরই `root__head` (সিড 1 → `root__get`, সিড 3 → `root__head`)।
    """
    seen: dict[str, list[str]] = {}
    for path, item in (spec.get("paths") or {}).items():
        for method, op in (item or {}).items():
            if method.lower() in METHODS and isinstance(op, dict):
                op_id = op.get("operationId")
                if op_id:
                    seen.setdefault(op_id, []).append(f"{method.upper()} {path}")
    return {key: where for key, where in seen.items() if len(where) > 1}


#: বাংলা: এমন ঐচ্ছিক প্যাকেজ যেগুলো থাকলে **বেশি রুট** সার্ভ হয়। স্পেক কোথায়
#: উৎপন্ন হয় তার উপর নির্ভর করে ফল বদলাবে — আর সেটাই Phase 2b-তে চুপচাপ ঘটেছিল।
#: `prometheus-client`: `/api/admin/metrics` (Prometheus scrape) শুধু
#: `_PROMETHEUS_AVAILABLE` হলে মাউন্ট হয় (`core/api/routes/metrics.py:144`)। প্যাকেজটা
#: `core/requirements.txt`-এ **ঘোষিত**, তাই প্রোডাকশনে রুটটি আছে; কিন্তু যে মেশিনে
#: প্যাকেজ নেই সেখানে স্পেক রিজেনারেট করলে রুটটি নিঃশব্দে হারায় (`dropped`-এ ঢাকা পড়ে)।
OPTIONAL_ROUTE_PACKAGES = ("prometheus_client",)


def optional_route_gaps() -> list[str]:
    """বাংলা: কোন ঐচ্ছিক প্যাকেজ অনুপস্থিত, ফলে কত রুট mungkin বাদ পড়ছে।

    কেন দরকার: পার্থক্যটা **অদৃশ্য** থাকলে লোকো স্পেক রিজেনারেট করে রুট হারাবে
    আর টের পাবে না — deficit কমবে, তাই মনে হবে উন্নতি। এখন গেট স্পষ্ট বলবে।
    """
    import importlib.util

    return [name for name in OPTIONAL_ROUTE_PACKAGES if importlib.util.find_spec(name) is None]


def check_unique_operation_ids(spec_path: Path, label: str) -> int:
    """বাংলা: স্পেকের প্রতিটি operationId অনন্য কি না — না হলে `1`।

    এই চেকের জন্য FastAPI লাগে না (কেবল committed JSON পড়ে), তাই Tier-1
    lightweight রানারেও চলে — যেখানে লাইভ প্যারিটি SKIP হয়।
    """
    if not spec_path.exists():
        print(f"❌ {spec_path.relative_to(ROOT)} নেই", file=sys.stderr)
        return 1
    dups = duplicate_operation_ids(json.loads(spec_path.read_text(encoding="utf-8")))
    if not dups:
        print(f"  ✅ {label}: প্রতিটি operationId অনন্য")
        return 0
    for op_id, where in sorted(dups.items())[:10]:
        print(f"  ❌ {label}: `{op_id}` → {', '.join(where)}", file=sys.stderr)
    if len(dups) > 10:
        print(f"  … আরও {len(dups) - 10}টি", file=sys.stderr)
    print(f"❌ {label}: {len(dups)}টি ডুপ্লিকেট operationId — স্পেক অবৈধ এবং আউটপুট "
          "নন-ডিটারমিনিস্টিক। এক রুটে একাধিক method দিলে FastAPI সবগুলোর জন্য **একই** "
          "আইডি বসায়; GET আর HEAD আলাদা রুট হিসেবে ঘোষণা করুন "
          '(`@app.get("/x")` + `@app.head("/x")`)', file=sys.stderr)
    return 1


def check_gateway(*, allow_missing_fastapi: bool = False) -> int:
    """বাংলা: গেটওয়ে স্পেক — committed ফাইল লাইভ gateway অ্যাপের সাথে মেলে কি না।

    কেন আলাদা: core স্পেক গেটওয়ে রুট ধরে না (আলাদা পোর্ট, আলাদা অ্যাপ)।
    আগে `gateway/openapi.json` ছিল না, ফলে gateway-এর ১৩২টি operation কোথাও
    ডকুমেন্টেড ছিল না — `/api/admin/trusted-browsers` শুধু gateway-তে সার্ভ হয় বলে
    core স্পেক থেকে বাদ পড়ে "হারানো" মনে হচ্ছিল। এখন দুই ইঞ্জিনের দুই স্পেক,
    দুটোই CI-তে পাহারায়।
    """
    if not GATEWAY_SPEC.exists():
        print(f"❌ {GATEWAY_SPEC.relative_to(ROOT)} নেই (gateway স্পেক ডকুমেন্টেড নয়)", file=sys.stderr)
        return 1
    # বাংলা: অনন্যতা যাচাই FastAPI ছাড়াই সম্ভব — তাই lightweight রানারেও চলে।
    if check_unique_operation_ids(GATEWAY_SPEC, "gateway স্পেক") != 0:
        return 1
    if allow_missing_fastapi and importlib.util.find_spec("fastapi") is None:
        # বাংলা (#1760 honest skip): Tier-1 fast-lane রানারে fastapi ইনস্টল থাকে না;
        # committed gateway/openapi.json অস্তিত্ব যাচাই হয়েছে, লাইভ অ্যাপ প্যারিটি Heavy/local লেনে চলবে।
        print("  [openapi-spec-parity] SKIP: fastapi not installed in this lightweight environment "
              "(honest skip per #1760; live gateway parity runs where fastapi is available)")
        return 0
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    result = subprocess.run(  # nosec B603 - static list-argv: sys.executable + repo-owned script, shell=False
        [sys.executable, str(GATEWAY_GENERATOR), "--check"],
        cwd=ROOT, capture_output=True, text=True, timeout=600, env=env, check=False,
    )
    for line in result.stdout.splitlines():
        print(f"  {line}")
    if result.returncode != 0:
        print("❌ gateway openapi parity: committed gateway স্পেক লাইভ অ্যাপের সাথে মেলে না "
              "(`PYTHONPATH=. python gateway/scripts/validate_gateway_openapi.py` চালান)",
              file=sys.stderr)
    return result.returncode


def run_self_test(as_json: bool = False) -> int:
    """বাংলা: নেটওয়ার্ক ও অ্যাপ ছাড়া গার্ডের নিজের যুক্তি প্রমাণ।"""
    failures: list[str] = []
    spec = {"paths": {"/a": {"get": {"operationId": "a_get"}, "parameters": [{}]},
                      "/b": {"post": {"operationId": "b_post"}}}}
    ops = operations(spec)
    if ops != {("/a", "GET"): "a_get", ("/b", "POST"): "b_post"}:
        failures.append(f"operations() mis-read a path item: {ops}")
    if operations({}) or operations({"paths": {}}):
        failures.append("empty spec must yield no operations")
    # বাংলা: `parameters`/`summary` operation নয় — ভুলে গেলে স্পেক গুনে বেশি দেখাত।
    if any(method == "PARAMETERS" for _, method in ops):
        failures.append("a non-operation key leaked into the inventory")
    if not ROUTE_PATTERNS[0].search('@router.get("/x")'):
        failures.append("route decorator pattern no longer matches @router.get")
    if failures:
        for failure in failures:
            print(f"❌ {failure}", file=sys.stderr)
        if as_json:
            print(json.dumps({"ok": False, "mode": "self-test", "failures": failures}, ensure_ascii=False, indent=2))
        return 1
    print("✅ openapi spec parity self-test: inventory, empty spec and decorator regex all hold", file=sys.stderr if as_json else sys.stdout)
    if as_json:
        print(json.dumps({"ok": True, "mode": "self-test", "failures": []}, ensure_ascii=False, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Committed OpenAPI spec vs the code that serves it")
    parser.add_argument("--check", action="store_true", help="compare (default)")
    parser.add_argument("--live", action="store_true",
                        help="build the real app and diff every operation (slow, deepest truth)")
    parser.add_argument("--self-test", action="store_true", help="hermetic proof of the guard itself")
    parser.add_argument("--gateway", action="store_true",
                        help="check the gateway spec only (builds the gateway app; fast)")
    parser.add_argument("--write-baseline", action="store_true",
                        help="record today's deficit as the accepted baseline (say why in the PR)")
    parser.add_argument("--write-inventory", action="store_true",
                        help="record every currently documented operation (regenerate after a reviewed loss)")
    parser.add_argument("--json", action="store_true", help="stdout JSON (agent contract; human lines to stderr)")
    args = parser.parse_args(argv)
    if args.self_test:
        return run_self_test(as_json=args.json)
    if args.gateway:
        if args.json:
            with contextlib.redirect_stdout(sys.stderr):
                rc = check_gateway()
            print(json.dumps({"ok": rc == 0, "mode": "gateway"}, ensure_ascii=False, indent=2))
            return rc
        return check_gateway()
    if args.write_baseline:
        spec_ops = operations(json.loads(SPEC.read_text(encoding="utf-8")))
        routes = code_route_count()
        BASELINE.write_text(json.dumps({
            "max_deficit": max(0, routes - len(spec_ops)),
            "measured": {"spec_operations": len(spec_ops), "code_decorators": routes},
            "note": ("বাংলা: #2080 Phase 1 — committed spec আজ কোডের চেয়ে এত operation পিছিয়ে। "
                     "এই সংখ্যা বাড়লে গেট লাল; কমলে বেসলাইনও কমাতে হবে (নইলে ফাঁক ফিরে আসতে পারে)। "
                     "exact parity-র জন্য `validate_openapi.py --check` (--live মোড) চালান।"),
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"✅ baseline লিখিত: max_deficit = {max(0, routes - len(spec_ops))}", file=sys.stderr if args.json else sys.stdout)
        if args.json:
            print(json.dumps({"ok": True, "mode": "write-baseline", "max_deficit": max(0, routes - len(spec_ops))}, ensure_ascii=False, indent=2))
        return 0
    if args.write_inventory:
        spec_ops = operations(json.loads(SPEC.read_text(encoding="utf-8")))
        entries = sorted(f"{method} {path}" for (path, method) in spec_ops)
        previous = load_inventory()
        lost = sorted(previous - set(entries))
        INVENTORY.write_text(json.dumps({
            "operations": [[entry.split(" ", 1)[1], entry.split(" ", 1)[0]] for entry in entries],
            "dropped": lost,
            "note": ("বাংলা: `(METHOD path)` তালিকা — স্পেক থেকে কোনো operation হারালে "
                     "openapi_spec_parity_guard ধরে ফেলে। `dropped` = সচেতনভাবে বাদ দেওয়া।"),
        }, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"✅ inventory লিখিত: {len(entries)} operation", file=sys.stderr if args.json else sys.stdout)
        if lost:
            print(f"   ⚠️ আগের ইনভেন্টরি থেকে {len(lost)}টি বাদ গেছে — `dropped`-এ লিপিবদ্ধ", file=sys.stderr if args.json else sys.stdout)
        if args.json:
            print(json.dumps({"ok": True, "mode": "write-inventory", "operations": len(entries), "dropped": lost}, ensure_ascii=False, indent=2))
        return 0
    if args.json:
        with contextlib.redirect_stdout(sys.stderr):
            rc = check_live() if args.live else check_manifest()
        payload = {"ok": rc == 0, "mode": "live" if args.live else "check"}
        try:
            spec_n = len(operations(json.loads(SPEC.read_text(encoding="utf-8"))))
            payload["spec_operations"] = spec_n
            payload["code_routes"] = code_route_count()
            payload["deficit"] = max(0, payload["code_routes"] - spec_n)
        except (OSError, ValueError, RuntimeError, ImportError) as exc:
            # বাংলা মন্তব্য: route count না পেলেও JSON পেলোড ভাঙবে না, তবে stderr-এ স্পষ্ট সতর্কতা থাকবে।
            print(f"WARN: openapi_spec_parity_guard code_route_count failed: {exc}", file=sys.stderr)
            payload["code_routes_error"] = str(exc)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return rc
    return check_live() if args.live else check_manifest()


if __name__ == "__main__":
    raise SystemExit(main())
