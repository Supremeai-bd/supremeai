#!/usr/bin/env python3
"""#2893 — Cross-tier full-suite ratchet gate (PR Gate-এর full-backend-suite job-এর সিদ্ধান্ত-মস্তিষ্ক)।

চুক্তি (knip-baseline র্যাচেট-মতবাদ অনুসরণ — pr.yml-এর Frontend dead-code ratchet প্যাটার্ন):
- config/ci/full-suite-baseline.json = main-এর known-red স্ন্যাপশট (`tests`, `core/tests`,
  `gateway` — তিন suite; #1580 Phase 1z: পুরোনো মৃত `backend/` path থেকে monorepo-তে পুনর্বাঁধা)।
  রিফ্রেশ: nightly job-এর `full-suite-current.json` artifact (`--write-current`) কমিট করুন।
- baseline-এর ভেতরে ফেইল → PASS (স্বীকৃত ঋণ; আলাদা ইস্যুতে নামবে)
- baseline-এর বাইরে নতুন ফেইল → BLOCK — নতুন stale assertion লাল main-এ যাবে না
  (issue #2893-এর মূল উদ্দেশ্য: "merge → red → fix" চক্র বন্ধ)।
- baseline-ভুক্ত অথচ আর ফেইল করছে না → advisory WARNING (র্যাচেট-নামার সুযোগ; ব্লক নয় —
  কারণ এটি অগ্রগতি, শাস্তি নয়)। `--prune-stale` দিলে ওই এন্ট্রিগুলো baseline ফাইল থেকে
  সত্যিই মুছে যায় (অডিট 2026-12-09: ১৫২টির ১৪৯টিই স্টেল হয়ে পড়েছিল, কারণ prune করার
  কোনো পথই ছিল না — ঋণ কখনো কমত না, আর আসল নতুন রিগ্রেশন তালিকায় হারিয়ে যেত)।

fail-closed নীতি (কোনো silent-swallow নয়):
- pytest rc {0,1}-এর বাইরে (2=usage, 3=internal, 4=file-not-found, 5=no-collected) → BLOCK
- rc=1 অথচ শূন্য ফেইল-লাইন (পার্স-অসঙ্গতি) → BLOCK
- rc=0 অথচ FAILED লাইন উপস্থিত (out/RC বিচ্ছিন্নতা) → BLOCK
- output ফাইল অনুপস্থিত/অপাঠযোগ্য → BLOCK

পার্সিং চুক্তি: কেবল pytest short-summary লাইন — `FAILED <node-id>[ - msg]` /
`ERROR <node-id>` (ঠিক একটি স্পেস + `.py`-পাথ node-id; repo-root থেকে চালালে
`core/tests/…`, `gateway/…/tests/…`, `tests/…` — তাই suite-গুলোর id অনন্য)। caplog-এর
`ERROR    logger:...` স্টাইল নয়েজ-লাইন (multi-space / `.py`-হীন টোকেন) বাদ —
false-positive র্যাচেট-ব্লক আটকায়। parametrize id-তে স্পেস থাকলেও পুরো id ধরা হয়।

একাধিক suite: প্রতিটি output ফাইলের সাথে নিজ `--pytest-rc` (একই ক্রমে) — প্রতিটি জোড়া আলাদাভাবে
fail-closed যাচাই হয়, তারপর ফেইল-সেট একত্র করে baseline-এর সাথে তুলনা।

I/O subprocess (pytest) এই গেটের ভেতরে চলে না — job নিজে pytest চালিয়ে output ফাইল +
rc এখানে দেয়; তাই স্যান্ডবক্সে pytest ছাড়াই চুক্তি টেস্টযোগ্য (main(argv)-injectable)।
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# short-summary লাইন: `FAILED <path>.py::<test> - msg` বা `ERROR <path>.py` (ঠিক ১ স্পেস)।
# node-id lazily মেলে — প্রথম ` - ` (message বিভাজক) বা লাইন-শেষ পর্যন্ত, তাই
# parametrize id-র স্পেস (`test_x[a b]`) কাটা পড়ে না।
_SUMMARY_LINE_RE = re.compile(r"^(?:FAILED|ERROR) (\S+\.py(?:::.+?)?)(?: - .*)?$")

_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BASELINE = _REPO_ROOT / "config" / "ci" / "full-suite-baseline.json"

_ANALYZABLE_RCS = {0, 1}


def parse_failure_node_ids(text: str) -> set[str]:
    """pytest আউটপুট টেক্সট থেকে short-summary ফেইল/এরর node-id সেট বের করে।"""
    failures: set[str] = set()
    for raw in text.splitlines():
        m = _SUMMARY_LINE_RE.match(raw.strip())
        if m:
            failures.add(m.group(1))
    return failures


def load_baseline(path: Path) -> set[str]:
    """baseline JSON পড়ে ("known_red" অ্যারে) — ফাইল না থাকলে শূন্য সেট (ঋণহীন ভবিষ্যৎ);
    ভাঙা JSON / ফরম্যাট-অসঙ্গতিতে ValueError — main() এটাকে fail-closed BLOCK-এ নেবে।"""
    if not path.is_file():
        return set()
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("known_red"), list):
        raise ValueError("baseline-এ {known_red: [...]} অবজেক্ট প্রত্যাশিত")
    entries: set[str] = set()
    for entry in data["known_red"]:
        line = str(entry).strip()
        if not line or line.startswith("#"):
            continue
        entries.add(line)
    return entries


def _prune_stale_entries(path: Path, stale: set[str]) -> None:
    """baseline ফাইল থেকে `stale` এন্ট্রিগুলো মুছে লেখে — বাকি সব (বিশেষত `_meta`) অক্ষত।

    বাংলা: ফরম্যাট-সংরক্ষণই মূল লক্ষ্য — `_meta`-র ইতিহাস/নোট আর অ-স্টেল এন্ট্রির ক্রম
    হুবহু থাকে, তাই prune করলে diff-এ শুধু মুছে যাওয়া লাইনগুলোই দেখা যায়। ফাইল না থাকলে
    বা ভাঙা হলে `ValueError` — caller fail-closed রাখে।
    """
    if not path.is_file():
        raise ValueError(f"prune করা যায় না — baseline ফাইল নেই: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("known_red"), list):
        raise ValueError("baseline-এ {known_red: [...]} অবজেক্ট প্রত্যাশিত")
    kept = [e for e in data["known_red"] if str(e).strip() not in stale]
    data["known_red"] = kept
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


# ── Task 9 Phase 3 (issue #1872): flaky vs regression শ্রেণিবিন্যাস ─────────
# known_red (স্বীকৃত ঋণ) থেকে সম্পূর্ণ আলাদা quarantine: এগুলো ঋণ নয়,
# অস্থিতিশীল টেস্ট। গেট এদের warn-সহ PASS করায়; নতুন ফেইলের মধ্যে যেগুলো
# ২-বার অটো-রি-রানে অন্তত একবার পাস করে সেগুলো flaky শ্রেণিতে (ব্লক নয়,
# রিপোর্ট + quarantine পরামর্শ); সব রি-রানে ফেইল = regression = BLOCK।

DEFAULT_FLAKY_QUARANTINE = _REPO_ROOT / "scripts" / "ci" / "flaky_quarantine.json"
_FLAKY_RERUN_TRIES = 2
_FLAKY_MAX_NODES = 25  # বাজেট cap: রি-রান শুধু নতুন ফেইলে, সীমিত সংখ্যায়


def load_flaky_quarantine(path: Path) -> set[str]:
    """flaky quarantine JSON পড়ে ({"flaky": [...]}) — না থাকলে শূন্য সেট;
    ভাঙা JSON-এ ValueError (fail-closed, load_baseline-এর মতোই)।"""
    if not path.is_file():
        return set()
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("flaky"), list):
        raise ValueError('quarantine-এ {flaky: [...]} অবজেক্ট প্রত্যাশিত')
    return {str(e).strip() for e in data["flaky"] if str(e).strip() and not str(e).strip().startswith("#")}


def classify_failing_tests(
    nodes: list[str],
    rerun_argv_prefix: list[str],
    tries: int = _FLAKY_RERUN_TRIES,
    max_nodes: int = _FLAKY_MAX_NODES,
) -> tuple[list[str], list[str]]:
    """নতুন ফেইলগুলোর প্রতিটি node-id সর্বোচ্চ `tries` বার পুনরায় চালায়;
    অন্তত একবার পাস = (flaky, regression) যথাক্রমে প্রথম/দ্বিতীয় তালিকায়।
    রি-রান subprocess ব্যর্থতা (infra) = ওই node regression হিসেবেই থাকে
    (fail-closed — অস্থিতির সুবিধা কখনো ব্লক কমাবে না)।"""
    import subprocess  # nosec B404 - list-argv pytest re-run of known node ids only

    flaky: list[str] = []
    regression: list[str] = []
    for node in sorted(nodes)[:max_nodes]:
        passed_once = False
        for _ in range(tries):
            try:
                proc = subprocess.run(  # nosec B603 - list-argv, caller-controlled prefix
                    [*rerun_argv_prefix, node, "-x", "-q", "--timeout=60"],
                    capture_output=True,
                    text=True,
                    timeout=300,
                )
                if proc.returncode == 0:
                    passed_once = True
                    break
            except Exception:  # noqa: BLE001
                break
        (flaky if passed_once else regression).append(node)
    # cap-এর বাইরের নোড কখনো নীরবে বাদ যাবে না — regression-ই ধরে রাখা হয়।
    regression.extend(sorted(nodes)[max_nodes:])
    return flaky, regression


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="#2893 full-suite ratchet gate — baseline-এর বাইরে নতুন ফেইলে PR block।"
    )
    parser.add_argument(
        "output_file", nargs="+", help="pytest-এর পূর্ণ stdout/stderr ক্যাপচার ফাইল (suite প্রতি একটি)"
    )
    parser.add_argument(
        "--pytest-rc",
        type=int,
        action="append",
        required=True,
        help="pytest প্রসেসের exit code — প্রতিটি output ফাইলের জন্য একটি, একই ক্রমে",
    )
    parser.add_argument(
        "--baseline",
        default=str(DEFAULT_BASELINE),
        help="known-red স্ন্যাপশট (ডিফল্ট: config/ci/full-suite-baseline.json, repo-root-নোঙর)",
    )
    parser.add_argument(
        "--write-current",
        default=None,
        help="পর্যবেক্ষিত ফেইল-সেট baseline-ফরম্যাটে এখানে লেখো (রিফ্রেশ artifact; সিদ্ধান্ত বদলায় না)",
    )
    # ── Task 9 Phase 3 (issue #1872): flaky vs regression ───────────────────
    parser.add_argument(
        "--flaky-quarantine",
        default=str(DEFAULT_FLAKY_QUARANTINE),
        help='flaky quarantine JSON ({"flaky": [...]}) — known_red থেকে আলাদা; warn-সহ PASS',
    )
    parser.add_argument(
        "--classify-flaky",
        default="",
        help="pytest কমান্ড প্রিফিক্স (e.g. 'python -m pytest') — নতুন ফেইলে ২-বার "
        "অটো-রি-রান; পাস হলে flaky শ্রেণি, নাহলে regression (BLOCK)। খালি = বিশুদ্ধ পার্স-মোড",
    )
    parser.add_argument(
        "--write-flaky-report",
        default=None,
        help="শ্রেণিবিন্যাসের JSON রিপোর্ট (flaky_confirmed/regression) এখানে লেখো",
    )
    parser.add_argument(
        "--prune-stale",
        action="store_true",
        help="baseline-ভুক্ত কিন্তু আর ফেইল করে না এমন এন্ট্রি baseline ফাইল থেকে মুছে দাও "
        "(ঋণ আসলে কমুক; ডিফল্টে শুধু WARNING)। --baseline-এর ফাইলই লেখা হয়।",
    )
    args = parser.parse_args(argv)

    if len(args.pytest_rc) != len(args.output_file):
        print(
            f"❌ র্যাচেট গেট: {len(args.output_file)}টি output ফাইল কিন্তু {len(args.pytest_rc)}টি"
            " --pytest-rc — জোড়া-অসঙ্গতি, fail-closed।"
        )
        return 1

    failures: set[str] = set()
    all_green = True
    for output_file, pytest_rc in zip(args.output_file, args.pytest_rc, strict=True):
        out_path = Path(output_file)
        if not out_path.is_file():
            print("❌ র্যাচেট গেট: output ফাইল অনুপস্থিত — fail-closed (infra অসঙ্গতি)।")
            print(f"   প্রত্যাশিত ফাইল: {out_path}")
            return 1

        if pytest_rc not in _ANALYZABLE_RCS:
            print(f"❌ র্যাচেট গেট: {out_path.name}: pytest rc={pytest_rc} — suite চলেইনি/infra ব্যর্থতা, fail-closed।")
            print("   (rc 2=usage, 3=internal, 4=file-not-found, 5=no-collected — কোনোটাই ফেইল-সেট বিশ্লেষণযোগ্য নয়।)")
            return 1

        output_text = out_path.read_text(encoding="utf-8", errors="replace")
        suite_failures = parse_failure_node_ids(output_text)

        if pytest_rc == 1 and not suite_failures:
            print(f"❌ র্যাচেট গেট: {out_path.name}: rc=1 অথচ শূন্য ফেইল-লাইন — পার্স-অসঙ্গতি, fail-closed।")
            return 1
        if pytest_rc == 0 and suite_failures:
            print(f"❌ র্যাচেট গেট: {out_path.name}: rc=0 অথচ FAILED লাইন উপস্থিত — out/RC অসঙ্গতি, fail-closed।")
            for node in sorted(suite_failures):
                print(f"   {node}")
            return 1
        failures |= suite_failures
        all_green = all_green and pytest_rc == 0

    if args.write_current:
        Path(args.write_current).write_text(
            json.dumps({"known_red": sorted(failures)}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"📝 বর্তমান ফেইল-সেট ({len(failures)}) লেখা হলো: {args.write_current}")

    try:
        baseline = load_baseline(Path(args.baseline))
        flaky_quarantine = load_flaky_quarantine(Path(args.flaky_quarantine))
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print("❌ র্যাচেট গেট: baseline অপাঠযোগ্য/ভাঙা — fail-closed (অসঙ্গতিতে ব্লক নীতি)।")
        print(f"   কারণ: {exc}")
        return 1
    known = failures & baseline
    quarantined_flaky = failures & flaky_quarantine
    new = failures - baseline - flaky_quarantine
    stale = baseline - failures

    # ── Phase 3: নতুন ফেইলে flaky vs regression শ্রেণিবিন্যাস ──────────────
    flaky_confirmed: list[str] = []
    regressions = sorted(new)
    if new and args.classify_flaky:
        import shlex

        flaky_confirmed, regressions = classify_failing_tests(
            sorted(new), shlex.split(args.classify_flaky)
        )
        if flaky_confirmed:
            print(
                f"⚠️ flaky শ্রেণিবিন্যাস: {len(flaky_confirmed)}টি নতুন ফেইল ২-বার "
                "অটো-রি-রানে অন্তত একবার পাস করেছে — regression নয়, ব্লক নয়:"
            )
            for node in flaky_confirmed:
                print(f"   {node}")
            print("   scripts/ci/flaky_quarantine.json-এ যোগ করে ঋণ থেকে আলাদা রাখুন।")
    if args.write_flaky_report:
        Path(args.write_flaky_report).write_text(
            json.dumps(
                {"flaky_confirmed": sorted(flaky_confirmed), "regression": sorted(regressions)},
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        print(f"📝 flaky শ্রেণিবিন্যাস রিপোর্ট লেখা হলো: {args.write_flaky_report}")

    if quarantined_flaky:
        print(
            f"⚠️ WARNING: {len(quarantined_flaky)}টি ফেইল flaky quarantine-ভুক্ত "
            "(known_red ঋণ নয়) — warn-সহ PASS:"
        )
        for node in sorted(quarantined_flaky):
            print(f"   {node}")

    if regressions:
        print(
            f"❌ র্যাচেট গেট (#2893): baseline/quarantine-এর বাইরে "
            f"{len(regressions)}টি নতুন regression ফেইল — BLOCK।"
        )
        print("   নতুন লাল known-red ঋণে মিশবে না — কারণ খুঁজে ঠিক করুন (skip/delete নয়):")
        for node in regressions:
            print(f"   {node}")
        # বাংলা: check-run annotation-এ নাম — log/artifact না খুলেই (API/UI) কোন test লাল তা দেখা যায়।
        for node in regressions[:20]:
            print(f"::error title=Nightly new red test::{node}")
        return 1

    if stale:
        if args.prune_stale:
            _prune_stale_entries(Path(args.baseline), stale)
            print(
                f"🧹 প্রুন: baseline থেকে {len(stale)}টি স্টেল এন্ট্রি মুছে ফেলা হলো "
                f"({args.baseline}) — এখন ঋণ {len(baseline) - len(stale)}টি।"
            )
        else:
            print(
                f"⚠️ WARNING: baseline-ভুক্ত {len(stale)}টি এন্ট্রি এখন আর ফেইল করে না —"
                " র্যাচেট-নামার সুযোগ (advisory, ব্লক নয়):"
            )
            for node in sorted(stale):
                print(f"   {node}")
            print("   config/ci/full-suite-baseline.json থেকে এগুলো সরিয়ে ঋণ কমান।")
            print(
                "   অথবা এই কমান্ডটি `--prune-stale` দিয়ে চালান — তখন নিজেই মুছে দেবে "
                "(অডিট 2026-12-09: ১৫২টির ১৪৯টি স্টেল ছিল, এই পথ না থাকায় ঋণ কখনো কমেনি)।"
            )

    if all_green:
        print("✅ র্যাচেট গেট: পূর্ণ suite সবুজ — কোনো ফেইল নেই।")
    else:
        print(
            f"✅ র্যাচেট গেট: {len(known)}টি ফেইল সবই known-red baseline-ভুক্ত "
            "(নতুন ফেইল নেই) — PASS।"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
