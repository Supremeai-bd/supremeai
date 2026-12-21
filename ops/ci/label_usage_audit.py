#!/usr/bin/env python3
"""লেবেল-ব্যবহারের অডিট (#2049) — কোন লেবেল সত্যিই ব্যবহৃত, কোনটা কেবল নাম।

বাংলা মন্তব্য
=============
"অবাস্তব লেবেল" খোঁজার সহজ উপায় হলো লাইভ ব্যবহার দেখা — কিন্তু সেটা ভুল উত্তর দেয়:
`handoff:coder` এখন ০টি খোলা ইস্যুতে আছে, তবু গার্ড-ব্রেকার আর ইস্যু-টেমপ্লেট দুটোই
সেটি **লিখে**। বন্ধ করা লেবেল != মৃত লেবেল। তাই এখানে তিন ভাগে মাপা হয়:

  write  — কোড সত্যিই এই নামটি লেবেল হিসেবে বসায় (append/add/--add-label/API payload)
  read   — কোড শুধু পড়ে/যাচাই করে (থাকলে অন্য আচরণ) — মোছা মানে আচরণ বদলানো
  live   — এই মুহূর্তে খোলা ইস্যু/PR-এ কতগুলোতে আছে

শ্রেণি:
  * **used**      — write বা read আছে (মোছা যাবে না, কোড আগে বদলাতে হবে)
  * **dormant**   — write আছে, এখন ০ লাইভ (স্বাভাবিক; নতুন ইস্যুতে ফিরে আসবে)
  * **unused**    — কোনো code ref নেই, live-ও ০ → **অপসারণের প্রার্থী**
  * **retired**   — SSOT-এ অবসর ঘোষিত (alias দিয়ে ক্যাননে যায়)

Usage:
    python3 ops/ci/label_usage_audit.py              # মানুষের জন্য টেবিল
    python3 ops/ci/label_usage_audit.py --json r.json
    python3 ops/ci/label_usage_audit.py --unused     # কেবল অপসারণ-প্রার্থী (exit 1 যদি থাকে)

Exit codes: 0 = ok · 1 = --unused-এ প্রার্থী পাওয়া গেছে · 2 = SSOT/gh সমস্যা
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess  # nosec B404 - static list-argv gh invocation only
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SSOT = REPO_ROOT / "config" / "labels.yml"
DEFAULT_REPO = "Supremeai-bd/supremeai"

#: বাংলা: যে ফাইলগুলো স্ক্যান হবে — বাস্তব কোড। docs/ বাদ, কারণ ডকুমেন্টেশনে নাম থাকা
#: মানে "ব্যবহৃত" নয়; আর SSOT নিজেই বাদ (নইলে প্রতিটি লেবেল আত্ম-প্রমাণ হয়ে যায়)।
# `.json` — বিশেষত `infra/mcp-control-plane/sidecars/issue_label_policy.json`
# (control-plane-এর লেবেল-নীতি; #2571 relocation, legacy `infrastructure/` copy
# A5-তে অবসান): `cross-repo-mirror`/`possible-duplicate`-এর একমাত্র
# প্রকৃত রিফারেন্স সেখানেই; .json স্ক্যান না থাকলে দুটো ভুলভাবে "unused" দেখাত।
SCAN_SUFFIXES = (".py", ".sh", ".yml", ".yaml", ".ts", ".tsx", ".js", ".json")
SKIP_PREFIXES = ("docs/", "public-mirror/", "node_modules/", ".patches/")
SKIP_PATHS = {"config/labels.yml", "ops/ci/label_usage_audit.py"}

# বাংলা: "লেখা" বোঝার নিদর্শন — লেবেল API-তে পাঠানো তালিকা বা add-কল।
WRITE_HINTS = (
    "--add-label", "--labels", "labels=", "labels:", "labels.add(", ".append(",
    "_relabel(", "add_label(", "PUT", "\"labels\":", "'labels':",
    # বাংলা: অনেক মডিউল লেবেল-তালিকা রিটার্ন করে (`return [...]`) বা ধ্রুবকে রাখে
    # (`LABELS = [...]`) — দুটোই **লেখা**, নিছক পড়া নয়। আগে এগুলো "পড়া" হিসেবে
    # গণ্য হয়ে `bridge:queued`-এর মতো লেবেল ভুলভাবে "মৃত" দেখাচ্ছিল।
    "return [", "return (", "LABELS", "labels =", "labels=(",
)
READ_HINTS = ("in labels", "in names", "in lbls", "& HOLD", "& set(", "not in ", "--label ")


@dataclass
class Usage:
    """বাংলা: একটি লেবেলের বাস্তব ব্যবহার — কোথায় লেখা, কোথায় পড়া, কত লাইভ।"""

    name: str
    lifecycle: str
    writes: list[str]
    reads: list[str]
    live: int

    @property
    def classification(self) -> str:
        if self.lifecycle == "retired":
            return "retired"
        if self.writes and self.live:
            return "used"
        if self.writes:
            return "dormant"
        if self.reads:
            return "read-only"
        return "unused"


def scan_sources(root: Path) -> list[tuple[Path, list[str]]]:
    """বাংলা: রিপোর স্ক্যানযোগ্য ফাইল ও তাদের লাইন (একবারই পড়া)।"""
    files: list[tuple[Path, list[str]]] = []
    tracked = subprocess.run(["git", "ls-files"], cwd=root, capture_output=True,  # nosec B603 B607 - static git argv, shell=False
                             text=True, check=True).stdout
    for relative in tracked.splitlines():
        if not relative.endswith(SCAN_SUFFIXES) or relative in SKIP_PATHS:
            continue
        if any(relative.startswith(prefix) for prefix in SKIP_PREFIXES):
            continue
        if "package-lock" in relative or relative.endswith(".lock"):
            continue
        try:
            files.append((Path(relative), (root / relative).read_text(encoding="utf-8", errors="ignore").splitlines()))
        except OSError:
            continue
    return files


def classify_lines(name: str, files: list[tuple[Path, list[str]]]) -> tuple[list[str], list[str]]:
    """বাংলা: নামটির প্রতিটি উল্লেখ লেখা না পড়া — প্রসঙ্গ দেখে ঠিক করা হয়।

    একই লাইনে `labels=[...]`/`--add-label` থাকলে সেটা লেখা; নাহলে পড়া।
    """
    # বাংলা: `repo:supremeai-public`-এর মতো নাম হয়তো f-string-এ ডায়নামিক (`f"repo:{repo}"`)।
    # তখন হুবহু নাম খুঁজলে মিথ্যা "মৃত" পাওয়া যায় — তাই prefix-পরিবারও দেখি।
    family = name + ":"
    quoted = re.compile(r"""(?<![\w:.-])["'`]%s["'`]""" % re.escape(name))
    writes: list[str] = []
    reads: list[str] = []
    for path, lines in files:
        for number, line in enumerate(lines, 1):
            literal = quoted.search(line) is not None
            dynamic = (not literal) and ('f"' in line or "f'" in line or "{" in line) and (
                f'{family}{{' in line or f'"{name}:' in line or f"'{name}:" in line
                or (name.endswith(":") and (f'"{name}{{' in line or f"'{name}{{" in line)))
            if not (literal or dynamic):
                continue
            where = f"{path}:{number}"
            stripped = line.strip()
            is_comment = stripped.startswith("#") or stripped.startswith("//")
            # বাংলা: `labels =` স্ট্রিং-মিল `if ... in labels`-এও মিলে যায় — তাই assignment
            # হিসেবে আলাদা করে দেখি; একই ভাবে `in `<name>`:` সবসময় পড়া, লেখা নয়।
            assignment = re.match(r"\s*(?:[A-Za-z_]\w*\s*=\s*|return\s+|const\s+|let\s+)", line) is not None
            is_condition = re.search(r"\bif\b|\bin\b|\bnot\s+in\b|\bfor\b", line) is not None and not assignment
            is_write = (not is_condition) and (
                any(hint in line for hint in WRITE_HINTS) or assignment and "[" in line)
            if is_comment:
                # বাংলা: মন্তব্য = মানুষ/এজেন্টের জন্য নোট, চালিত আচরণ নয় — দুই তালিকাতেই নয়।
                continue
            if is_write:
                writes.append(where)
            elif any(hint in line for hint in READ_HINTS):
                reads.append(where)
            else:
                # বাংলা: নিশ্চিত না হলে "পড়া" ধরি — ভুল করে মৃত ঘোষণা করা বিপজ্জনক।
                reads.append(where)
    return writes, reads


def live_counts(repo: str) -> dict[str, int]:
    """বাংলা: খোলা ইস্যু+PR-এ প্রতিটি লেবেলের বাস্তব উপস্থিতি।"""
    cmd = ["gh", "api", "--paginate", f"repos/{repo}/issues?state=open&per_page=100"]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)  # nosec B603
    if result.returncode != 0:
        raise RuntimeError(f"gh api failed: {result.stderr.strip()[:200]}")
    counts: dict[str, int] = {}
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        for item in json.loads(line):
            for label in item.get("labels") or []:
                counts[label["name"]] = counts.get(label["name"], 0) + 1
    return counts


def build_report(repo: str, *, offline_counts: dict[str, int] | None = None) -> list[Usage]:
    data = yaml.safe_load(SSOT.read_text(encoding="utf-8"))
    files = scan_sources(REPO_ROOT)
    counts = offline_counts if offline_counts is not None else live_counts(repo)
    report: list[Usage] = []
    for entry in data["labels"]:
        name = entry["name"]
        if "*" in name:  # বাংলা: পরিবার-লেবেল (seq:*, group:*) — নির্দিষ্ট নাম নয়
            continue
        writes, reads = classify_lines(name, files)
        # বাংলা: পরিবার-সদস্য (`repo:supremeai-public`) কোনো লিটারেল না থাকলেও তার
        # পরিবারের টেমপ্লেট (`repo:{repo}`) থাকলে সেটি লেখা-পথ।
        if not writes and not reads:
            writes, reads = classify_lines(name.split(":")[0] + ":", files)
        report.append(Usage(name, entry["lifecycle"], writes, reads, counts.get(name, 0)))
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit label usage: written, read, or dead (#2049)")
    parser.add_argument("--repo", default=DEFAULT_REPO)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--unused", action="store_true", help="list removal candidates; exit 1 if any")
    args = parser.parse_args(argv)

    try:
        # বাংলা: "unused" শ্রেণি শুধু code-ref দিয়ে ঠিক হয় (`live` কখনো তা বদলায় না), তাই `--unused`
        # গার্ড hermetic — gh/নেটওয়ার্ক লাগে না। আগে লাইভ-গণনা টানত, তাই token-হীন nightly রোস্টারে
        # (`gh auth login` চাই) exit 2 দিয়ে প্রতি রাতে পুরো Guard Roster লাল করত।
        offline = {} if args.unused and not args.json else None
        report = build_report(args.repo, offline_counts=offline)
    except (RuntimeError, OSError) as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 2

    if args.json:
        args.json.write_text(json.dumps([
            {"name": u.name, "lifecycle": u.lifecycle, "classification": u.classification,
             "writes": len(u.writes), "reads": len(u.reads), "live": u.live}
            for u in report
        ], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    buckets: dict[str, list[Usage]] = {}
    for usage in report:
        buckets.setdefault(usage.classification, []).append(usage)

    if args.unused:
        candidates = buckets.get("unused", [])
        for usage in candidates:
            print(f"UNUSED  {usage.name:26s} lifecycle={usage.lifecycle} live=0 code-refs=0")
        if candidates:
            print(f"❌ {len(candidates)} label(s) with no writer, no reader and no live use", file=sys.stderr)
            return 1
        print("✅ no unused labels — every declared label is written or read somewhere")
        return 0

    print(f"{'label':26s} {'class':10s} {'life':8s} {'write':>5s} {'read':>5s} {'live':>5s}")
    for usage in sorted(report, key=lambda u: (u.classification, u.name)):
        print(f"{usage.name:26s} {usage.classification:10s} {usage.lifecycle:8s} "
              f"{len(usage.writes):>5d} {len(usage.reads):>5d} {usage.live:>5d}")

    print()
    for name in ("used", "dormant", "read-only", "unused", "retired"):
        members = buckets.get(name, [])
        print(f"{name:10s} {len(members):3d}  " + ", ".join(u.name for u in members[:8])
              + (" …" if len(members) > 8 else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
