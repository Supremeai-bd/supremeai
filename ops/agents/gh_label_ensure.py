#!/usr/bin/env python3
"""Shared GitHub label-ensure helper (#3278) — issue-filing funnel revival.

বাংলা মন্যব্য (#3278 root-cause): `gh issue create --label X` তখনই পুরো create
ব্যর্থ করে যখন লেবেল X রিপোতে নেই (GitHub API-তে conditional-create নেই)।
লাইভ ঘটনা: rules_breaker-এর ৩৩ security-finding নীরবে হারাল
(`could not add label: 'vulnerability' not found`); create_issue.py-ও
`--severity high` → label `high` (repo-তে নেই) তে মৃত — fallback-ও একই ভাঙা
লেবেল ব্যবহার করত।

চুক্তি:
  ensure_labels(["a", "b"]) → প্রতিটি লেবেল existence-check + অনুপস্থিত হলে
  সৃষ্টি (idempotent, race-tolerant) → issue-create-এর জন্য প্রস্তুত তালিকা
  return। Paginated gh api দিয়ে সম্পূর্ণ existence যাচাই।

বাংলা: #1387 migration — known type aliases normalize; অজানা নতুন definition
policy ছাড়া নয়। Existing machine labels retained; failure caller bypass করবে না।
"""

from __future__ import annotations

import argparse
import json
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import sys
from pathlib import Path

# বাংলা: Tower image-এও একই static policy file; আলাদা runtime registry নয়।
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "infrastructure/mcp-control-plane/sidecars"))
from issue_label_policy import LabelPolicyError, POLICY, validate_new_labels

DEFAULT_REPO = "Supremeai-bd/supremeai"


class LabelEnsureError(RuntimeError):
    """Label existence যাচাই/সৃষ্টি অবকাঠামোগতভাবে ব্যর্থ — নীরব ডিগ্রেড নিষেধ।"""


def _existing_labels(repo: str) -> frozenset[str]:
    """রিপোর বর্তমান লেবেল-সেট (সম্পূর্ণ paginated read; stale cache নয়)।"""
    cmd = ["gh", "api", "--paginate", "--slurp", f"repos/{repo}/labels?per_page=100"]
    try:
        res = subprocess.run(  # nosec B603 - static list-argv tool invocation, shell=False
            cmd, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=30, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise LabelEnsureError(f"gh label list failed: {exc}") from exc
    if res.returncode != 0:
        raise LabelEnsureError(
            f"gh label list failed (exit {res.returncode}): {(res.stderr or '')[:200]}"
        )
    try:
        pages = json.loads(res.stdout)
        if not isinstance(pages, list) or not pages or not all(isinstance(page, list) for page in pages):
            raise ValueError("Expected complete paginated label arrays")
        names = []
        for page in pages:
            for item in page:
                if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"]:
                    raise ValueError("Malformed GitHub label definition")
                names.append(item["name"])
        return frozenset(names)
    except (ValueError, TypeError) as exc:
        raise LabelEnsureError(f"gh label list output parse failed: {exc}") from exc


def _create_label(label: str, repo: str) -> bool:
    """অনুপস্থিত লেবেল সৃষ্টি। Race-tolerant: সমান্তরাল creator-এ ইতিমধ্যে
    তৈরি হয়ে গেলে ("already exists") সেটা সাফল্যই ধরা হয়।
    Return: True = এই কলে তৈরি হলো বা ইতিমধ্যে আছে।"""
    cmd = ["gh", "label", "create", label, "--color", POLICY["canonical_color"]]
    if repo:
        cmd.extend(["--repo", repo])
    try:
        res = subprocess.run(  # nosec B603 - static list-argv tool invocation, shell=False
            cmd, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=30, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise LabelEnsureError(f"gh label create '{label}' failed: {exc}") from exc
    if res.returncode == 0:
        return True
    stderr = (res.stderr or "").lower()
    if "already exists" in stderr and label.casefold() in {name.casefold() for name in _existing_labels(repo)}:
        return True  # race-lost কিন্তু লক্ষ্য পূর্ণ — লেবেল এখন আছে
    raise LabelEnsureError(
        f"gh label create '{label}' failed (exit {res.returncode}): {(res.stderr or '')[:200]}"
    )


def ensure_labels(labels: list[str], repo: str = DEFAULT_REPO) -> list[str]:
    """প্রতিটি লেবেল নিশ্চিত করো (থাকলে রাখো, না থাকলে সৃষ্টি) → প্রস্তুত তালিকা।

    - খালি/সাদা-স্পেস লেবেল চুপচাপ বাদ (gh CLI সেগুলোতে ব্যর্থ হয়)।
    - সব লেবেল ইতিমধ্যে থাকলে কোনো লেখা-কল হয় না (শুধু একটি list-কল)।
    - LabelEnsureError = infrastructure-failure — caller স্পষ্টভাবে সামলাবে।
    """
    if not labels:
        return []
    existing = _existing_labels(repo)
    try:
        cleaned = validate_new_labels(labels, existing)
    except LabelPolicyError as exc:
        raise LabelEnsureError(str(exc)) from exc
    for lbl in cleaned:
        if lbl.casefold() not in {name.casefold() for name in existing}:
            _create_label(lbl, repo)
    return cleaned


def main(argv: list[str] | None = None) -> int:
    """CLI: python gh_label_ensure.py LABEL [LABEL...] [--repo OWNER/REPO]"""
    parser = argparse.ArgumentParser(description="Ensure GitHub labels exist (create missing)")
    parser.add_argument("labels", nargs="+", help="labels to ensure")
    parser.add_argument("--repo", default=DEFAULT_REPO, help="target repository")
    parser.add_argument(
        "--quiet", action="store_true",
        help="print only the ensured labels (machine-readable, space-separated)",
    )
    args = parser.parse_args(argv)
    try:
        ensured = ensure_labels(args.labels, repo=args.repo)
    except LabelEnsureError as exc:
        print(f"❌ [gh_label_ensure] {exc}", file=sys.stderr)
        return 1
    if args.quiet:
        print(" ".join(ensured))
    else:
        for lbl in ensured:
            print(f"✅ label ensured: {lbl}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
