#!/usr/bin/env python3
"""Diff-coverage gate — নতুন/বদলানো লাইন কতটা test দিয়ে ঢাকা (adoption roadmap)।

বাংলা: legacy coverage মাপা নয়, ঢালু করা নয় — নতুন code-এর লাইনগুলোর ওপর
gate। Input দুটো: coverage.py-এর JSON report + unified diff (git)। Pure core
(`parse_unified_diff` + `compute_diff_coverage`) আলাদা করে testable; CLI
শুধু wiring। Coverage file-এ নেই এমন changed file = relevant কিন্তু uncovered
(সৎ গণনা: নতুন file test ছাড়াই এলে সেটা ধরা পড়ে)।
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess  # nosec B404 - fixed argv, no shell
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def parse_unified_diff(text: str) -> dict[str, list[int]]:
    """Unified diff → {new_path: [new-side line numbers added/changed]}।"""
    changed: dict[str, list[int]] = {}
    current_path: str | None = None
    new_line = 0
    remaining = 0
    for line in text.splitlines():
        if line.startswith("+++ "):
            target = line[4:].strip()
            current_path = None if target == "/dev/null" else target.removeprefix("b/")
            continue
        hunk = _HUNK.match(line)
        if hunk:
            new_line = int(hunk.group(1))
            remaining = int(hunk.group(2) or 1)
            continue
        if current_path is None or remaining <= 0:
            continue
        if line.startswith("-"):
            continue  # removed line: new-side count অপরিবর্তিত
        if line.startswith("+"):
            changed.setdefault(current_path, []).append(new_line)
        # context (' ') line-ও new-side এগিয়ে যায়
        new_line += 1
        remaining -= 1
    return changed


def compute_diff_coverage(
    coverage: dict, changed: dict[str, list[int]], threshold: float
) -> dict:
    """coverage.py JSON ({files: {path: {executed_lines, missing_lines}}}) +
    changed lines → verdict। Path মিল: coverage-এর key-তে path suffix মিললেই ধরা হয়।"""
    files_cov: dict = coverage.get("files") or {}
    # coverage keys সাধারণত absolute বা repo-relative — suffix index বানাই
    by_suffix: dict[str, dict] = {}
    for key, data in files_cov.items():
        by_suffix[key.replace("\\", "/")] = data

    def _lookup(path: str) -> dict | None:
        cleaned = path.replace("\\", "/")
        if cleaned in by_suffix:
            return by_suffix[cleaned]
        for key, data in by_suffix.items():
            if key.endswith("/" + cleaned) or cleaned.endswith("/" + key):
                return data
        return None

    relevant = 0
    covered = 0
    missing: dict[str, list[int]] = {}
    no_data: list[str] = []
    for path, lines in sorted(changed.items()):
        if not lines:
            continue
        data = _lookup(path)
        if data is None:
            no_data.append(path)
            relevant += len(lines)
            missing[path] = sorted(lines)
            continue
        executed = set(data.get("executed_lines") or [])
        for lineno in lines:
            relevant += 1
            if lineno in executed:
                covered += 1
            else:
                missing.setdefault(path, []).append(lineno)

    percent = 100.0 if relevant == 0 else (covered * 100.0 / relevant)
    return {
        "relevant_lines": relevant,
        "covered_lines": covered,
        "percent": round(percent, 2),
        "threshold": threshold,
        "ok": percent >= threshold,
        "missing": {k: sorted(v) for k, v in sorted(missing.items())},
        "no_coverage_data": no_data,
    }


def _git_diff(ref: str) -> str:
    proc = subprocess.run(  # nosec B603 - fixed argv
        ["git", "diff", "-U0", "--no-color", ref], cwd=ROOT, capture_output=True, text=True, timeout=300, check=False
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git diff failed: {proc.stderr.strip()[:200]}")
    return proc.stdout


def _self_test() -> int:
    diff = (
        "diff --git a/x.py b/x.py\n"
        "--- a/x.py\n"
        "+++ b/x.py\n"
        "@@ -1,2 +1,3 @@\n"
        " line1\n"
        "-old\n"
        "+new1\n"
        "+new2\n"
    )
    parsed = parse_unified_diff(diff)
    if parsed != {"x.py": [2, 3]}:
        print(f"self-test FAIL parse: {parsed}")
        return 1
    coverage = {"files": {"x.py": {"executed_lines": [2], "missing_lines": [3]}}}
    verdict = compute_diff_coverage(coverage, parsed, 80.0)
    ok = verdict["relevant_lines"] == 2 and verdict["covered_lines"] == 1 and not verdict["ok"]
    verdict2 = compute_diff_coverage(coverage, {"x.py": [2]}, 80.0)
    ok = ok and verdict2["ok"] and verdict2["percent"] == 100.0
    print("diff_coverage_gate self-test:", "OK" if ok else f"FAIL {verdict}")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Gate on coverage of changed lines")
    parser.add_argument("--coverage", default="coverage.json", help="coverage.py JSON report path")
    parser.add_argument("--threshold", type=float, default=80.0, help="minimum diff-coverage percent")
    parser.add_argument("--diff-base", default="HEAD", help="git diff base ref")
    parser.add_argument("--diff-file", default="", help="read unified diff from file instead of git")
    parser.add_argument("--self-test", action="store_true", help="run built-in smoke checks and exit")
    args = parser.parse_args(argv)

    if args.self_test:
        return _self_test()
    try:
        coverage = json.loads(Path(args.coverage).read_text(encoding="utf-8"))
        diff_text = Path(args.diff_file).read_text(encoding="utf-8") if args.diff_file else _git_diff(args.diff_base)
    except (OSError, json.JSONDecodeError, RuntimeError) as exc:
        print(f"diff_coverage_gate error: {exc}", file=sys.stderr)
        return 2

    verdict = compute_diff_coverage(coverage, parse_unified_diff(diff_text), args.threshold)
    print(
        f"diff coverage: {verdict['percent']}% ({verdict['covered_lines']}/{verdict['relevant_lines']} lines) "
        f"threshold={args.threshold}% -> {'OK' if verdict['ok'] else 'BELOW THRESHOLD'}"
    )
    for path, lines in verdict["missing"].items():
        preview = ",".join(str(n) for n in lines[:10])
        print(f"  uncovered {path}: {preview}{'...' if len(lines) > 10 else ''}")
    return 0 if verdict["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
