#!/usr/bin/env python3
"""বাংলা (#2034, P4): code budget-এর প্রমাণ — বর্তমান SSOT নীতিতে ইতিহাসের কত % কাজ admin hold-এ যেত।

`rules.yml → code_budget_policy` হাতে বসানো সংখ্যা নয়, মাপা: main-এর শেষ N merged commit (first-parent)
আবার চালিয়ে প্রতিটি নতুন ফাইল ও monolith growth-কে একই `code_budget_policy` দিয়ে বিচার করে, শ্রেণিভেদে
hold rate আর বণ্টন (p50/p75/p90) দেখায়। লক্ষ্য: hold rate `TARGET` সীমার মধ্যে — কম হলে নীতি ঢিলা
(bloat ঢুকছে), বেশি হলে ঘর্ষণ (কৃত্রিম split-এর চাপ)। স্ক্রিপ্ট কিছু বদলায় না; rules.yml বদলানো
admin-reviewed PR-এ (GATE_LIST_PATHS)।

    python scripts/ci/calibrate_code_budgets.py [--commits 300] [--json]
"""
from __future__ import annotations

import argparse
import json
import subprocess  # nosec B404 - read-only static git argv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from code_budget_policy import categorize, load_policy, monolith_problem, new_file_problems  # noqa: E402
from code_diff_scope import REPO_ROOT, is_tracked_path  # noqa: E402

TARGET = (0.02, 0.15)  # বাংলা: hold rate এর বাইরে গেলে নীতি পুনর্বিবেচনা


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=False)  # nosec B603 B607


def history(commits: int, ref: str) -> list[tuple[str, list[tuple[int, int, str]]]]:
    out = _git("log", ref, "--first-parent", "--format=@%H", "--numstat", "-n", str(commits))
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip() or "git log failed")
    rows: list[tuple[str, list[tuple[int, int, str]]]] = []
    for line in out.stdout.splitlines():
        if line.startswith("@"):
            rows.append((line[1:], []))
        elif line.strip() and rows:
            adds, dels, path = line.split("\t", 2)
            if adds != "-" and is_tracked_path(path):
                rows[-1][1].append((int(adds), int(dels), path))
    return rows


def _quantiles(values: list[float]) -> dict[str, float]:
    if not values:
        return {}
    ordered = sorted(values)
    pick = lambda q: ordered[min(len(ordered) - 1, int(len(ordered) * q))]  # noqa: E731
    return {"n": len(ordered), "p50": pick(0.5), "p75": pick(0.75), "p90": pick(0.9)}


def measure(commits: int, ref: str, policy: dict) -> dict:
    stats: dict[str, dict[str, list]] = {}
    for sha, files in history(commits, ref):
        for adds, dels, path in files:
            category = categorize(path, policy)
            if category == "exempt":
                continue
            bucket = stats.setdefault(category, {"new": [], "new_held": [], "growth": [], "growth_held": []})
            before = _git("cat-file", "-p", f"{sha}~1:{path}")
            if before.returncode != 0:  # বাংলা: আগে ছিল না = নতুন ফাইল
                bucket["new"].append(adds)
                bucket["new_held"].append(bool(new_file_problems(path, adds, (0, ""), policy)))
                continue
            size = len(before.stdout.splitlines())
            if size >= int(policy["monolith_threshold"]) and adds > dels:
                bucket["growth"].append(adds - dels)
                bucket["growth_held"].append(bool(monolith_problem(path, size, size + adds - dels, policy)))
    report = {}
    for category, bucket in sorted(stats.items()):
        events = bucket["new_held"] + bucket["growth_held"]
        rate = sum(events) / len(events) if events else 0.0
        report[category] = {
            "new_file_lines": _quantiles(bucket["new"]), "monolith_net_growth": _quantiles(bucket["growth"]),
            "events": len(events), "would_hold": sum(events), "hold_rate": round(rate, 3),
            "verdict": "ok" if TARGET[0] <= rate <= TARGET[1] or len(events) < 20 else
                       ("too_loose" if rate < TARGET[0] else "too_strict"),
        }
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--commits", type=int, default=300)
    parser.add_argument("--ref", default="origin/main")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = measure(args.commits, args.ref, load_policy())
    except RuntimeError as exc:
        print(f"calibrate_code_budgets: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0
    for category, row in report.items():
        print(f"{category:7} events={row['events']:4} would_hold={row['would_hold']:3} "
              f"hold_rate={row['hold_rate']:.1%} verdict={row['verdict']}")
        print(f"        new files {row['new_file_lines']}  monolith growth {row['monolith_net_growth']}")
    print(f"target hold rate {TARGET[0]:.0%}–{TARGET[1]:.0%}; outside it → rules.yml code_budget_policy পুনর্বিবেচনা")
    return 0


if __name__ == "__main__":
    sys.exit(main())
