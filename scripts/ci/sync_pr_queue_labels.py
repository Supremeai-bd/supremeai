#!/usr/bin/env python3
"""PR priority-queue rank-label sync — admin-approval visibility (rank প্রতি-PR-তালিকায়).

বাংলা: config/pr_pipeline_queue.yaml-এর rank (তালিকা-অবস্থান) প্রতিটি খোলা PR-এ
`queue:rank-<N>` label-এ প্রকাশ করে — admin HITL-অনুমোদন rank-অনুসারে করতে পারেন
(rules.yml :: pr_pipeline_policy.rank_visibility_labels)। needs-fix/blocked-স্ট্যাটাস
`queue:needs-fix`/`queue:blocked` label-এও দৃশ্যমান। কিউ-বহির্ভূত PR-থেকে পুরনো
queue:* label সরে। Pure-কোর টেস্টেবল: tests/ci/test_pr_queue_rank_sync.py।

ব্যবহার: python3 scripts/ci/sync_pr_queue_labels.py [--dry-run]
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

QUEUE_PATH = "config/pr_pipeline_queue.yaml"
RANK_PREFIX = "queue:rank-"
STATUS_LABELS = {"needs-fix": "queue:needs-fix", "blocked": "queue:blocked"}
RANK_COLOR = "1d76db"
STATUS_COLOR = "d93f0b"


def load_queue(path: str = QUEUE_PATH) -> list[dict]:
    import yaml

    with open(path, encoding="utf-8") as stream:
        return yaml.safe_load(stream)["queue"]


def desired_labels(entry: dict, position: int) -> set[str]:
    """এন্ট্রির জন্য প্রত্যাশিত queue:* label-সেট (rank + status)।"""
    labels = {f"{RANK_PREFIX}{position}"}
    status = entry.get("status", "open")
    if status in STATUS_LABELS:
        labels.add(STATUS_LABELS[status])
    return labels


def build_label_plan(entries: list[dict], pr_labels: dict[tuple[str, int], list[str]]) -> dict:
    """plan = ensure_labels + set (full label-set per (repo, pr), atomic PUT)।

    pr_labels: {(repo, pr_number): [বর্তমান labels]} — কিউ-বহির্ভূত PR-এর
    স্টেল queue:*-label-ও set-এর মাধ্যমেই সরে (non-queue labels অক্ষত থাকে)।
    """
    want: dict[tuple[str, int], set[str]] = {}
    ensure: set[str] = set()
    for position, entry in enumerate(entries, start=1):
        key = (entry["repo"], entry["pr"])
        want[key] = desired_labels(entry, position)
        ensure |= want[key]

    plan: dict = {"ensure_labels": {}, "set": {}}
    for key, existing in pr_labels.items():
        keep = [label for label in existing if not label.startswith("queue:")]
        full = sorted(set(keep) | want.get(key, set()))
        if full != sorted(existing):
            plan["set"][key] = full

    # label রঙ-ম্যাপ (ensure-ধাপে তৈরি; বিদ্যমান হলে 422 নীরব-উপেক্ষা)
    for label in sorted(ensure):
        color = STATUS_COLOR if label in STATUS_LABELS.values() else RANK_COLOR
        plan["ensure_labels"][label] = color
    return plan


def _gh(args: list[str]) -> str:
    env = dict(os.environ)
    return subprocess.check_output(["gh", *args], text=True, env=env, stderr=subprocess.DEVNULL)


def _collect_open_pr_labels(repo: str) -> dict[tuple[str, int], list[str]]:
    raw = _gh(["api", f"repos/Supremeai-bd/{repo}/pulls?state=open&per_page=100",
               "--jq", ".[] | {number: .number, labels: [.labels[].name]}"])
    out: dict[tuple[str, int], list[str]] = {}
    for line in raw.splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        out[(repo, int(row["number"]))] = [str(label) for label in row.get("labels", [])]
    return out


def _ensure_label(repo: str, name: str, color: str, dry: bool) -> None:
    if dry:
        print(f"[dry] ensure label {repo}:{name}")
        return
    subprocess.run(
        ["gh", "api", "-X", "POST", f"repos/Supremeai-bd/{repo}/labels",
         "-f", f"name={name}", "-f", f"color={color}"],
        check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # 422 = already exists — নীরব-উপেক্ষা


def _set_labels(repo: str, pr: int, labels: list[str], dry: bool) -> None:
    if dry:
        print(f"[dry] set {repo}#{pr} → {labels}")
        return
    body = json.dumps({"labels": labels})
    subprocess.run(
        ["gh", "api", "-X", "PUT", f"repos/Supremeai-bd/{repo}/issues/{pr}/labels", "--input", "-"],
        check=True, input=body, text=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def main() -> int:
    dry = "--dry-run" in sys.argv
    entries = load_queue()
    repos = sorted({entry["repo"] for entry in entries})
    pr_labels: dict[tuple[str, int], list[str]] = {}
    for repo in repos:
        try:
            pr_labels.update(_collect_open_pr_labels(repo))
        except (subprocess.CalledProcessError, FileNotFoundError, OSError) as exc:
            print(f"::warning::{repo}: PR-লিস্ট আনা গেল না ({type(exc).__name__}: {exc})")
    plan = build_label_plan(entries, pr_labels)

    for (repo, pr), full in sorted(plan["set"].items()):
        print(f"{repo}#{pr} → {full}")
    if not plan["set"]:
        print("queue:* labels সম্পূর্ণ in-sync — কোনো পরিবর্তন নেই।")
        return 0

    for repo in repos:
        for label, color in plan["ensure_labels"].items():
            _ensure_label(repo, label, color, dry)
    for (repo, pr), full in plan["set"].items():
        _set_labels(repo, pr, full, dry)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
