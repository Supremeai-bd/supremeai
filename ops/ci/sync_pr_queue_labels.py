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
(level 2 ডিফল্ট); (৩) বিদ্যমান manual order অক্ষত; নতুন PR শেষে repo/number-ক্রমে যোগ; (৪) ফাইল-পুনর্লেখন হেডার অক্ষত রেখে। gh-অনুপলব্ধ হলে
fail-safe no-op — তবে eligibility check অসম্পূর্ণ snapshot-এ fail-closed।

ব্যবহার: python3 ops/ci/sync_pr_queue_labels.py [--dry-run] [--no-reconcile]
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import sys
import time
from pathlib import Path
from typing import Any

# বাংলা (#2049): retired নাম নয় — SSOT-এর ক্যানন; একই helper পাঁচটি মডিউল ব্যবহার করে।
# মডিউল-স্তরের import (ফাইলের মাঝে নয়): `spec_from_file_location` দিয়ে লোড হলেও sync-এর
# sys.path প্রস্তুত থাকুক, নাহলে import-order-ভেদ্য ModuleNotFoundError।
sys.path.insert(0, str(Path(__file__).resolve().parent))
from label_github_io import canonical_labels as _canonical_labels  # noqa: E402
from label_github_io import remove_all_variants as _remove_all_variants

if __package__:
    from .gh_transport import queue_gh as _gh
else:
    # বাংলা: standalone execution-এ অন্য PYTHONPATH নয়, নিজের checkout-এর sibling।
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        from gh_transport import queue_gh as _gh
    finally:
        sys.path.pop(0)

QUEUE_PATH = "config/pr_pipeline_queue.yaml"
RANK_PREFIX = "queue:rank-"
STATUS_LABELS = {
    "needs-fix": _canonical_labels("hold:needs-fix")[0],
    "ci-failed": _canonical_labels("hold:ci-failed")[0],
    "merge-conflict": _canonical_labels("hold:merge-conflict")[0],
    "needs-update": _canonical_labels("queue:needs-update")[0],
    "blocked": _canonical_labels("queue:blocked")[0],
}
# বাংলা (#2049): দুটো আলাদা জিনিস, আগে একটাই ভেরিয়েবল দিয়ে দুটোই বোঝানো হচ্ছিল।
#   · STATUS_LABELS      — sync **লেখে** এই নামগুলো (SSOT-এর ক্যানন: hold:needs-fix …)
#   · SYNC_MANAGED_LABELS — sync **অপসারণও** করতে পারে (নিজের লেখা queue:* + retired queue:*)
# `hold:*` কখনো sync-managed নয়: ওগুলো owner/মানুষের প্রমাণ। ব্যতিক্রম শুধু
# `recheck_unheld`-পথ, যেখানে প্রমাণসহ hold ছাড়া হয়।
RETIRED_STATUS_LABELS = frozenset({"queue:needs-fix", "queue:merge-conflict", "queue:needs-owner-review"})
#: বাংলা: `hold:needs-fix` একমাত্র hold-লেবেল যেটা **মানুষ নিজে** দেয় (ম্যানুয়ালি "ফিক্স করো"),
#: তাই sync ওটা কখনো নিজে সরায় না — কেবল `recheck_unheld`-এ প্রমাণসহ ছাড়ে।
OWNER_HOLD_LABELS = frozenset({"hold:needs-fix"})
SYNC_MANAGED_LABELS = (RETIRED_STATUS_LABELS | frozenset(STATUS_LABELS.values())) - OWNER_HOLD_LABELS
KNOWN_REPOS = ("supremeai", "supremeai-public")
RANK_COLOR = "1d76db"
STATUS_COLOR = "d93f0b"
# বাংলা: consolidation-কনফ্লিক্ট মার্কার — থাকলে rank-label সরে, শুধু needs-fix লেবেল থাকে।
FOLD_CONFLICT_LABEL = "hold:fold-conflict"
NEEDS_OWNER_REVIEW_LABEL = "hold:owner-review"


def load_queue(path: str = QUEUE_PATH) -> list[dict]:
    import yaml

    with open(path, encoding="utf-8") as stream:
        return yaml.safe_load(stream)["queue"] or []


try:  # বাংলা: AI title-tag ছাঁটা squash subject; module না থাকলে (trusted-base rollout) আগের মতো GitHub default
    from pr_title_tag import squash_subject_args as _squash_subject_args
except ImportError:  # pragma: no cover - rollout bridge
    def _squash_subject_args(title: object, pr: int) -> list[str]:
        return []

try:
    from pr_github_status_labels import ci_failure_state, derive_github_status_labels, gating_checks
    from pr_queue_recheck_policy import can_reenter_rank_after_fix, next_rank_slot
    from queue_landing_hold import rerun_held_landing
    from rank2_prerun import _owner_api, prerun_rank2
    from pr_ci_runs import dispatch_after_update, dispatch_check_rows, dispatch_pr_ci, green_pr_ci, pr_runs, runs_path
except ImportError:
    from ops.ci.pr_github_status_labels import ci_failure_state, derive_github_status_labels, gating_checks
    from ops.ci.pr_queue_recheck_policy import can_reenter_rank_after_fix, next_rank_slot
    from ops.ci.queue_landing_hold import rerun_held_landing
    from ops.ci.rank2_prerun import _owner_api, prerun_rank2
    from ops.ci.pr_ci_runs import dispatch_after_update, dispatch_check_rows, dispatch_pr_ci, green_pr_ci, pr_runs, runs_path


def desired_labels(entry: dict, position: int) -> set[str]:
    """এন্ট্রির জন্য প্রত্যাশিত queue:* label-সেট (rank + status)।"""
    labels = {f"{RANK_PREFIX}{position}"}
    status = entry.get("status", "open")
    if status == "needs-fix":
        note = str(entry.get("fix_note") or "")
        if note == AUTO_CONFLICT_FIX_NOTE:
            labels.add(STATUS_LABELS["merge-conflict"])
        elif note == AUTO_CI_FIX_NOTE:
            labels.add(STATUS_LABELS["ci-failed"])
        elif note == AUTO_UNKNOWN_FIX_NOTE:
            labels.add(STATUS_LABELS["needs-fix"])
        else:
            labels.add(STATUS_LABELS["needs-fix"])
    elif status in STATUS_LABELS:
        labels.add(STATUS_LABELS[status])
    return labels


def _non_main_base(key: tuple[str, int], entry: dict[str, Any] | None = None) -> bool:
    """বাংলা (#2294 stall root-cause fix): base≠main PR-র PR-mode CI fail-closed
    (`not_targeting_main`) — rank/dispatch-এর জন্য অযোগ্য। stacked PR-র base PR
    merge হলে GitHub নিজেই retarget করে → পরের sync-এ rank পাবে। entry-তে `base`
    থাকলে সেটাই (pure-testable); নাহলে live `_collect_open_prs`-এর LIVE_BASES।
    অজানা base = পুরনো আচরণ রক্ষায় যোগ্য ধরা হয়।"""
    base = str((entry or {}).get("base") or LIVE_BASES.get(key) or "main")
    return base != "main"


def _rank_ineligible(entry: dict, labels: "list[str] | tuple[str, ...]") -> bool:
    """needs-fix স্ট্যাটাস, `hold:needs-fix` বা fold-conflict মার্কার থাকলে rank নয় (#1386)।"""
    # বাংলা: blocked ইচ্ছাকৃতভাবে rank রাখে — blocked এন্ট্রি গোটা কিউ থামায়, তাই অবস্থান দৃশ্যমান থাকা দরকার।
    if entry.get("status", "open") == "needs-fix" or entry.get("draft"):
        return True  # বাংলা: draft merge-অযোগ্য — rank-1-এ বসলে গোটা কিউ থামত (#2003)।
    if _non_main_base((entry["repo"], entry["pr"]), entry):
        return True  # বাংলা: base≠main PR CI চালাতে পারে না — rank-1-এ বসলে crown stall (#2294)।
    return bool(set(labels) & {"hold:needs-fix", "queue:needs-fix", FOLD_CONFLICT_LABEL, NEEDS_OWNER_REVIEW_LABEL})


def build_label_plan(
    entries: list[dict],
    pr_labels: dict[tuple[str, int], list[str]],
    pr_bodies: dict[tuple[str, int], str] | None = None,
    pr_states: dict[tuple[str, int], dict[str, Any]] | None = None,
) -> dict:
    """plan = ensure_labels + set (full label-set per (repo, pr), atomic PUT)।

    pr_labels: {(repo, pr_number): [বর্তমান labels]} — কিউ-বহির্ভূত PR-এর
    স্টেল queue:*-label-ও set-এর মাধ্যমেই সরে (non-queue labels অক্ষত থাকে)।

    বাংলা (#1426): pr_bodies দেওয়া থাকলে cross-repo peer-hash
    (`cross-repo-sync:pair=<hex>`) দিয়ে peer-group শনাক্ত হয় — একই কাজের
    private+public প্রতিরূপ গ্লোবাল র‍্যাঙ্ক-ক্রমে **একটিই ইউনিট**: গ্রুপে ঠিক
    একটি rank থাকবে, canonical private (supremeai) PR-এর উপর; peer-এর
    queue:rank-* সরে। ফলে দুই repo-মিলিত ক্রম ঘন (1,2,3…), শূন্য-গ্যাপ —
    mirror-কপি peer-এ একই rank বসালেও পরের sync-এ স্বয়ংক্রিয় স্ট্রিপ
    (duplicate rank-2/শূন্য rank-1 অসম্ভব)। body-তথ্য অনুপস্থিত হলে প্রতিটি
    entry স্বতন্ত্র ইউনিট — আগের আচরণ অক্ষত (backward-compat)।
    """
    want: dict[tuple[str, int], set[str]] = {}
    ensure: set[str] = set()
    pr_bodies = pr_bodies or {}

    # peer-group গঠন — SSOT-ক্রমে entries স্ক্যান করে pair-hash অনুযায়ী দলবদ্ধ।
    group_of: dict[tuple[str, int], str] = {}
    groups: dict[str, list[tuple[str, int]]] = {}
    for entry in entries:
        key = (entry["repo"], entry["pr"])
        phash = _pair_hash(pr_bodies.get(key, ""))
        if phash:
            gkey = f"pair:{phash}"
        else:
            gkey = f"unique:{key[0]}#{key[1]}"
        group_of[key] = gkey
        groups.setdefault(gkey, []).append(key)
    # প্রতি গ্রুপে rank-holder: canonical private repo-র প্রথম সদস্য; না থাকলে প্রথম সদস্য।
    holders: dict[str, tuple[str, int]] = {
        gkey: next((k for k in members if k[0] != "supremeai-public"), members[0])
        for gkey, members in groups.items()
    }

    # বাংলা মন্তব্য (#1386): needs-fix PR কোনো rank-স্লট দখল করবে না — rank শুধু যোগ্য
    # এন্ট্রির মধ্যে ঘনভাবে (1,2,3…) গোনা হয়, তাই নিচের সুস্থ PR উপরে উঠে আসে।
    # fix হয়ে needs-fix সরলে PR আবার যোগ্য হয় এবং পরের sync-এ নিজের কিউ-অবস্থানে rank পায়।
    # (#1426): peer-সদস্যও rank নয় — গ্রুপ-ইউনিটের rank শুধু holder-এর উপর।
    # বাংলা মন্তব্য (sticky live rank): বিদ্যমান queue:rank-N লেবেলধারী যোগ্য PR-গুলো
    # আগে নিজের rank-ক্রমে (1,2,3…) বসবে, তারপর unranked নতুন PR-গুলো entries-ক্রমে —
    # ফলে rank-1 মার্জ/ফেইল করলে rank-2 নিশ্চিতভাবেই rank-1 হয়, নতুন কোনো PR সামনে ঢুকে পড়ে না।
    def _live_rank(labels: "list[str] | tuple[str, ...]") -> int:
        best = 10**9
        for lbl in labels:
            if lbl.startswith(RANK_PREFIX):
                tail = lbl[len(RANK_PREFIX):]
                if tail.isdigit():
                    best = min(best, int(tail))
        return best

    eligible_entries: list[dict] = []
    for entry in entries:
        key = (entry["repo"], entry["pr"])
        existing = pr_labels.get(key, ())
        if _rank_ineligible(entry, existing) or holders[group_of[key]] != key:
            want[key] = {lbl for lbl in desired_labels(entry, 0) if not lbl.startswith(RANK_PREFIX)}
            if FOLD_CONFLICT_LABEL in existing:
                want[key].add(STATUS_LABELS["needs-fix"])  # fold-conflict = needs-fix (আগের আচরণ অক্ষত)
            if pr_states and key in pr_states:
                want[key] |= derive_github_status_labels(pr_states[key])
            ensure |= want[key]
        else:
            eligible_entries.append(entry)

    eligible_entries.sort(key=lambda e: _live_rank(pr_labels.get((e["repo"], e["pr"]), ())))
    position = 0
    for entry in eligible_entries:
        key = (entry["repo"], entry["pr"])
        position += 1
        want[key] = desired_labels(entry, position)
        if pr_states and key in pr_states:
            want[key] |= derive_github_status_labels(pr_states[key])
        ensure |= want[key]

    recheck_unheld: set[tuple[str, int]] = set()
    if position == 0 and pr_states:
        # বাংলা মন্তব্য: কোনো ranked PR না থাকলে non-owner-held MERGEABLE PR-কে rank-1-এ রিচেক-প্রোমোট।
        for entry in entries:
            key = (entry["repo"], entry["pr"])
            if _non_main_base(key, entry):
                continue  # বাংলা: base≠main PR CI চালাতে পারে না — recheck-প্রোমোশনও নয় (#2294)।
            st = pr_states.get(key) or {}
            if holders[group_of[key]] == key and can_reenter_rank_after_fix(st, pr_labels.get(key, ())):
                want[key] = {f"{RANK_PREFIX}{next_rank_slot(pr_labels)}"} | derive_github_status_labels(st)
                ensure |= want[key]; recheck_unheld.add(key); break

    plan: dict = {"ensure_labels": {}, "set": {}}
    for key, existing in pr_labels.items():
        keep = [label for label in existing
                if not label.startswith(RANK_PREFIX)
                and label not in SYNC_MANAGED_LABELS
                and not (key in recheck_unheld and label == "hold:needs-fix")]
        wanted = want.get(key, set())
        full = sorted(set(keep) | wanted)
        if full != sorted(existing):
            plan["set"][key] = full

    # label রঙ-ম্যাপ (ensure-ধাপে তৈরি; বিদ্যমান হলে 422 নীরব-উপেক্ষা)
    for label in sorted(ensure):
        color = STATUS_COLOR if label in STATUS_LABELS.values() else RANK_COLOR
        plan["ensure_labels"][label] = color
    return plan


def find_duplicate_rank_slots(pr_labels: dict[tuple[str, int], list[str]]) -> dict[str, list[tuple[str, int]]]:
    """একই queue:rank-* স্লটে একাধিক PR থাকলে তা শনাক্ত করে (1-PR-per-slot invariant)।"""
    by_rank: dict[str, list[tuple[str, int]]] = {}
    for key, labels in pr_labels.items():
        for label in labels:
            if label.startswith(RANK_PREFIX):
                by_rank.setdefault(label, []).append(key)
    return {rank: keys for rank, keys in by_rank.items() if len(keys) > 1}


def find_rank_gaps(pr_labels: dict[tuple[str, int], list[str]]) -> list[int]:
    """লাইভ rank-label সেটের ফাঁকা স্লট শনাক্ত করে (যেমন rank-1 শূন্য, rank-2..4 থাকা)।

    বাংলা: প্রতিটি sync স্বয়ংক্রিয়ভাবে ঘন (1..N) রিনাম্বার করে — তবে মার্জ-পরবর্তী/স্টেল
    উইন্ডোতে লাইভ লেবেলে গ্যাপ থাকতে পারে (rank-1 মার্জ হলে বাকিরা 2..N দেখায় —
    যেমন ২০২৬-১২-০৮-এর rank-2..5 উইন্ডো, গ্যাপ=[1])। গ্যাপ থাকলে সতর্কতা দেখায় —
    এই রানেই লেবেল পুনর্গণনা করে ঘন হয়ে যায় (#1860)।
    """
    ranks = {
        int(label[len(RANK_PREFIX):])
        for labels in pr_labels.values()
        for label in labels
        if label.startswith(RANK_PREFIX) and label[len(RANK_PREFIX):].isdigit()
    }
    if not ranks:
        return []
    return [slot for slot in range(1, max(ranks) + 1) if slot not in ranks]


def apply_manual_rank_overrides(
    entries: list[dict[str, Any]],
    pr_labels: dict[tuple[str, int], list[str]],
) -> list[dict[str, Any]]:
    """ম্যানুয়ালি দেওয়া queue:rank-K লেবেল ও Rank-1 মার্জ-পরবর্তী সিকোয়েন্স কম্প্যাকশন অর্ডার রক্ষা করে।"""
    pinned_ranks: dict[int, int] = {}
    for idx, entry in enumerate(entries):
        key = (entry["repo"], entry["pr"])
        ranks = [
            int(lbl[len(RANK_PREFIX):])
            for lbl in pr_labels.get(key, [])
            if lbl.startswith(RANK_PREFIX) and lbl[len(RANK_PREFIX):].isdigit()
        ]
        if ranks:
            pinned_ranks[idx] = min(ranks)

    if not pinned_ranks:
        return entries

    first_is_pinned = 0 in pinned_ranks
    max_pinned_rank = max(pinned_ranks.values())
    max_pinned_idx = max(pinned_ranks.keys())

    def _sort_key(item: tuple[int, dict[str, Any]]) -> tuple[int, int, int, int]:
        idx, _ = item
        if idx in pinned_ranks:
            rank = pinned_ranks[idx]
            moved = 0 if rank != idx + 1 else 1
            return (rank, moved, 0, idx)
        # বাংলা: নতুন খোলা লেবেলহীন PR সবসময় শেষে থাকবে; শুরুতে লেবেলহীন কিউ থাকলে পজিশন বজায় রাখবে।
        rank = idx + 1 if (not first_is_pinned and idx < max_pinned_idx) else max_pinned_rank + 1 + idx
        return (rank, 2, 1, idx)

    return [entry for _, entry in sorted(enumerate(entries), key=_sort_key)]


LIVE_DRAFTS: set[tuple[str, int]] = set()  # বাংলা: সর্বশেষ live PR-লিস্টের draft PR (main() এন্ট্রিতে চিহ্ন দেয়)
# বাংলা (#2294 stall root-cause): সর্বশেষ live PR-এর base branch। base≠main PR-র PR-mode
# CI fail-closed (`not_targeting_main`) — rank-1 হলে গোটা কিউ crown-এ আটকায় (#2294, #2293)।
LIVE_BASES: dict[tuple[str, int], str] = {}


def _collect_open_prs(repo: str) -> tuple[dict[tuple[str, int], list[str]], dict[tuple[str, int], str]]:
    """খোলা PR-এর labels **এবং body** এক gh-কলে সংগ্রহ (#1426)।

    বাংলা: body দরকার cross-repo peer-hash (`cross-repo-sync:pair=<hex>`) শনাক্ত
    করতে — private ও public peer একই কাজের দুই প্রতিরূপ; গ্লোবাল র‍্যাঙ্ক-ক্রমে
    তারা একটিই ইউনিট (নিচে build_label_plan দেখুন)।
    """
    raw = _gh(["api", f"repos/Supremeai-bd/{repo}/pulls?state=open&per_page=100", "--paginate",
               "--jq", ".[] | {number: .number, labels: [.labels[].name], body: (.body // \"\"), draft: .draft, base: .base.ref}"])
    labels: dict[tuple[str, int], list[str]] = {}
    bodies: dict[tuple[str, int], str] = {}
    for line in raw.splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        key = (repo, int(row["number"]))
        labels[key] = [str(label) for label in row.get("labels", [])]
        bodies[key] = str(row.get("body") or "")
        if row.get("base"):
            LIVE_BASES[key] = str(row["base"])
        if row.get("draft"):
            LIVE_DRAFTS.add(key)
    return labels, bodies


def _collect_open_pr_labels(repo: str) -> dict[tuple[str, int], list[str]]:
    # বাংলা: পুরনো একক-রিটার্ন চুক্তি — বিদ্যমান কলারদের জন্য পাতলা wrapper।
    return _collect_open_prs(repo)[0]


_PAIR_MARK_RE = re.compile(r"cross-repo-sync:pair=([0-9a-f]{6,16})")


def _pair_hash(body: str) -> str | None:
    """PR-body থেকে cross-repo pair-hash (যেমন `cross-repo-sync:pair=93e3199e6906`)।"""
    match = _PAIR_MARK_RE.search(body or "")
    return match.group(1) if match else None


def _ensure_label(repo: str, name: str, color: str, dry: bool) -> None:
    if dry:
        print(f"[dry] ensure label {repo}:{name}")
        return
    subprocess.run(  # nosec B603 B607 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
        ["gh", "api", "-X", "POST", f"repos/Supremeai-bd/{repo}/labels",
         "-f", f"name={name}", "-f", f"color={color}"],
        check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # 422 = already exists — নীরব-উপেক্ষা


def _set_labels(repo: str, pr: int, labels: list[str], dry: bool) -> None:
    if dry:
        print(f"[dry] set {repo}#{pr} → {labels}")
        return
    body = json.dumps({"labels": labels})
    # বাংলা (২০২৬-১২-১২, run 49033242961): ৬টি সমান্তরাল PUT-এর একটি ক্ষণিক ব্যর্থতায় (secondary rate limit/5xx)
    # পুরো main-push queue job লাল হলো, অথচ log-এ কারণ শূন্য (stderr DEVNULL)। এখন ৩ বার backoff-সহ চেষ্টা;
    # শেষেও ব্যর্থ হলে gh-এর বার্তাসহ ::error:: আর আগের মতোই raise (অজানা অবস্থা চাপা নয়)।
    for attempt in range(3):
        result = subprocess.run(  # nosec B603 B607 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
            ["gh", "api", "-X", "PUT", f"repos/Supremeai-bd/{repo}/issues/{pr}/labels", "--input", "-"],
            check=False, input=body, text=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=30,
        )
        if result.returncode == 0:
            return
        detail = (result.stderr or "").strip().replace("\n", " ")[-300:]
        # বাংলা (2026-12-21, run 50749537979): token pool স্বাস্থ্য-ভিত্তিকভাবে বেছে দেয়,
        # repo-scope নয় — public mirror-এ "Resource not accessible by integration"
        # (403) = নির্দিষ্ট token-scope সীমা, retry দিয়ে সেরানো যায় না। Main-repo
        # (supremeai) label-write তবু fail-closed; mirror-এর জন্য warning-এ নেমে
        # আসি যাতে rank-visibility চাকতি অক্ষত থাকে আর nightly স্থায়ীভাবে লাল না হয়।
        if repo != "supremeai" and "Resource not accessible" in detail:
            print(
                f"::warning::{repo}#{pr}: queue label লেখা হয়নি — token cross-repo label "
                f"স্কোপে নেই (deterministic 403, retry নিষ্ফল); main-repo visibility অক্ষত",
                file=sys.stderr,
            )
            return
        if attempt < 2:
            time.sleep(2 * (attempt + 1))
    print(f"::error::{repo}#{pr}: queue label লেখা ৩ বার ব্যর্থ — {detail or 'no gh message'}", file=sys.stderr)
    raise subprocess.CalledProcessError(result.returncode, "gh api PUT issues/labels", stderr=detail)


def reconcile_entries(entries: list[dict], live: dict[str, "set[int] | None"]) -> tuple[list[dict], dict]:
    """লাইভ-খোলা PR থেকে কিউ পুনর্গঠন — স্টেল-র‍্যাঙ্ক অসম্ভব।

    gh-ব্যর্থতায় (None) অপরিবর্তিত entries ফেরে (fail-safe)। ফেরত:
    (entries, {dropped, added, reordered})।
    """
    repos = set(KNOWN_REPOS) | {entry["repo"] for entry in entries}
    if any(repo not in live or live[repo] is None for repo in repos):
        return entries, {"dropped": [], "added": [], "reordered": False}
    before = [(entry["repo"], entry["pr"]) for entry in entries]
    kept = [entry for entry in entries if entry["pr"] in live[entry["repo"]]]
    dropped = [f"{repo}#{pr}" for repo, pr in before if pr not in live[repo]]
    existing = {(entry["repo"], entry["pr"]) for entry in kept}
    added: list[str] = []
    for repo in sorted(repos):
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
    # বাংলা: বিদ্যমান তালিকার ক্রমই SSOT; agent-এর manual move কখনো sort করে মুছবে না।
    # নতুন PR-গুলো উপরের loop-এ repo/number-ক্রমে কিউয়ের শেষে যোগ হয়েছে।
    after = [(entry["repo"], entry["pr"]) for entry in kept]
    return kept, {"dropped": dropped, "added": added, "reordered": before != after}


def render_queue_text(text: str, entries: list[dict]) -> str:
    """এন্ট্রি-ব্লক সিরিয়ালাইজ — হেডার/মন্তব্য/পলিসি-লাইন byte-অক্ষত।"""
    import re

    marker = re.search(r"^queue:.*$", text, re.MULTILINE)
    if marker is None:
        raise ValueError("queue marker missing")
    head = text[:marker.start()] + ("queue:\n" if entries else "queue: []\n")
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


def load_live_queue() -> list[dict]:
    """বাংলা: PR-এর পুরনো base নয়, trusted main-এর সর্বশেষ manual order পড়ো।"""
    import yaml

    row = json.loads(_gh(["api", f"repos/Supremeai-bd/supremeai/contents/{QUEUE_PATH}?ref=main"]))
    return yaml.safe_load(base64.b64decode(row["content"]))["queue"] or []


def queue_head(entries: list[dict]) -> dict | None:
    """বাংলা: cross-repo Rank 1 blocked হলেও পরের PR তাকে ডিঙাতে পারবে না।"""
    return entries[0] if entries else None


FAIL_CONCLUSIONS = {"FAILURE", "TIMED_OUT", "ACTION_REQUIRED"}
# বাংলা (#2049): **লেখার** নাম ক্যানন, কিন্তু **পড়ার** নাম আরও বেশি। ফিল্ডে এখনো
# পুরনো `queue:needs-fix` বসে থাকা PR আছে — ওটা hold হিসেবে না পড়লে সে PR-কে
# "সুস্থ" ভেবে parallel CI শুরু হয়ে যেত (নিছক নাম-বদলে আচরণ ভাঙা, ঠিক এটাই ধরা পড়েছে)।
HOLD_LABELS = {*_canonical_labels(
    "hold:needs-fix", "queue:needs-fix", "hold:ci-failed", "hold:merge-conflict", "queue:blocked",
), *RETIRED_STATUS_LABELS, FOLD_CONFLICT_LABEL, NEEDS_OWNER_REVIEW_LABEL}
AUTO_CONFLICT_NOTE_PREFIX = "auto-hold:"
AUTO_CONFLICT_FIX_NOTE = "auto-hold: merge conflict with base branch — resolve conflict to resume auto-merge"
AUTO_CI_FIX_NOTE = "auto-hold: CI failed on the current head — push a fix (or re-run) to re-enter the queue"
AUTO_UNKNOWN_FIX_NOTE = "auto-hold: live PR state unavailable — previous queue:needs-fix kept until it can be re-checked"
# বাংলা: human/owner hold — effective head নির্ণয়ে এগুলো থাকলে PR বাদ। `queue:needs-fix` লেবেল ইচ্ছাকৃতভাবে
# নেই: সেটা system-managed, প্রতি sync-এ live অবস্থা (conflict/CI) থেকে নতুন করে status হিসেবে গণনা হয়;
# fix push-এর পর পুরনো লেবেল থাকলেও PR যেন head হতে পারে।
PARALLEL_CI_EXIT = 3
HEAD_HOLD_LABELS = {"hold:needs-fix", "queue:blocked", FOLD_CONFLICT_LABEL, NEEDS_OWNER_REVIEW_LABEL}
_UNKNOWN_MERGEABLE_RETRIES = 3
_UNKNOWN_MERGEABLE_SLEEP = 2.0

# বাংলা মন্তব্য: tiny_brain_pr_guard.py-এর সুরক্ষিত পাথ SSOT থেকে সরাসরি লোড করা হচ্ছে (ডুপ্লিকেশন শূন্য)।
_ADMIN_PATH_REASON: Any = None


def _load_protected_surface() -> tuple[tuple[str, ...], set[str]]:
    import importlib.util
    from pathlib import Path

    guard_path = Path(__file__).with_name("tiny_brain_pr_guard.py")
    spec = importlib.util.spec_from_file_location("_tiny_brain_pr_guard_ssot", guard_path)
    if spec is None or spec.loader is None:
        return (), set()
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    # বাংলা (#1420): guard workflow-কে diff দেখে বিচার করে; drain diff দেখে না, তাই
    # workflow/action ফাইল drain-এ সবসময় সুরক্ষিত (guard-এর পথেই land করবে)।
    prefixes = tuple(getattr(mod, "PROTECTED_PREFIXES", ())) + tuple(getattr(mod, "WORKFLOW_PREFIXES", ()))
    global _ADMIN_PATH_REASON
    # বাংলা: path-শ্রেণির পুরো SSOT (যেকোনো ফোল্ডারের AGENTS.md, hook-চালিত স্ক্রিপ্ট সহ)।
    _ADMIN_PATH_REASON = getattr(mod, "admin_path_reason", None)
    return prefixes, set(getattr(mod, "PROTECTED_PATHS", ()))


_DRAIN_PROTECTED_PREFIXES, _DRAIN_PROTECTED_PATHS = _load_protected_surface()


def _touches_protected_surface(files: set[str]) -> bool:
    for path in files:
        norm = path.removeprefix("./")
        if norm in _DRAIN_PROTECTED_PATHS or norm.startswith(_DRAIN_PROTECTED_PREFIXES):
            return True
        if _ADMIN_PATH_REASON is not None and _ADMIN_PATH_REASON(norm):
            return True
    return False


def _with_dispatch_jobs(repo: str, pr_num: int, info: dict) -> dict:
    """বাংলা (#2220 ধাপ ৪খ-এর ফাঁক): PR CI এখন dispatch run, যার job rollup-এ আসে না — head-এর সেই run-এর
    job-গুলো rollup-এ জুড়ি (`pr_ci_runs.dispatch_check_rows`)। পড়া না গেলে rollup অপরিবর্তিত (আগের আচরণ)।"""
    sha = str(info.get("headRefOid") or "") if isinstance(info, dict) else ""
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        return info
    try:
        rows = dispatch_check_rows(f"Supremeai-bd/{repo}", int(pr_num), sha,
                                   api=lambda endpoint, **_: json.loads(_gh(["api", endpoint]) or "null"))
    except Exception as exc:  # বাংলা: শুধু দৃশ্যমানতার সংযোজন — ব্যর্থ হলে GitHub-এর rollup-ই থাকে
        print(f"::warning::{repo}#{pr_num}: PR CI dispatch jobs পড়া গেল না ({type(exc).__name__})", file=sys.stderr)
        return info
    return {**info, "statusCheckRollup": [*(info.get("statusCheckRollup") or []), *rows]}


def _pr_live_meta(repo: str, pr_num: int) -> tuple[set[str] | None, str, bool]:
    """Fetch changed file paths, mergeable state, and completed CI failure state for a PR."""
    files: set[str] | None = None
    mergeable = ""
    ci_failed = False
    for attempt in range(max(1, _UNKNOWN_MERGEABLE_RETRIES)):
        try:
            out = subprocess.check_output(  # nosec B603 B607 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
                [
                    "gh", "pr", "view", str(pr_num),
                    "--repo", f"Supremeai-bd/{repo}",
                    "--json", "files,headRefOid,mergeable,statusCheckRollup",
                ],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=30,  # বাংলা: বড় (bundle) PR-এর files json-এ ১৫s প্রায়ই ছাড়িয়ে যেত → অজানা অবস্থা
            )
            data = _with_dispatch_jobs(repo, pr_num, json.loads(out))
            files = {f["path"] for f in (data.get("files") or []) if "path" in f}
            mergeable = str(data.get("mergeable") or "")
            # বাংলা (#2089 deadlock): queue-meta check (rank preflight / PR Verification)
            # কখনোই "কোড লাল" নয় — ওগুলো এই queue-র নিজের সিদ্ধান্তের প্রতিধ্বনি। শুধু
            # আসল কাজের check লাল হলে ci_failed; নাহলে PR নিজেকে হোল্ডে রেখে বৃত্ত তৈরি করত।
            _any_red, ci_failed = ci_failure_state(data.get("statusCheckRollup"))
            if mergeable != "UNKNOWN" or attempt + 1 >= _UNKNOWN_MERGEABLE_RETRIES:
                return files, mergeable, ci_failed
        except Exception as exc:
            # বাংলা: অজানা অবস্থা = (None, "", False); quarantine আগের queue:needs-fix বহাল রাখে।
            print(f"::warning::{repo}#{pr_num}: live PR state পড়া গেল না ({type(exc).__name__})", file=sys.stderr)
            return None, "", False
        if _UNKNOWN_MERGEABLE_SLEEP > 0:
            time.sleep(_UNKNOWN_MERGEABLE_SLEEP)
    return files, mergeable, ci_failed


GUARDIAN_CHECK = "Tier 1: Guardian review & semantic preflight"


def _stale_base_only(repo: str, pr_num: int) -> bool:
    """বাংলা: PR-এর একমাত্র লাল check Guardian আর PR main-এর পেছনে (BEHIND) — অর্থাৎ CI চলাকালীন
    main এগোনোয় `pr_base_changed`। এটা আসল ব্যর্থতা নয়: branch update করলেই CI নতুন base-এ চলে।
    আগে এমন PR `ci_failed` গণ্য হয়ে main-push auto-update থেকে বাদ পড়ত → rank-1 চিরকাল আটকে থাকত।"""
    try:
        data = json.loads(subprocess.check_output(  # nosec B603 B607 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
            ["gh", "pr", "view", str(pr_num), "--repo", f"Supremeai-bd/{repo}",
             "--json", "headRefOid,mergeStateStatus,statusCheckRollup"],
            text=True, stderr=subprocess.DEVNULL, timeout=15,
        ))
        data = _with_dispatch_jobs(repo, pr_num, data)
    except Exception:
        return False  # বাংলা: প্রমাণ না পেলে আগের মতোই failed (fail-closed)
    failed = {
        str(c.get("name") or "")
        for c in gating_checks(data.get("statusCheckRollup"))
        if str(c.get("status") or "") == "COMPLETED"
        and str(c.get("conclusion") or "").upper() in FAIL_CONCLUSIONS
    }
    return data.get("mergeStateStatus") == "BEHIND" and failed == {GUARDIAN_CHECK}


def _pr_files_and_mergeable(repo: str, pr_num: int) -> tuple[set[str] | None, str]:
    """Backward-compatible wrapper returning (files, mergeable)."""
    files, mergeable, _ = _pr_live_meta(repo, pr_num)
    return files, mergeable


def _cached_live_meta(
    repo: str,
    pr_num: int,
    meta_cache: dict[tuple[str, int], tuple[set[str] | None, str, bool]] | None = None,
) -> tuple[set[str] | None, str, bool]:
    key = (repo, int(pr_num))
    if meta_cache is not None and key in meta_cache:
        return meta_cache[key]
    res = _pr_live_meta(repo, int(pr_num))
    if meta_cache is not None:
        meta_cache[key] = res
    return res


def ci_recovery_state(data: dict) -> str:
    """বাংলা: queue re-entry evidence, merge অনুমতি নয়; অজানা/অসম্পূর্ণকে green নয়।"""
    if (
        not isinstance(data, dict)
        or not re.fullmatch(r"[0-9a-fA-F]{40}", str(data.get("headRefOid", "")))
        or data.get("isDraft") is not False
        or data.get("mergeable") != "MERGEABLE"
    ):
        return "unknown"
    checks = data.get("statusCheckRollup")
    # বাংলা: gh rollup-এর এক-page cap ছুঁলে গোপন failed context থাকতে পারে।
    if not isinstance(checks, list) or not checks or len(checks) >= 100:
        return "unknown"
    outcomes: set[str] = set()
    for check in checks:
        outcome = "unknown"
        if isinstance(check, dict) and "status" in check:
            status, conclusion = check.get("status"), check.get("conclusion")
            if status == "COMPLETED":
                if conclusion == "SUCCESS":
                    outcome = "success"
                elif conclusion in {"SKIPPED", "NEUTRAL"}:
                    outcome = "skip"
                elif conclusion in FAIL_CONCLUSIONS:
                    outcome = "failed"
            elif status in {"QUEUED", "IN_PROGRESS", "WAITING", "PENDING", "REQUESTED"}:
                outcome = "pending"
        elif isinstance(check, dict):
            outcome = {"SUCCESS": "success", "PENDING": "pending",
                       "FAILURE": "failed", "ERROR": "failed"}.get(check.get("state"), "unknown")
        outcomes.add(outcome)
    for state in ("failed", "unknown", "pending"):
        if state in outcomes:
            return state
    return "ready" if "success" in outcomes else "unknown"


def _live_ci_recovery_state(repo: str, pr_num: int) -> str:
    """বাংলা: existing bounded gh transport; দ্বিতীয় head read দিয়ে stale recovery ঠেকাই।"""
    try:
        data = json.loads(_gh([
            "pr", "view", str(pr_num), "--repo", f"Supremeai-bd/{repo}",
            "--json", "headRefOid,isDraft,mergeable,statusCheckRollup",
        ]))
        state = ci_recovery_state(_with_dispatch_jobs(repo, pr_num, data))
        if state == "unknown":
            return state
        head = _gh([
            "api", f"repos/Supremeai-bd/{repo}/pulls/{pr_num}", "--jq", ".head.sha",
        ]).strip()
        return state if head == data["headRefOid"] else "unknown"
    except (OSError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"::warning::{repo}#{pr_num}: recovery evidence unavailable ({type(exc).__name__})", file=sys.stderr)
        return "unknown"


def _ci_hold_sticky(repo: str, pr_num: int, labels: set[str]) -> bool:
    """বাংলা (২০২৬-১২-১২): `hold:ci-failed` PR fix ছাড়া rank-এ ফেরে না — True = hold বহাল।

    লেবেলটা সরে কেবল (১) author-এর fix push-এ (synchronize triage, `pr_ci_dispatch.py`; base-sync merge নয়),
    (২) recovery run পাস করলে, বা (৩) এই head-এ সবুজ PR CI-র প্রমাণে (`green_pr_ci`, যেমন re-run)। live rollup-এ
    লাল check না থাকা প্রমাণ নয় — bot update-branch-এর নতুন head-এ CI-ই চলেনি। প্রমাণ পড়া না গেলে hold বহাল
    (fail-closed; author push-এ triage তবুও লেবেল সরায়, তাই আটকে থাকে না)।"""
    if STATUS_LABELS["ci-failed"] not in labels:
        return False
    try:
        head = _gh(["api", f"repos/Supremeai-bd/{repo}/pulls/{pr_num}", "--jq", ".head.sha"]).strip()
        green = re.fullmatch(r"[0-9a-f]{40}", head) is not None and green_pr_ci(
            f"Supremeai-bd/{repo}", int(pr_num), head,
            api=lambda endpoint, **_: json.loads(_gh(["api", endpoint]) or "null"))
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"::warning::{repo}#{pr_num}: CI evidence unavailable ({type(exc).__name__}) — hold:ci-failed stays",
              file=sys.stderr)
        return True
    if not green:
        print(f"::notice::{repo}#{pr_num} stays hold:ci-failed — no fix push and no green PR CI on the current head.",
              file=sys.stderr)
    return not green


def quarantine_conflicting_entries(
    entries: list[dict[str, Any]],
    meta_cache: dict[tuple[str, int], tuple[set[str] | None, str, bool]] | None = None,
    pr_labels: dict[tuple[str, int], list[str]] | None = None,
) -> dict[str, list[str]]:
    """বাংলা মন্তব্য: কনফ্লিক্ট থাকা যেকোনো PR-কে স্বয়ংক্রিয়ভাবে status='needs-fix' (queue:needs-fix hold)
    করে হোল্ডে পাঠায়, এবং কনফ্লিক্ট সমাধান হয়ে MERGEABLE হলে স্বয়ংক্রিয় হোল্ড খুলে status='open' করে।
    ম্যানুয়াল fix_note (যেটি auto-hold: দিয়ে শুরু নয়) কখনোই মোছা হয় না।
    """
    # বাংলা — label-flapping fix (#1513 প্রমাণ, ২০২৬-১২-০৩): live state পড়া না গেলে (gh timeout/API
    # ত্রুটি) লাল-CI PR "সুস্থ" গণ্য হয়ে rank পেত (20:04 rank-1, 20:07 rank-2), পরের সফল পড়ায় আবার
    # needs-fix — ওলটপালট। এখন অজানা অবস্থায় বর্তমান queue:needs-fix থাকলে hold বহাল (প্রমাণ ছাড়া মুক্তি নয়)।
    quarantined: list[str] = []
    released: list[str] = []
    for entry in entries:
        st = entry.get("status", "open")
        if st == "blocked":
            continue
        repo = str(entry["repo"])
        pr_num = int(entry["pr"])
        files, mergeable, ci_failed = _cached_live_meta(repo, pr_num, meta_cache)
        note = str(entry.get("fix_note") or "")
        managed = note in {AUTO_CONFLICT_FIX_NOTE, AUTO_CI_FIX_NOTE, AUTO_UNKNOWN_FIX_NOTE}
        if files is None and not mergeable:
            existing_labels = set((pr_labels or {}).get((repo, pr_num), ()))
            # বাংলা (#2049): retired `queue:needs-fix` এখনো ইনপুট — ওটা থাকলে PR needs-fix-ই।
            if st == "open" and (STATUS_LABELS["needs-fix"] in existing_labels or "queue:needs-fix" in existing_labels or STATUS_LABELS["ci-failed"] in existing_labels or STATUS_LABELS["merge-conflict"] in existing_labels):
                entry["status"] = "needs-fix"
                entry["fix_note"] = AUTO_UNKNOWN_FIX_NOTE
            continue
        if mergeable == "CONFLICTING":
            if st == "open" or (managed and note != AUTO_CONFLICT_FIX_NOTE):
                entry["status"] = "needs-fix"
                entry["fix_note"] = AUTO_CONFLICT_FIX_NOTE
                quarantined.append(f"{repo}#{pr_num}")
        elif ci_failed and not _stale_base_only(repo, pr_num):
            # বাংলা: লাল CI-এর PR queue-এর বাইরে (needs-fix) — নইলে rank-1 লেবেল তার উপর আটকে
            # থেকে পরের সুস্থ PR-এর full CI/auto-update চিরকাল আটকে রাখে। stale-base (শুধু Guardian
            # `pr_base_changed`) ব্যর্থতা নয় — update করলেই সারে।
            if st == "open" or (managed and note != AUTO_CI_FIX_NOTE):
                entry["status"] = "needs-fix"
                entry["fix_note"] = AUTO_CI_FIX_NOTE
                quarantined.append(f"{repo}#{pr_num}")
        elif st == "open" and _ci_hold_sticky(repo, pr_num, set((pr_labels or {}).get((repo, pr_num), ()))):
            # বাংলা: fix ছাড়া (bot update-branch-এর নতুন head) hold:ci-failed থেকে rank-এ ফেরা নয়।
            entry["status"] = "needs-fix"
            entry["fix_note"] = AUTO_CI_FIX_NOTE
        elif mergeable == "MERGEABLE" and st == "needs-fix":
            note = str(entry.get("fix_note") or "")
            # বাংলা (PR অটোমেশন ধাপ ১/২ — flapping fix): MERGEABLE হলেই release দিয়ে দিলে
            # CI-red PR মুক্ত হয়ে rank পেয়ে আবার ci_failed-এ quarantine হয় → ওলটপালট।
            # শুধু conflict hold মুক্ত করব — CI-fail hold প্রমাণ (statusCheckRollup) না থাকা পর্যন্ত বহাল।
            if note == AUTO_CONFLICT_FIX_NOTE and not ci_failed:
                entry["status"] = "open"
                entry.pop("fix_note", None)
                released.append(f"{repo}#{pr_num}")
            elif note in {AUTO_CI_FIX_NOTE, AUTO_UNKNOWN_FIX_NOTE}:
                recovery = _live_ci_recovery_state(repo, pr_num)
                if recovery == "ready" and not _ci_hold_sticky(repo, pr_num, set((pr_labels or {}).get((repo, pr_num), ()))):
                    entry["status"] = "open"
                    entry.pop("fix_note", None)
                    released.append(f"{repo}#{pr_num}")
                else:
                    entry["fix_note"] = AUTO_CI_FIX_NOTE if recovery in {"pending", "failed", "ready"} else AUTO_UNKNOWN_FIX_NOTE
    return {"quarantined": quarantined, "released": released}


def _queue_heads(
    entries: list[dict[str, Any]],
    repo: str,
    pr_labels: dict[tuple[str, int], list[str]] | None,
    meta_cache: dict[tuple[str, int], tuple[set[str] | None, str, bool]] | None,
    limit: int,
) -> tuple[list[dict[str, Any]], bool]:
    """বাংলা: queue-ক্রমে প্রথম `limit`টি সুস্থ এন্ট্রি (open, hold/conflict/লাল-CI-মুক্ত) + `blocked` পেরোনো হলো কি না।"""
    heads: list[dict[str, Any]] = []
    for entry in entries:
        st = entry.get("status", "open")
        if st == "blocked":
            return heads, True
        if st != "open" or entry["repo"] != repo or entry.get("draft"):
            continue
        key = (entry["repo"], int(entry["pr"]))
        if _non_main_base(key, entry):
            continue  # বাংলা: base≠main PR full CI/দখল দুটোই নয় — fail-closed dispatch বন্ধ (#2294)।
        if set((pr_labels or {}).get(key, ())) & HEAD_HOLD_LABELS:
            continue
        _, mergeable, ci_failed = _cached_live_meta(key[0], key[1], meta_cache)
        if ci_failed and _stale_base_only(key[0], key[1]):
            ci_failed = False
        if mergeable == "CONFLICTING" or ci_failed:
            continue
        heads.append(entry)
        if len(heads) >= limit:
            break
    return heads, False


def rank2_head(
    entries: list[dict[str, Any]],
    repo: str,
    pr_labels: dict[tuple[str, int], list[str]] | None = None,
    meta_cache: dict[tuple[str, int], tuple[set[str] | None, str, bool]] | None = None,
) -> dict[str, Any] | None:
    """বাংলা (#2220 ধাপ ৩): সুস্থ Rank-1-এর ঠিক পরের সুস্থ PR — একমাত্র যে আগেভাগে full CI পায়।"""
    heads, blocked = _queue_heads(entries, repo, pr_labels, meta_cache, 2)
    return heads[1] if not blocked and len(heads) == 2 else None


def effective_head(
    entries: list[dict[str, Any]],
    repo: str,
    pr_labels: dict[tuple[str, int], list[str]] | None = None,
    meta_cache: dict[tuple[str, int], tuple[set[str] | None, str, bool]] | None = None,
) -> dict[str, Any] | None:
    """বাংলা: এই repo-র আসল Rank-1 — একমাত্র PR যে full CI পায়।

    queue-ক্রমে প্রথম এন্ট্রি যা open, human/owner hold-মুক্ত, conflict-মুক্ত ও লাল-CI-মুক্ত
    (stale-base Guardian লাল বাদে)। অন্য repo-র এন্ট্রি এড়িয়ে যায়; কোথাও `blocked` থাকলে গোটা
    queue থামে (None)। live meta না পেলে এন্ট্রি বাদ নয় (শুধু ইতিবাচক প্রমাণে বাদ) — ফলে অজানা
    অবস্থায় head পিছলে নিচের PR-এ যায় না।
    """
    heads, blocked = _queue_heads(entries, repo, pr_labels, meta_cache, 1)
    if blocked:
        return None
    if heads:
        return heads[0]
    # বাংলা (GAP-11 fix): YAML-এ এন্ট্রি নেই কিন্তু PR-টিতে queue:rank-1 লাবেল আছে →
    # YAML স্টেল হলে এই fallback প্রাথমিক Rank-1 ফেরত দেয়, পুরো queue হাঁটা থামে না।
    if pr_labels:
        for (r, n), labels in pr_labels.items():
            if r != repo or "queue:rank-1" not in labels or (r, n) in LIVE_DRAFTS:
                continue
            if set(labels) & HEAD_HOLD_LABELS:
                continue
            _, mergeable, ci_failed = _cached_live_meta(r, n, meta_cache)
            if mergeable == "CONFLICTING" or ci_failed:
                continue
            return {"repo": r, "pr": n, "rank": 1, "status": "open"}
    return None


def parallel_ci_allowed(
    entries: list[dict[str, Any]],
    repo: str,
    pr_num: int,
    pr_labels: dict[tuple[str, int], list[str]] | None = None,
    meta_cache: dict[tuple[str, int], tuple[set[str] | None, str, bool]] | None = None,
) -> bool:
    """বাংলা (#2046 → #2220 ধাপ ৩): শুধু Rank-2 (সুস্থ Rank-1-এর পরের সুস্থ PR) আগেভাগে full CI পায়; merge শুধু Rank 1-এ।

    আগে সব সুস্থ PR পেত — main সরলেই সেগুলো আবার চলত (অপচয়)। Rank-1 merge হলে Rank-2-এর branch update →
    `base_refresh_reuse.decide()` disjoint দেখলে Heavy/CodeQL-এর প্রমাণ বহাল, শুধু সস্তা gate, তারপর landing।

    open, draft নয়, কোনো hold/needs-fix লেবেল নেই, conflict নেই, current head-এ আসল লাল CI নেই;
    queue `blocked` হলে কেউ নয়। অজানা mergeable (GitHub এখনো হিসাব করছে) বাধা নয় — CI-ই ধরবে।
    """
    if any(entry.get("status", "open") == "blocked" for entry in entries):
        return False
    entry = next((e for e in entries if e["repo"] == repo and int(e["pr"]) == pr_num), None)
    if not entry or entry.get("status", "open") != "open" or entry.get("draft"):
        return False
    if set((pr_labels or {}).get((repo, pr_num), ())) & HOLD_LABELS:
        return False
    nxt = rank2_head(entries, repo, pr_labels, meta_cache)
    return bool(nxt) and int(nxt["pr"]) == pr_num


def _disjoint_parallel_allowed(
    entries: list[dict[str, Any]],
    repo: str,
    pr_num: int,
    pr_labels: dict[tuple[str, int], list[str]] | None = None,
    meta_cache: dict[tuple[str, int], tuple[set[str] | None, str, bool]] | None = None,
) -> tuple[bool, str]:
    """Allow Rank 2+ PRs to proceed continuously even when Rank 1 is held/needs-fix/conflicting."""
    # বাংলা মন্তব্য: কেবল status=='blocked' সম্পূর্ণ কিউ থামায়; needs-fix (হোল্ড) থাকা PR নিজে থামবে কিন্তু অন্য সুস্থ PR চলবে।
    if pr_labels and (set(pr_labels.get((repo, pr_num), ())) & {"hold:needs-fix", "queue:blocked"}):
        return False, ""
    target_files, mergeable, target_failed = _cached_live_meta(repo, pr_num, meta_cache)
    if target_files is None or mergeable != "MERGEABLE" or target_failed:
        return False, ""
    for entry in entries:
        st = entry.get("status", "open")
        if st == "blocked":
            return False, ""
        if entry["repo"] == repo and entry["pr"] == pr_num:
            return st == "open", (f"PR {repo}#{pr_num}: Disjoint/non-blocking parallel lane — অনুমোদিত" if st == "open" else "")
        # বাংলা: needs-fix (হোল্ড) বা অন্য রিপোর এন্ট্রি কখনোই নিচের সুস্থ PR-কে ব্লক করবে না।
        if st != "open" or entry["repo"] != repo:
            continue
        if pr_labels and (set(pr_labels.get((entry["repo"], int(entry["pr"])), ())) & HOLD_LABELS):
            continue
        higher_files, higher_mergeable, higher_failed = _cached_live_meta(entry["repo"], int(entry["pr"]), meta_cache)
        # বাংলা: কনফ্লিক্ট বা CI-ফেইল থাকা উচ্চ-র‍্যাঙ্কের PR যেন পুরো কিউ ফ্রিজ না করে
        if higher_mergeable == "CONFLICTING" or higher_failed:
            continue
        if higher_files is None or (target_files & higher_files):
            return False, ""
    return False, ""


def _follower_evidence_current(repo: str, pr_num: int, sha: str) -> tuple[bool, str]:
    """বাংলা (#2094 F): strict protection নেই — CLEAN মানে up-to-date নয়। follower-এর সবুজ প্রমাণ এখনকার main-এর
    বিপরীতে বৈধ কিনা base_refresh_reuse-এর একই `classify()` নিয়মে; অপ্রমাণিত = drain নয় (Rank-1 landing পথ)।"""
    from base_refresh_reuse import evidence_current

    def api(endpoint: str) -> Any:
        return json.loads(_gh(["api", endpoint], attempts=3))

    full = f"Supremeai-bd/{repo}"
    try:
        main_sha = str(api(f"repos/{full}/git/ref/heads/main")["object"]["sha"])
    except Exception as exc:  # noqa: BLE001 - main অজানা = প্রমাণ নেই
        return False, f"main_unknown:{type(exc).__name__}"
    verdict = evidence_current(full, pr_num, sha, main_sha, api=api)
    return bool(verdict.get("current")), str(verdict.get("reason") or "")


def drain_follower_prs(
    entries: list[dict[str, Any]],
    repo: str,
    pr_labels: dict[tuple[str, int], list[str]] | None = None,
    *,
    current_pr: int | None = None,
    dry: bool = False,
    meta_cache: dict[tuple[str, int], tuple[set[str] | None, str, bool]] | None = None,
) -> dict[str, list[int]]:
    """বাংলা মন্তব্য: অতিরিক্ত পাইপলাইন ছাড়াই চলমান PR পাইপলাইন ও main সিঙ্কের সময় Rank 1 বাদে
    বাকি সুস্থ ও ভেরিফায়েড PR-গুলোকে (Rank 2+) স্বয়ংক্রিয়ভাবে মার্জ করার চেষ্টা করে — branch update নয়।
    ফলে মার্জযোগ্য PR সাথে সাথে কমে যায় এবং কনফ্লিক্টেড PR হোল্ডেই থাকে।
    """
    merged: list[int] = []
    updated: list[int] = []
    for idx, entry in enumerate(entries):
        if idx == 0:
            continue  # Rank 1 বাদ দিয়ে বাকি খোলা PR প্রসেস করা হচ্ছে
        if entry["repo"] != repo or entry.get("status", "open") != "open":
            continue
        pr_num = int(entry["pr"])
        if current_pr is not None and pr_num == current_pr:
            continue
        existing_lbls = set((pr_labels or {}).get((repo, pr_num), ()))
        if existing_lbls & HOLD_LABELS:
            continue
        ok, _ = _disjoint_parallel_allowed(entries, repo, pr_num, pr_labels=pr_labels, meta_cache=meta_cache)
        if not ok:
            continue
        try:
            raw = subprocess.check_output(  # nosec B603 B607 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
                [
                    "gh", "pr", "view", str(pr_num),
                    "--repo", f"Supremeai-bd/{repo}",
                    "--json", "headRefOid,isDraft,mergeable,mergeStateStatus,files,statusCheckRollup,title",
                ],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=15,
            )
            info = _with_dispatch_jobs(repo, pr_num, json.loads(raw))
        except Exception as exc:
            print(f"::warning::Follower drain যাচাই ব্যর্থ ({repo}#{pr_num}: {exc})", file=sys.stderr)
            continue
        if info.get("isDraft") or info.get("mergeable") != "MERGEABLE":
            continue
        files = {f["path"] for f in (info.get("files") or []) if isinstance(f, dict) and "path" in f}
        if _touches_protected_surface(files):
            continue
        sha = str(info.get("headRefOid") or "")
        merge_state = str(info.get("mergeStateStatus") or "")
        checks = gating_checks(info.get("statusCheckRollup"))
        has_in_progress = any(str(c.get("status") or "") != "COMPLETED" for c in checks)
        has_failure = any(
            str(c.get("status") or "") == "COMPLETED"
            and str(c.get("conclusion") or "").upper() in FAIL_CONCLUSIONS
            for c in checks
        )
        if has_failure:
            continue
        verified_ok = any(
            c.get("name") == "PR Verification"
            and str(c.get("status") or "") == "COMPLETED"
            and str(c.get("conclusion") or "").upper() == "SUCCESS"
            for c in checks
        )
        if merge_state == "CLEAN" and sha and checks and not has_in_progress and verified_ok:
            current, why = _follower_evidence_current(repo, pr_num, sha)
            if not current:
                print(f"::notice::Follower auto-drain: {repo}#{pr_num} সবুজ প্রমাণ এখনকার main-এ অপ্রমাণিত ({why}) — "
                      "drain নয়; নিজের Rank-1 landing পথে যাবে।")
                continue
            if dry:
                merged.append(pr_num)
                continue
            rc = subprocess.call(  # nosec B603 B607 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
                [
                    "gh", "pr", "merge", str(pr_num),
                    "--repo", f"Supremeai-bd/{repo}",
                    "--squash", "--delete-branch",
                    "--match-head-commit", sha,
                    *_squash_subject_args(info.get("title"), pr_num),  # বাংলা: `[AI MERGE 87%]` main-এ নয় (#2133)
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=25,
            )
            if rc == 0:
                merged.append(pr_num)
                print(f"::notice::Follower auto-drain: PR {repo}#{pr_num} স্বয়ংক্রিয়ভাবে squash-merge সম্পন্ন।")
        # বাংলা (মালিকের নিয়ম, ২০২৬-১২-০৩): BEHIND follower-এর branch update এখানে নয় — শুধু Rank-1
        # update হয় (main-push auto-update / queue-advance); বাকিরা নিজের পালায়। `updated` সামঞ্জস্যের জন্য খালি।
    return {"merged": merged, "updated": updated}


def wake_waiting_eligible_prs(
    entries: list[dict[str, Any]],
    repo: str,
    dry: bool = False,
    pr_labels: dict[tuple[str, int], list[str]] | None = None,
    update_behind: bool = True,
) -> list[int]:
    """বাংলা: rank-1-only full CI — নতুন head শুধু হালকা (WAITING) run পেয়েছিল; এখন তাকে জাগাও।

    head BEHIND হলে REST update-branch (PAT push → নতুন synchronize → নতুন base-এ full CI), নইলে
    head SHA-র সর্বশেষ PR CI run (`pr_ci_runs`: `PR CI #` dispatch বা পুরনো pull_request run) পুরো rerun (live
    queue-check এবার eligible দেবে); run-ই না থাকলে PR-mode dispatch। head-এর কোনো
    check চলমান থাকলে বা আগেই full CI পেয়ে থাকলে কিছু নয় (idempotent)। read-only token-এ (PR context)
    দুটোই নীরবে ব্যর্থ হয় — তাই trusted PAT job (queue-advance / main-push auto-update / nightly) চালায়।
    """
    head = effective_head(entries, repo, pr_labels)
    if not head:
        return []
    pr_num = int(head["pr"])
    try:
        raw = subprocess.check_output(  # nosec B603 B607 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
            ["gh", "pr", "view", str(pr_num), "--repo", f"Supremeai-bd/{repo}",
             "--json", "headRefOid,isDraft,mergeStateStatus,statusCheckRollup"],
            text=True, stderr=subprocess.DEVNULL, timeout=15,
        )
        info = _with_dispatch_jobs(repo, pr_num, json.loads(raw))
        sha = str(info.get("headRefOid") or "")
        checks = [c for c in (info.get("statusCheckRollup") or []) if isinstance(c, dict)]
        if info.get("isDraft") or not sha:
            return []
        if any(str(c.get("status") or "") != "COMPLETED" for c in checks):
            return []
        was_held = any(
            c.get("name") == "PR Verification" and str(c.get("conclusion") or "").upper() == "SKIPPED"
            for c in checks
        )
        missing_ci = not any(c.get("name") == "PR Verification" for c in checks)
        behind = info.get("mergeStateStatus") == "BEHIND"
        # বাংলা (#2046): parallel CI-তে সবুজ, শুধু Rank 1-এর অপেক্ষায় — পুরো CI নয়, শুধু landing gate rerun।
        if not behind and rerun_held_landing(repo, pr_num, checks, dry):
            return [pr_num]
        # বাংলা: BEHIND head-কে সবসময় update; CLEAN হলে WAITING pull_request run-কে rerun (dispatch নয়)।
        if not (was_held or behind or missing_ci):
            return []
        if behind and not update_behind:
            return []  # বাংলা: main-push-এ BEHIND Rank-1 update করে পরের "Update only selected Rank-1" step
        if behind:
            if not dry:
                subprocess.check_call(  # nosec B603 B607 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
                    ["gh", "api", "-X", "PUT", f"repos/Supremeai-bd/{repo}/pulls/{pr_num}/update-branch",
                     "-f", f"expected_head_sha={sha}"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20,
                )
                # বাংলা (#2236 শিক্ষা): bot push-এ synchronize CI আসে না (action_required) — নতুন head-এ নিজেই dispatch।
                # তবে এই follow-up best-effort: update-branch ইতিমধ্যে সফল — dispatch ব্যর্থ হলে wake বাতিল নয়,
                # পরের wake-এ আবার চেষ্টা হবে (outer except-এ পড়ে [] ফেরত গেলে সফল wake ভুলভাবে হারায়)।
                try:
                    after = dispatch_after_update(f"Supremeai-bd/{repo}", pr_num, sha, api=_owner_api(), sleep=time.sleep)
                    print(f"::notice::Auto-wake: Rank-1 PR {repo}#{pr_num} update-এর পর CI: {after}")
                except Exception as exc:  # noqa: BLE001 — best-effort follow-up, wake ইতিমধ্যে সফল
                    print(f"::warning::Auto-wake: Rank-1 PR {repo}#{pr_num} update-পরবর্তী dispatch ব্যর্থ ({type(exc).__name__}); পরের wake-এ আবার চেষ্টা।", file=sys.stderr)
            print(f"::notice::Auto-wake: Rank-1 PR {repo}#{pr_num} main-এর সাথে update — নতুন base-এ full CI চলবে।")
            return [pr_num]
        # বাংলা (#2220 ধাপ ৪খ): PR CI = PR-mode dispatch run (`PR CI #<n>`) বা পুরনো pull_request run — একই সংজ্ঞা
        # (`pr_ci_runs`)। head-এ run-ই না থাকলে (non-Rank-1 আর WAITING run পায় না) এখন সরাসরি dispatch।
        runs = pr_runs(json.loads(_gh(["api", runs_path(f"Supremeai-bd/{repo}", head_sha=sha)])), pr_num, sha)
        run_id = runs[0].get("id") if runs else None
        if not run_id:
            action = dispatch_pr_ci(f"Supremeai-bd/{repo}", pr_num, api=_owner_api(), expected_head=sha, dry=dry)
            print(f"::notice::Auto-wake: Rank-1 PR {repo}#{pr_num} head-এ CI run নেই — {action}।")
            return [pr_num] if action in {"dispatched", "dry:dispatch"} else []
        try:
            if not dry:
                subprocess.check_call(  # nosec B603 B607 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
                    ["gh", "run", "rerun", str(run_id), "--repo", f"Supremeai-bd/{repo}"],
                    stdout=subprocess.DEVNULL, timeout=20,
                )
        except subprocess.CalledProcessError as exc:
            print(f"::warning::Auto-wake: run {run_id} rerun ব্যর্থ ({exc}); পরের wake-এ আবার চেষ্টা।", file=sys.stderr)
            return []
        print(f"::notice::Auto-wake: Rank-1 PR {repo}#{pr_num} (run {run_id}) WAITING থেকে full CI-তে।")
        return [pr_num]
    except Exception as exc:
        print(f"::warning::Auto-wake: PR {repo}#{pr_num} যাচাই/রিরান ব্যর্থ ({type(exc).__name__}: {exc})", file=sys.stderr)
        return []


def build_flight_deck(entries: list[dict[str, Any]], candidate_files: set[str]) -> list[dict[str, Any]]:
    """বাংলা: এজেন্ট কাজ শুরুর আগে ইন-ফ্লাইট সব খোলা PR, তাদের স্বাস্থ্য ও ফাইল-ওভারল্যাপ দেখার রাডার।"""
    deck: list[dict[str, Any]] = []
    for rank, entry in enumerate(entries, start=1):
        files, mergeable, ci_failed = _pr_live_meta(entry["repo"], entry["pr"])
        overlap = sorted((files or set()) & candidate_files) if candidate_files else []
        deck.append({
            "rank": rank,
            "repo": entry["repo"],
            "pr": entry["pr"],
            "status": entry.get("status", "open"),
            "mergeable": mergeable or "UNKNOWN",
            "ci_failed": ci_failed,
            "file_count": len(files or ()),
            "overlapping_files": overlap,
        })
    return deck


def auto_approve_action_required(repo: str = "Supremeai-bd/supremeai") -> int:
    """(#1411) খোলা PR-গুলোর `action_required` workflow run স্বয়ংক্রিয়ভাবে 'Approve and run'।

    বাংলা: first-time workflow-চালনায় ম্যানুয়াল অনুমোদনের অপেক্ষায় PR আটকে থাকত — এই ধাপ
    head_sha দিয়ে প্রতিটি খোলা PR-এর runs তালিকা করে `conclusion == "action_required"` হলে
    Approve API ডাকে (বিদ্যমান `_gh`/workflow GH_TOKEN পথ — নতুন secret surface নয়)।

    Non-fatal চুক্তি: gh/নেটওয়ার্ক/API ব্যর্থতা লগ হয়, sync থামে না ('never stall')।
    ফেরত: সফলভাবে অনুমোদিত run-সংখ্যা।
    """
    approved = 0
    try:
        prs = json.loads(_gh(["api", f"repos/{repo}/pulls?state=open&per_page=100"]))
    except (subprocess.SubprocessError, ValueError, OSError) as exc:
        print(f"auto-approve: PR list unavailable, skipping ({exc.__class__.__name__})")
        return 0
    for pr in prs:
        num, sha = pr.get("number"), (pr.get("head") or {}).get("sha")
        if not num or not sha:
            continue
        try:
            payload = json.loads(_gh([
                "api", f"repos/{repo}/actions/runs?head_sha={sha}&per_page=100",
            ]))
            runs = payload.get("workflow_runs") or []
        except (subprocess.SubprocessError, ValueError, OSError) as exc:
            print(f"auto-approve: runs list failed for PR #{num} ({exc.__class__.__name__})")
            continue
        for run in runs:
            if run.get("conclusion") != "action_required":
                continue
            run_id = run.get("id")
            try:
                _gh(["api", "-X", "POST", f"repos/{repo}/actions/runs/{run_id}/approve"])
                approved += 1
                print(f"auto-approve: run {run_id} approved (PR #{num})")
            except subprocess.SubprocessError as exc:
                print(f"auto-approve: approve failed for run {run_id} (PR #{num}): {exc}")
    return approved


def _retry_reason(target: str, sha: str, base: str) -> tuple[bool, str]:
    try:
        from .failed_pr_retry import retry_reason
    except ImportError:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from failed_pr_retry import retry_reason  # type: ignore[no-redef]
    return retry_reason(target, sha, base, api=lambda path: json.loads(_gh(["api", path]) or "null"))


def recover_stale_ci(repo: str, dry: bool = False) -> int:
    """বাংলা: failed PR-কে main দিই, green/approval নয়; unknown ও manual hold অপরিবর্তিত।"""
    target = f"Supremeai-bd/{repo}"
    candidates = _gh(["api", f"repos/{target}/issues?state=open&labels=hold:ci-failed&per_page=100"])
    # বাংলা: PR payload-এর base.sha পুরোনো merge-base হতে পারে; live main ref-ই SSOT।
    base = _gh(["api", f"repos/{target}/git/ref/heads/main", "--jq", ".object.sha"]).strip()
    if not re.fullmatch(r"[0-9a-f]{40}", base):
        raise ValueError("main ref unavailable")
    failures = 0
    for row in json.loads(candidates):
        if "pull_request" not in row:
            continue
        number = int(row["number"])
        try:
            pr = json.loads(_gh(["api", f"repos/{target}/pulls/{number}"]))
            labels = {label["name"] for label in pr["labels"]}
            sha = pr["head"]["sha"]
            if (
                pr.get("state") != "open" or pr.get("draft") is not False
                or pr.get("mergeable") is not True
                or pr["base"]["ref"] != "main"
                or pr["head"]["repo"]["full_name"] != target
                or "hold:ci-failed" not in labels
                or labels & HEAD_HOLD_LABELS
                or any(label.startswith("hold:") and label != "hold:ci-failed" for label in labels)
                or not re.fullmatch(r"[0-9a-f]{40}", sha)
            ):
                continue
            comparison = json.loads(_gh(["api", f"repos/{target}/compare/{sha}...{base}"]))
            if not isinstance(comparison.get("ahead_by"), int) or comparison["ahead_by"] <= 0:
                continue
            # বাংলা (owner, ২০২৬-১২-১১): main এগোলেই নয় — Δmain ফল বদলাতে পারে এমন হলে তবেই (failed_pr_retry.py)।
            retry, why = _retry_reason(target, sha, base)
            if not retry:
                print(f"::notice::{repo}#{number} stays hold:ci-failed — no relevant main change ({why}); no rerun.")
                continue
            # বাংলা: compare চলাকালে revision/hold বদলালে write নয়; API-ও expected head মেলায়।
            fresh = json.loads(_gh(["api", f"repos/{target}/pulls/{number}"]))
            if fresh != pr:
                continue
            if dry:
                print(f"[dry] stale CI recovery: {repo}#{number}")
                continue
            _gh(["api", "--method", "PUT", f"repos/{target}/pulls/{number}/update-branch",
                 "-f", f"expected_head_sha={sha}"])
            print(f"::notice::Stale CI recovery updated {repo}#{number}; current-head CI still required.")
        except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError):
            failures += 1
            print(f"::warning::Stale CI recovery unavailable for {repo}#{number}; no rerun or hold removal.", file=sys.stderr)
    return 1 if failures else 0


#: বাংলা (#2075/C1): synchronize-event-এ যে চারটি পুরনো hold সরে (ধাপ ১ থেকে আবার শুরু)।
PUSH_HOLD_LABELS = ("queue:needs-fix", "hold:ci-failed", "hold:merge-conflict", "hold:fold-conflict")


#: বাংলা (২০২৬-১২-১২): base-sync push (update-branch) শুধু এই দুই axis পুনর্যাচাই পায় — কোড বদলায়নি।
CONFLICT_HOLD_LABELS = ("hold:merge-conflict", "hold:fold-conflict")


def clear_push_holds(pr: int, repo: str, conflict_only: bool = False) -> int:
    """বাংলা: চারটি push-hold axis-এর সব variant মুছা — best-effort, কখনোই fail নয় (আগের `|| true` সমতুল্য)।

    `conflict_only` = base-sync push: শুধু conflict axis; `hold:ci-failed`/needs-fix fix ছাড়া সরে না।"""
    repo_full = repo if repo.startswith("Supremeai-bd/") else f"Supremeai-bd/{repo}"
    removed: list[str] = []
    for name in (CONFLICT_HOLD_LABELS if conflict_only else PUSH_HOLD_LABELS):
        try:
            removed.extend(_remove_all_variants(repo_full, pr, name))
        except Exception as exc:  # বাংলা: একটির API ত্রুটি বাকিদের থামাবে না; exit-0 চুক্তি
            print(f"warning: clear-push-holds #{pr} {name}: {exc}", file=sys.stderr)
    print(f"clear-push-holds #{pr}: {sorted(set(removed)) or 'nothing to remove'}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recover-stale-ci", action="store_true")
    parser.add_argument("--auto-approve-action-required", action="store_true",
                        help="(#1411) খোলা PR-গুলোর action_required workflow run auto-approve — non-fatal")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-reconcile", action="store_true")
    parser.add_argument("--live-queue", action="store_true")
    parser.add_argument("--check-pr", type=int)
    parser.add_argument("--repo", default="supremeai")
    parser.add_argument("--labels-repo", choices=KNOWN_REPOS)
    parser.add_argument("--no-labels", action="store_true")
    parser.add_argument("--next-pr", action="store_true")
    parser.add_argument("--wake-waiting", action="store_true")
    parser.add_argument("--flight-deck", action="store_true")
    parser.add_argument("--files", nargs="*", default=[])
    parser.add_argument("--no-follower-drain", action="store_true",
                        help="শুধু queue sync/consolidation; lower-rank merge/update side-effect নয়")
    parser.add_argument("--consolidate", action="store_true",
                        help="Rank 3+ PR → Rank-2 ব্রাঞ্চে auto-consolidate (ops/ci/pr_queue_consolidation.py)")
    # বাংলা (#1468): PR preflight আগে একই live queue দুবার লোড করত (sync/drain + --check-pr)।
    # এই flag-এ এক call-এই verdict + label sync + follower drain/wake। exit code চুক্তি:
    # 0 = eligible, 1 = WAITING (verified নয়), 2 = evidence/label লেখা ব্যর্থ (step fail-closed)।
    # বাংলা (#2046): 3 = parallel CI (full CI চলে, merge Rank 1-এর landing gate-এ অপেক্ষা করে)।
    parser.add_argument("--parallel-ci", action="store_true",
                        help="Rank-1 নয় এমন সুস্থ PR-কে exit 3 (full CI, merge Rank 1-এ)")
    parser.add_argument("--sync-after-check", action="store_true",
                        help="--check-pr verdict-এর পর পূর্ণ sync/drain; evidence ব্যর্থ হলে exit 2")
    # বাংলা (#2075/C1): fix-push hold-মুছার একমাত্র পথ — আগে unified-pipeline.yml-এ inline
    # `gh pr edit --remove-label` ছিল (এক স্টেটে দুই লেখক)। চারটি নাম SSOT-এর axis: প্রতিটির
    # ক্যানন + retired variant একসাথে সরে (`queue:needs-fix` retired, উত্তরসূরি `hold:needs-fix`
    # — alias না মুছলে hold চিরতরে থেকে যায়, #2049/#2082 শিক্ষা)।
    parser.add_argument("--clear-recovery-labels", type=int, metavar="PR",
                        help="synchronize-event push-hold মুছা — best-effort exit 0 (#2075)")
    parser.add_argument("--conflict-only", action="store_true",
                        help="base-sync push: শুধু conflict hold মুছা (hold:ci-failed থাকে)")
    args = parser.parse_args()
    if args.sync_after_check and args.check_pr is None:
        parser.error("--sync-after-check requires --check-pr")
    if args.clear_recovery_labels is not None:
        if args.conflict_only:
            return clear_push_holds(args.clear_recovery_labels, args.repo, conflict_only=True)
        return clear_push_holds(args.clear_recovery_labels, args.repo)
    if args.auto_approve_action_required:
        # বাংলা (#1411): sync-এর আগেই approve — অনুমোদিত run-গুলো এই পাসেই পুনঃচালু হয়।
        approved = auto_approve_action_required(f"Supremeai-bd/{args.repo}")
        print(f"auto-approve: {approved} action_required run(s) approved")
    if args.recover_stale_ci:
        if args.repo not in KNOWN_REPOS:
            parser.error("unknown recovery repo")
        return recover_stale_ci(args.repo, args.dry_run)
    dry = args.dry_run
    reconcile = not args.no_reconcile
    entries = load_live_queue() if args.live_queue else load_queue()
    pr_labels: dict[tuple[str, int], list[str]] = {}
    pr_bodies: dict[tuple[str, int], str] = {}  # #1426: cross-repo peer-hash শনাক্তকরণের ভিত্তি
    live: dict[str, "set[int] | None"] = {}
    for repo in KNOWN_REPOS:
        try:
            labels_map, bodies_map = _collect_open_prs(repo)
            pr_labels.update(labels_map)
            pr_bodies.update(bodies_map)
            live[repo] = {pr for (r, pr) in pr_labels if r == repo}
        except (subprocess.SubprocessError, OSError) as exc:
            print(f"::warning::{repo}: PR-লিস্ট আনা গেল না ({type(exc).__name__}: {exc})", file=sys.stderr)
            live[repo] = None
    # বাংলা: eligibility-তে অসম্পূর্ণ GitHub snapshot দিয়ে stale/fail-open সিদ্ধান্ত নয়।
    if (args.check_pr is not None or args.next_pr or args.wake_waiting) and any(v is None for v in live.values()):
        print("::error::PR queue যাচাই অসম্পূর্ণ — কোনো heavy test/merge অনুমোদিত নয়।", file=sys.stderr)
        return 2 if args.sync_after_check else 1
    if reconcile:
        entries, report = reconcile_entries(entries, live)
    else:
        report = {"dropped": [], "added": [], "reordered": False}
    for entry in entries:  # বাংলা: transient চিহ্ন — YAML-এ লেখা হয় না (render_queue_text নির্দিষ্ট ফিল্ড লেখে)।
        entry["draft"] = (entry["repo"], int(entry["pr"])) in LIVE_DRAFTS
    meta_cache: dict[tuple[str, int], tuple[set[str] | None, str, bool]] = {}
    q_report = quarantine_conflicting_entries(entries, meta_cache, pr_labels)
    if q_report["quarantined"]:
        print(
            f"::notice::Auto-hold (hold:merge-conflict / hold:ci-failed): conflict বা লাল CI থাকায় হোল্ডে — {', '.join(q_report['quarantined'])}",
            file=sys.stderr,
        )
    if q_report["released"]:
        print(
            f"::notice::Auto-hold released: live conflict/CI recovery যাচাইয়ে হোল্ড মুক্ত — {', '.join(q_report['released'])}",
            file=sys.stderr,
        )
    if reconcile and (
        report["dropped"] or report["added"] or report["reordered"]
        or q_report["quarantined"] or q_report["released"]
    ):
        print(
            f"reconcile: বাদ={report['dropped']} যোগ={report['added']} পুনর্ক্রম={report['reordered']} হোল্ড={q_report['quarantined']}",
            file=sys.stderr,
        )
        # বাংলা (#996): --consolidate-এ local snapshot লিখি; main-refresh শুধু live labels চালায়।
        # স্থায়ী YAML snapshot existing ops-maintenance/pr-queue-rank-sync Auto-PR-এ যায়।
        # PR preflight-এ YAML write নয়; প্রতিটি selector trusted order + live PR reconcile করে।
        if not dry and args.consolidate:
            try:
                with open(QUEUE_PATH, encoding="utf-8") as stream:
                    original = stream.read()
                with open(QUEUE_PATH, "w", encoding="utf-8") as stream:
                    stream.write(render_queue_text(original, entries))
            except OSError as exc:
                print(f"::warning::queue-ফাইল-পুনর্লেখন ব্যর্থ — labels তবুও লাইভ-অনুযায়ী: {exc}")
    entries = apply_manual_rank_overrides(entries, pr_labels)
    if args.flight_deck:
        print(json.dumps(build_flight_deck(entries, set(args.files)), ensure_ascii=False, indent=2))
        return 0
    head = queue_head(entries)
    if args.next_pr:
        # বাংলা: main-push auto-update ও PR preflight একই selector (effective_head) — stale base
        # (শুধু Guardian `pr_base_changed`) ব্যর্থতা নয়, update করলেই সারে; বাদ দিলে deadlock।
        target = effective_head(entries, args.repo.removeprefix("Supremeai-bd/"), pr_labels, meta_cache)
        if target:
            print(f"{target['repo']}#{target['pr']}")
        return 0
    if args.wake_waiting:
        repo = args.repo.removeprefix("Supremeai-bd/")
        wake_waiting_eligible_prs(entries, repo, dry=dry, pr_labels=pr_labels)
        # বাংলা (#2220 ধাপ ৩): নতুন Rank-1-এর full CI-র সাথেই Rank-2-এর pre-run (trusted PAT job-এই)।
        nxt = rank2_head(entries, repo, pr_labels)
        if nxt:
            print(f"::notice::Rank-2 pre-run {repo}#{nxt['pr']}: {prerun_rank2(f'Supremeai-bd/{repo}', int(nxt['pr']), dry=dry)}")
        return 0
    verdict = 0
    if args.check_pr is not None:
        repo = args.repo.removeprefix("Supremeai-bd/")
        # বাংলা: শুধু আসল Rank-1 (effective_head) full CI পায়। আগে disjoint-parallel lane-এ প্রায় সব
        # PR full CI পেত, কিন্তু landing guard (`pr_base_changed`) main সরলেই আবার চালাতে বাধ্য করে —
        # আজকের ১০০ run-এর ৪৮টাই ছিল এমন পুনরাবৃত্তি। বাকি PR হালকা WAITING run (conflict + admin check)।
        target = effective_head(entries, repo, pr_labels, meta_cache)
        allowed = bool(target and (target["repo"], int(target["pr"])) == (repo, args.check_pr))
        parallel = not allowed and args.parallel_ci and parallel_ci_allowed(
            entries, repo, args.check_pr, pr_labels, meta_cache)
        if allowed:
            message = f"PR {repo}#{args.check_pr}: Rank 1 — অনুমোদিত"
        elif parallel:
            rank1 = f"{target['repo']}#{target['pr']}" if target else "নেই"
            message = f"PR {repo}#{args.check_pr}: parallel CI — merge হবে Rank 1-এ (এখন Rank 1 = {rank1})"
        elif target:
            message = f"PR {repo}#{args.check_pr}: queue-তে অপেক্ষমাণ — Rank 1 = {target['repo']}#{target['pr']}"
        elif head:
            message = f"PR {repo}#{args.check_pr}: queue hold — {head['repo']}#{head['pr']} ({head.get('status', 'open')})"
        else:
            message = f"PR {repo}#{args.check_pr}: queue শূন্য"
        # বাংলা (#2046): অপেক্ষা ব্যর্থতা নয় — WAITING/parallel `::notice::`, লাল `::error::` নয়।
        print("::notice::" + message)
        verdict = 0 if allowed else (PARALLEL_CI_EXIT if parallel else 1)
    if args.no_labels:
        return verdict
    if args.sync_after_check:
        try:
            _sync_labels_and_drain(args, entries, pr_labels, pr_bodies, meta_cache, live, dry)
        except (subprocess.SubprocessError, OSError) as exc:
            # বাংলা: label লেখা ব্যর্থ = অজানা অবস্থা; WAITING (1) বলে চাপা নয়।
            print(f"::error::PR queue label sync ব্যর্থ ({type(exc).__name__}: {exc})", file=sys.stderr)
            return 2
        return verdict
    _sync_labels_and_drain(args, entries, pr_labels, pr_bodies, meta_cache, live, dry)
    return verdict


def _sync_labels_and_drain(
    args: argparse.Namespace,
    entries: list[dict[str, Any]],
    pr_labels: dict[tuple[str, int], list[str]],
    pr_bodies: dict[tuple[str, int], str],
    meta_cache: dict[tuple[str, int], tuple[set[str] | None, str, bool]],
    live: dict[str, set[int] | None],
    dry: bool,
) -> None:
    """বাংলা: rank label sync, তারপর (check-only call ছাড়া) consolidation/follower drain/wake।"""
    full_pr_labels = dict(pr_labels)
    pr_bodies_full = dict(pr_bodies)  # #1426: peer-hash শনাক্তকরণের জন্য অফিল্টারড বডি-ম্যাপ
    repos = sorted({entry["repo"] for entry in entries})
    if args.labels_repo:
        pr_labels = {key: labels for key, labels in pr_labels.items() if key[0] == args.labels_repo}
        repos = [args.labels_repo]
    plan = build_label_plan(entries, pr_labels, pr_bodies_full)
    dupes = find_duplicate_rank_slots(pr_labels)
    for rank, keys in sorted(dupes.items()):
        prs = ", ".join(f"{r}#{n}" for r, n in keys)
        print(f"::warning::ডুপ্লিকেট র‍্যাঙ্ক স্লট {rank} পাওয়া গেছে ({prs}) — ১-PR-per-slot অনুযায়ী রিসিঙ্ক হচ্ছে")

    gaps = find_rank_gaps(pr_labels)
    if gaps:
        slots = ", ".join(f"rank-{n}" for n in gaps)
        print(f"::warning::র‍্যাঙ্ক-স্লট ফাঁকা পাওয়া গেছে ({slots}) — স্টেল উইন্ডোর চিহ্ন; এই সিঙ্ক-এই ঘন 1..N-এ পুনর্নাম্বার হচ্ছে")
    for (repo, pr), full in sorted(plan["set"].items()):
        print(f"{repo}#{pr} → {full}")
    if not plan["set"]:
        print("queue:* labels সম্পূর্ণ in-sync — কোনো পরিবর্তন নেই।")
    else:
        # বাংলা মন্তব্য: ইতিমধ্যেই কোনো PR-এ থাকা label আবার ensure (POST 422) করার দরকার নেই;
        # বাকি ensure ও set কলগুলো সমান্তরালে চালিয়ে লেবেল-সিংক দ্রুত করা হলো।
        seen_in_repo: dict[str, set[str]] = {r: set() for r in repos}
        for (r, _pr), lbls in pr_labels.items():
            if r in seen_in_repo:
                seen_in_repo[r].update(lbls)
        ensure_tasks = [
            (repo, label, color)
            for repo in repos
            for label, color in plan["ensure_labels"].items()
            if label not in seen_in_repo.get(repo, ())
        ]
        if dry:
            for repo, label, color in ensure_tasks:
                _ensure_label(repo, label, color, dry)
            for (repo, pr), full in plan["set"].items():
                _set_labels(repo, pr, full, dry)
                full_pr_labels[(repo, pr)] = list(full)
        else:
            from concurrent.futures import ThreadPoolExecutor

            if ensure_tasks:
                with ThreadPoolExecutor(max_workers=min(6, len(ensure_tasks))) as pool:
                    list(pool.map(lambda t: _ensure_label(t[0], t[1], t[2], False), ensure_tasks))
            set_items = list(plan["set"].items())
            if set_items:
                with ThreadPoolExecutor(max_workers=min(6, len(set_items))) as pool:
                    list(pool.map(lambda item: _set_labels(item[0][0], item[0][1], item[1], False), set_items))
                for (repo, pr), full in set_items:
                    full_pr_labels[(repo, pr)] = list(full)
    if args.check_pr is None or args.sync_after_check:
        target_repo = args.labels_repo or args.repo.removeprefix("Supremeai-bd/")
        env_pr = os.environ.get("PR_NUMBER", "").strip()
        curr_pr = int(env_pr) if env_pr.isdigit() else args.check_pr
        if args.consolidate:
            from pr_queue_consolidation import consolidate

            for repo in KNOWN_REPOS:
                if live.get(repo) is not None:
                    consolidate(entries, repo, dry=dry)
        # বাংলা (#1373): main refresh-এর Rank-1-only updater থাকলে hidden follower drain নয়।
        if not args.no_follower_drain:
            drain_follower_prs(
                entries,
                target_repo,
                pr_labels=full_pr_labels,
                current_pr=curr_pr,
                dry=dry,
                meta_cache=meta_cache,
            )
        wake_waiting_eligible_prs(entries, target_repo, dry=dry, pr_labels=full_pr_labels,
                                  update_behind=not args.no_follower_drain)


if __name__ == "__main__":
    raise SystemExit(main())
