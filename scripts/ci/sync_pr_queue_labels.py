#!/usr/bin/env python3
"""PR priority-queue rank-label sync — admin-approval visibility (rank প্রতি-PR-তালিকায়).

বাংলা: config/pr_pipeline_queue.yaml-এর rank (তালিকা-অবস্থান) প্রতিটি খোলা PR-এ
`queue:rank-<N>` label-এ প্রকাশ করে — admin HITL-অনুমোদন rank-অনুসারে করতে পারেন
(rules.yml :: pr_pipeline_policy.rank_visibility_labels)। needs-fix/blocked-স্ট্যাটাস
`queue:needs-fix`/`queue:blocked` label-এও দৃশ্যমান। কিউ-বহির্ভূত PR-থেকে পুরনো
queue:* label সরে। Pure-কোর টেস্টেবল: tests/ci/test_pr_queue_rank_sync.py।

লাইভ-অটো-র‍্যাঙ্ক (pr_queue_reconcile_from_live): হাতে-লেখা স্ট্যাটিক তালিকার
স্টেল-র‍্যাঙ্ক (মার্জড PR rank-1 দখল) চিরতরে বন্ধ — sync-প্রতি লাইভ-খোলা PR থেকে
কিউ পুনর্গঠন: (১) বন্ধ/মার্জড এন্ট্রি বাদ; (২) কিউ-বহির্ভূত খোলা PR যোগ
(level 2 ডিফল্ট); (৩) অর্ডার = (level asc, PR-number asc) — প্রায়োরিটি +
lowest PR number; (৪) ফাইল-পুনর্লেখন হেডার অক্ষত রেখে। gh-অনুপলব্ধ হলে
fail-safe no-op — sync কখনো ব্যর্থ হয় না।

ব্যবহার: python3 scripts/ci/sync_pr_queue_labels.py [--dry-run] [--no-reconcile]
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


def reconcile_entries(entries: list[dict], live: dict[str, "set[int] | None"]) -> tuple[list[dict], dict]:
    """লাইভ-খোলা PR থেকে কিউ পুনর্গঠন — স্টেল-র‍্যাঙ্ক অসম্ভব।

    gh-ব্যর্থতায় (None) অপরিবর্তিত entries ফেরে (fail-safe)। ফেরত:
    (entries, {dropped, added, reordered})।
    """
    repos = {entry["repo"] for entry in entries}
    if any(repo not in live or live[repo] is None for repo in repos) or not entries:
        return entries, {"dropped": [], "added": [], "reordered": False}
    before = [(entry["repo"], entry["pr"]) for entry in entries]
    kept = [entry for entry in entries if entry["pr"] in live[entry["repo"]]]
    dropped = [f"{repo}#{pr}" for repo, pr in before if pr not in live[repo]]
    existing = {(entry["repo"], entry["pr"]) for entry in kept}
    added: list[str] = []
    for repo in sorted(live):
        for pr in sorted(live[repo]):
            if (repo, pr) not in existing:
                kept.append({
                    "pr": pr,
                    "repo": repo,
                    "level": 2,
                    "lane": "owner-merge" if repo == "supremeai-public" else "agent",
                    "status": "open",
                    "reason": "auto-reconcile: live open PR (lowest-first)",
                })
                added.append(f"{repo}#{pr}")
                existing.add((repo, pr))
    kept.sort(key=lambda entry: (entry.get("level", 2), entry["pr"]))
    after = [(entry["repo"], entry["pr"]) for entry in kept]
    return kept, {"dropped": dropped, "added": added, "reordered": before != after}


def render_queue_text(text: str, entries: list[dict]) -> str:
    """এন্ট্রি-ব্লক সিরিয়ালাইজ — হেডার/মন্তব্য/পলিসি-লাইন byte-অক্ষত।"""
    idx = text.find("  - pr:")
    head = text[:idx] if idx >= 0 else text
    if not head.endswith("\n"):
        head += "\n"

    def _quote(value: str) -> str:
        return str(value).replace("\\", "\\\\").replace('"', "'")

    lines: list[str] = []
    for entry in entries:
        lines.append(f"  - pr: {entry['pr']}")
        lines.append(f"    repo: {entry['repo']}")
        lines.append(f"    level: {entry.get('level', 2)}")
        lines.append(f"    lane: {entry.get('lane', 'agent')}")
        lines.append(f"    status: {entry.get('status', 'open')}")
        if entry.get("fix_note"):
            lines.append(f'    fix_note: "{_quote(entry["fix_note"])}"')
        lines.append(f'    reason: "{_quote(entry.get("reason", ""))}"')
    return head + "\n".join(lines) + "\n"


def main() -> int:
    dry = "--dry-run" in sys.argv
    reconcile = "--no-reconcile" not in sys.argv
    entries = load_queue()
    pr_labels: dict[tuple[str, int], list[str]] = {}
    live: dict[str, "set[int] | None"] = {}
    for repo in ("supremeai", "supremeai-public"):
        try:
            pr_labels.update(_collect_open_pr_labels(repo))
            live[repo] = {pr for (r, pr) in pr_labels if r == repo}
        except (subprocess.CalledProcessError, FileNotFoundError, OSError) as exc:
            print(f"::warning::{repo}: PR-লিস্ট আনা গেল না ({type(exc).__name__}: {exc})")
            live[repo] = None
    if reconcile:
        entries, report = reconcile_entries(entries, live)
        if report["dropped"] or report["added"] or report["reordered"]:
            print(f"reconcile: বাদ={report['dropped']} যোগ={report['added']} পুনর্ক্রম={report['reordered']}")
            if not dry:
                try:
                    with open(QUEUE_PATH, encoding="utf-8") as stream:
                        original = stream.read()
                    with open(QUEUE_PATH, "w", encoding="utf-8") as stream:
                        stream.write(render_queue_text(original, entries))
                except OSError as exc:
                    print(f"::warning::queue-ফাইল-পুনর্লেখন ব্যর্থ — labels তবুও লাইভ-অনুযায়ী: {exc}")
    repos = sorted({entry["repo"] for entry in entries})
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
