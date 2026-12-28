#!/usr/bin/env python3
"""issue_lifecycle_reconciliation.py — read-only lifecycle reconciler (#2119 / public#918).

বাংলা (কেন এই মডিউল)
=====================
#2069–#2081 audit-এ প্রমাণিত inconsistency: PR #2090 merged হলেও issue #2070/#2075 খোলা থেকে
গেছে, আর expiry comments-এ `no-pr` দেখাচ্ছিল। এই মডিউল ওই gap-এর **root-cause রিপোর্টার** —
কোনো auto-close নয়। Default mode সম্পূর্ণ read-only/dry-run: শুধু categorize করে, লিখতে পারে না।

কর্তৃত্ব (authority) reuse — নকল নয়:
  - claim-অবস্থা ও lease ঘড়ির SSOT = ``ops/ci/claim_lease.py`` (labels+assignees SSOT,
    graduated stage 1/2) — এই মডিউল সেটাকে import করে ব্যবহার করে, নিজে নতুন claim-আইন
    লেখে না। দ্বিতীয় label writer বা queue-ranking redesign এখানে নেই (issue-র সীমা)।

লিঙ্কেজ আইন (acceptance অনুযায়ী):
  - Close-intent শুধু **PR body-র explicit marker** থেকে: ``Closes/Fixes/Resolves #N``।
  - ``Refs/Related #N`` = partial-intent → acceptance-review।
  - branch-name (``agent/<N>-slug``) = secondary signal — একা হলে review।
  - **title-keyword ম্যাচ কখনো close-decision ফিড করে না** — একমাত্র signal হলে
    ``title_only_linkage`` (severity: review/UNKNOWN)।

ক্যাটাগরি (প্রতিটি finding-এ ``auto_action: None`` — প্রমাণ যে এটি কিছু লেখে না):
  1. ``merged_work_open_issue``      — OPEN issue + merged PR-এ explicit close-intent।
     ``intent: full|partial`` আলাদা — partial মানে acceptance অসম্পূর্ণ, close নয়।
  2. ``open_pr_label_drift``         — OPEN PR আছে কিন্তু issue ``no-pr`` লেবেলধারী (বা
     ``has-pr`` অনুপস্থিত)।
  3. ``stale_claim_release_candidate`` — claim_lease-এর মূল্যায়নে stale (stage 1/2), নতুন
     ক্লেইম নেই — release plan প্রস্তুত করে (reused authority), চালায় না।
  4. ``claim_conflict_review``       — stale মূল্যায়ন + পরবর্তী নতুন claim কমেন্ট (শেষ
     ক্লেইম-ই জয়ী) — auto-release বাদ, review-তে যায়।
  5. ``reopened_after_merge``        — timeline-এ ``reopened`` event + merged PR → UNKNOWN।
  6. ``bot_delivery_order_anomaly``  — expiry-marker-এর এমবেডেড ts পরবর্তী ক্লেইম-এর ts-এর
     চেয়ে নতুন → delivery order সন্দেহজনক → UNKNOWN।
  7. ``mirror_state_conflict``       — cross-repo mirror জোড়ার state অসামঞ্জস্য → UNKNOWN।
  8. ``title_only_linkage``          — একমাত্র title-ম্যাচ → কোনো সিদ্ধান্তে ব্যবহার-অযোগ্য।
  9. ``merged_work_no_closing_ref``  — merged PR + branch-signal (`agent/<N>-*`) কিন্তু বডিতে
     explicit closing/ref marker নেই (#2892) → রিভিউ-প্রম্পট (বাস্তব-প্রমাণ: PR #2869 merged
     হলেও বডি-marker অনুপস্থিতিতে #2847 সেটল হয়নি)।

ব্যবহার::

    python3 ops/ci/issue_lifecycle_reconciliation.py \\
        --issues tests/ci/fixtures/issue_lifecycle/merged_work_open_issue.json \\
        --prs    tests/ci/fixtures/issue_lifecycle/merged_work_open_issue.prs.json \\
        --format text
    python3 ops/ci/issue_lifecycle_reconciliation.py --self-test

Exit: 0 (dry-run, সবসময়); ``--strict`` দিলে severity ``review`` থাকলে 1।
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

# বাংলা: claim/lease রেকর্ডের গঠন — (delivery_idx, embedded_ts, agent, delivered_at)
ClaimRecord = Tuple[int, Optional[datetime.datetime], str, str]

# বাংলা: sys.path.insert নেই — CLI রানে Python নিজেই script-dir sys.path[0]-এ রাখে,
# আর লাইব্রেরি-ইমপোর্টে (tests/ci) কলার-পাশ আগেই ops/ci যোগ করে। এতে module_layout_guard-এর
# sys_path_mutations ratchet অতিক্রম হয় না (#2181)।
from claim_lease import (  # noqa: E402 - reused authority (SSOT), no reimplementation
    CLAIMED_LABELS,
    UNCLAIMED_LABEL,
    evaluate_graduated_claims,
    build_release_plan,
    resolve_lease_clock,
)

# ---- Linkage vocabulary (explicit-only for decisions) ----------------------

REPO_BANG_LINE = "# বাংলা মন্তব্য: explicit linkage ছাড়া কোনো close-decision নয় (#2119)"
CLOSE_INTENT_RE = re.compile(r"\b(?:closes|fixes|resolves)\s+#(\d+)", re.IGNORECASE)
REFS_INTENT_RE = re.compile(r"\b(?:refs|related|references)\s+#(\d+)", re.IGNORECASE)
HASH_NUM_RE = re.compile(r"#(\d+)")
BRANCH_NUM_RE = re.compile(r"(?:^|/|-)(\d{1,6})(?:$|/|-)")
ATOMIC_CLAIM_RE = re.compile(
    r"<!--\s*atomic-claim:issue=(\d+),agent=([\w.\-]+),ts=([0-9T:\-+Z\.]+)"
)
CLAIM_EXPIRY_TS_RE = re.compile(
    r"(?:atomic-claim-expiry[^0-9]*|claim expired[^0-9]*)([0-9T:\-+Z\.]+)", re.IGNORECASE
)

SEV_INFO = "info"
SEV_HINT = "action-hint"
SEV_REVIEW = "review"


def _parse_iso(value: Any) -> Optional[datetime.datetime]:
    if not value:
        return None
    try:
        return datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


def _label_names(issue: Dict[str, Any]) -> List[str]:
    return [
        str(l.get("name", "")).lower()
        for l in (issue.get("labels") or [])
        if isinstance(l, dict)
    ]


def _finding(
    category: str,
    issue_number: int,
    severity: str,
    status: str,
    evidence: Dict[str, Any],
    action_hint: str,
) -> Dict[str, Any]:
    """এক finding = এক সিদ্ধান্ত-সম্ভাব্য অবস্থা; লেখার op কখনোই নেই (read-only প্রমাণ)।"""
    return {
        "category": category,
        "issue": issue_number,
        "severity": severity,
        "status": status,
        "evidence": evidence,
        "action_hint": action_hint,
        "auto_action": None,  # dry-run চুক্তি: রিপোর্টার কখনো লেখে না
    }


# ---- Explicit linkage extraction -------------------------------------------

def extract_explicit_links(pr: Dict[str, Any]) -> Dict[str, Any]:
    """PR থেকে explicit linkage বের করা — body > branch > title (priority ক্রম)।

    বাংলা: title-এ থাকা ``#N`` শুধু ``title_only`` বাকেটে যায় — সিদ্ধান্ত-সিগনাল নয়
    (queue manager-এর পুরনো title-regex আচরণ এখানে ইচ্ছাকৃতভাবে নিষিদ্ধ, #2119)।
    """
    body = str(pr.get("body") or "")
    head = str(pr.get("headRefName") or pr.get("head_ref") or "")
    title = str(pr.get("title") or "")

    close = {int(n) for n in CLOSE_INTENT_RE.findall(body)}
    refs = {int(n) for n in REFS_INTENT_RE.findall(body)} - close
    branch_nums = {int(n) for n in BRANCH_NUM_RE.findall(head)} if head else set()

    body_or_branch = close | refs | branch_nums
    title_nums = {int(n) for n in HASH_NUM_RE.findall(title)}
    title_only = title_nums - body_or_branch

    return {
        "close_intent": sorted(close),
        "refs_intent": sorted(refs),
        "branch_numbers": sorted(branch_nums),
        "title_only": sorted(title_only),
    }


# ---- Claim-comment (bot delivery order) analysis ---------------------------

def claim_marker_conflicts(
    comments: List[Dict[str, Any]], issue_number: int
) -> List[Dict[str, Any]]:
    """atomic-claim মার্কার vs expiry-মার্কারের delivery-order অসামঞ্জস্য ধরা।

    নিয়ম (AGENTS.md claim gate): শেষ ক্লেইম-ই জয়ী; কিন্তু যদি কোনো expiry-রেকর্ডের
    এমবেডেড ts তার **পরে ডেলিভার হওয়া** ক্লেইমের ts-এর চেয়ে নতুন হয় — order সন্দেহজনক।
    """
    claims: List[ClaimRecord] = []
    anomalies: List[Dict[str, Any]] = []
    expiries: List[Tuple[int, Optional[datetime.datetime], str]] = []

    for idx, c in enumerate(comments or []):
        if not isinstance(c, dict):
            continue
        body = str(c.get("body") or "")
        m = ATOMIC_CLAIM_RE.search(body)
        if m and int(m.group(1)) == int(issue_number):
            ts = _parse_iso(m.group(3))
            claims.append((idx, ts, m.group(2), str(c.get("createdAt") or "")))
            continue
        e = CLAIM_EXPIRY_TS_RE.search(body)
        if e:
            expiries.append((idx, _parse_iso(e.group(1)), str(c.get("createdAt") or "")))

    for exp_idx, exp_ts, delivered_at in expiries:
        # পরে ডেলিভার হওয়া ক্লেইমগুলোর মধ্যে সবচেয়ে পুরনোটির সাথে তুলনা
        later_claims = [c for c in claims if c[0] > exp_idx and c[1] is not None]
        if not later_claims:
            continue
        earliest_after = min(later_claims, key=lambda c: c[1])
        if exp_ts is not None and exp_ts > earliest_after[1]:
            anomalies.append({
                "expiry_comment_index": exp_idx,
                "expiry_embedded_ts": exp_ts.isoformat(),
                "later_claim_comment_index": earliest_after[0],
                "later_claim_agent": earliest_after[2],
                "later_claim_ts": earliest_after[1].isoformat(),
                "delivered_order": ["expiry", "claim"],
            })
    return anomalies


# ---- Main reconciler (pure; injectable; zero I/O) --------------------------


def _normalize_comments_events(comments_by_issue, events_by_issue):
    # বাংলা: JSON fixture-এ key string হয় — authority-র মতো int-key তে নরমালাইজ
    comments = {int(k): v for k, v in (comments_by_issue or {}).items() if isinstance(v, list)}
    events = {int(k): v for k, v in (events_by_issue or {}).items() if isinstance(v, list)}
    return comments, events


def _index_prs(prs: List[Dict[str, Any]]):
    pr_by_issue_close: Dict[int, List[Dict[str, Any]]] = {}
    pr_by_issue_refs: Dict[int, List[Dict[str, Any]]] = {}
    pr_by_issue_branch: Dict[int, List[Dict[str, Any]]] = {}
    pr_by_issue_title_only: Dict[int, List[Dict[str, Any]]] = {}
    open_pr_issues: Set[int] = set()
    linked_title_only: List[Dict[str, Any]] = []
    for pr in prs or []:
        if not isinstance(pr, dict):
            continue
        links = extract_explicit_links(pr)
        state = str(pr.get("state") or "open").lower()
        if state == "open":
            for n in links["close_intent"] + links["refs_intent"] + links["branch_numbers"]:
                open_pr_issues.add(n)
        for n in links["close_intent"]:
            pr_by_issue_close.setdefault(n, []).append(pr)
        for n in links["refs_intent"]:
            pr_by_issue_refs.setdefault(n, []).append(pr)
        for n in links["branch_numbers"]:
            pr_by_issue_branch.setdefault(n, []).append(pr)
        for n in links["title_only"]:
            pr_by_issue_title_only.setdefault(n, []).append(pr)
            linked_title_only.append({
                "pr": pr.get("number"),
                "issue_candidate": n,
                "title": str(pr.get("title") or "")[:120],
            })
    return (pr_by_issue_close, pr_by_issue_refs, pr_by_issue_branch,
            pr_by_issue_title_only, open_pr_issues, linked_title_only)


def _findings_title_only(linked_title_only: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    for t in linked_title_only:
        findings.append(_finding(
            "title_only_linkage", int(t["issue_candidate"]), SEV_REVIEW, "UNKNOWN",
            {"pr": t["pr"], "title_excerpt": t["title"], "decision_signal": "none — title-only"},
            "body/branch-এ explicit linkage যোগ করা হোক; title-ম্যাচ দিয়ে সিদ্ধান্ত নয়",
        ))
    return findings


def _findings_merged_work_open(issues, pr_by_issue_close, pr_by_issue_refs) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    for issue in issues:
        num = issue.get("number")
        if not num or str(issue.get("state") or "").lower() != "open":
            continue
        merged_close = [p for p in pr_by_issue_close.get(int(num), [])
                        if str(p.get("state") or "").lower() == "closed" and p.get("merged")]
        merged_refs = [p for p in pr_by_issue_refs.get(int(num), [])
                       if str(p.get("state") or "").lower() == "closed" and p.get("merged")]
        # বাংলা: full ও partial আলাদা স্ট্যাটাস — refs-only merge-ও রিপোর্ট হবে (dead-code নয়)
        for pr in merged_close:
            findings.append(_finding(
                "merged_work_open_issue", int(num), SEV_HINT,
                "close-candidate" if len(merged_close) == 1 else "multi-pr-review",
                {"merged_pr": pr.get("number"), "merged_at": pr.get("merged_at") or pr.get("mergedAt"),
                 "intent": "full", "pr_count": len(merged_close)},
                "merged close-intent PR — acceptance যাচাই করে operator close করুন (auto-close নয়)",
            ))
        for pr in merged_refs:
            findings.append(_finding(
                "merged_work_open_issue", int(num), SEV_REVIEW, "partial-intent",
                {"merged_pr": pr.get("number"), "intent": "partial"},
                "refs-only merge = partial; acceptance checklist মিলিয়ে সিদ্ধান্ত নিন",
            ))
    return findings


def _findings_merged_work_branch_only(
    issues, pr_by_issue_branch, pr_by_issue_close, pr_by_issue_refs
) -> List[Dict[str, Any]]:
    """#2892: merged branch-signal PR, কিন্তু বডিতে explicit closing/ref marker নেই।

    বাংলা: বাস্তব-প্রমাণ — PR #2869 (ইস্যু #2847-এর ফিক্স) merged, কিন্তু বডিতে
    ``Closes/Fixes/Resolves #N`` ছিল না — কেবল title-মার্কার ``(#N)``; ফলে
    closingIssuesReference-চুক্তির reconciler সেটল করতে পারেনি এবং ইস্যু
    আজও status:unclaimed। এই ক্যাটাগরি সেই স্টেল-চক্র ধরে — branch-signal
    (`agent/<N>-*`) একা যথেষ্ট নয়, কিন্তু রিভিউ-প্রম্পটের জন্য অপরিহার্য।
    fail-closed: শুধু রিপোর্ট; auto-close নয় (read-only চুক্তি অপরিবর্তিত)।
    """
    findings: List[Dict[str, Any]] = []
    for issue in issues:
        num = issue.get("number")
        if not num or str(issue.get("state") or "").lower() != "open":
            continue
        # বাংলা: এই PR গুলো close/refs ইনডেক্সে নেই — বডিতে কোনো explicit linkage নেই;
        # শুধু branch-নামে ইস্যু-নম্বরের উপস্থিতি (secondary signal, #2119)।
        body_linked_prs = {id(p) for p in (
            pr_by_issue_close.get(int(num), []) + pr_by_issue_refs.get(int(num), []))}
        merged_branch_only = [
            p for p in pr_by_issue_branch.get(int(num), [])
            if str(p.get("state") or "").lower() == "closed" and p.get("merged")
            and id(p) not in body_linked_prs
        ]
        for pr in merged_branch_only:
            title_marker = bool(
                re.search(r"#" + str(int(num)) + r"\b", str(pr.get("title") or ""))
            )
            branch_name = str(pr.get("headRefName") or pr.get("head_ref") or "")
            findings.append(_finding(
                "merged_work_no_closing_ref", int(num), SEV_REVIEW, "no-closing-ref",
                {"merged_pr": pr.get("number"),
                 "merged_at": pr.get("merged_at") or pr.get("mergedAt"),
                 "branch": branch_name, "head_ref": branch_name,
                 "branch_signal": [int(num)],
                 "body_linkage": "none", "title_marker_only": title_marker},
                "merged PR-এ branch-signal আছে কিন্তু বডিতে explicit closing/ref marker নেই — "
                "PR-লেখক closing-ref যোগ করুন বা operator acceptance-পর্বে সেটল করুন (auto-close নয়)",
            ))
    return findings


# ---- #2911: push_file blob-damage (branch-ফাইল ডাবল-encode শনাক্তকরণ) --------

_BLOB_BRANCH_ISSUE_RE = re.compile(r"(?:agent|fix|feat|ci|chore|docs|refactor)/(\d+)")


def _findings_push_file_blob_damage(
    branch_files: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """#2911: base64 double-encode-এ ধ্বংস হওয়া branch-ফাইল → review ফাইন্ডিং।

    বাংলা: বাস্তব-প্রমাণ — ব্রাঞ্চ ``agent/2892-merged-no-closing-ref-review``-এর ৪টি
    destructive কমিটে প্রতিটি ফাইল নীরবে এক-লাইনের base64-blob হয়ে গিয়েছিল
    (নেট −১০১৯ লাইন প্লাস ৪)। আকৃতি-আইন: ``line_count<=2 && size_bytes>=4096`` —
    বাস্তব সোর্স/কনফিগ ফাইল কখনো এই আকৃতিতে বসে না; বসলে কনটেন্ট কোথাও
    ডাবল-এনকোড হয়েছে। ঐচ্ছিক ``main_line_count`` দেওয়া থাকলে main-এ ফাইলটি
    কমপক্ষে ১০ লাইন হওয়া বাধ্যতামূলক (main-এও এক-লাইন হলে প্রমাণ নয়)।
    ইনপুট ঐচ্ছিক (CI-caller-নির্ভর); না দিলে এই ক্যাটাগরি নীরব — প্রমাণ ছাড়া
    সিদ্ধান্ত নয়। severity=review; auto-action নেই (read-only চুক্তি অপরিবর্তিত)।
    """
    findings: List[Dict[str, Any]] = []
    for item in branch_files or []:
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or "").strip()
        branch = str(item.get("branch") or "").strip()
        try:
            lines = int(item.get("line_count") or 0)
            size = int(item.get("size_bytes") or 0)
        except (TypeError, ValueError):
            continue
        if not path or not branch:
            continue
        if lines > 2 or size < 4096:
            continue
        main_lines_raw = item.get("main_line_count")
        try:
            main_lines = int(main_lines_raw) if main_lines_raw is not None else None
        except (TypeError, ValueError):
            main_lines = None
        if main_lines is not None and main_lines < 10:
            continue
        m = _BLOB_BRANCH_ISSUE_RE.search(branch)
        num = int(m.group(1)) if m else 0
        findings.append(_finding(
            "push_file_blob_damage", num, SEV_REVIEW, "suspected-base64-blob",
            {"branch": branch, "path": path, "line_count": lines,
             "size_bytes": size, "main_line_count": main_lines,
             "rule": "line_count<=2 && size_bytes>=4096 (&& main_line_count>=10 জানা থাকলে)"},
            "ব্রাঞ্চ-ফাইল এক-লাইনের base64-blob — push_file content-গার্ড (#2911) সহ "
            "প্লেইন UTF-8 দিয়ে re-push করুন; নয়তো ব্রাঞ্চ নতুন করে গড়ুন (auto-fix নয়)",
        ))
    return findings


def _findings_label_drift(issues, open_pr_issues: Set[int]) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    for issue in issues:
        num = issue.get("number")
        if not num or str(issue.get("state") or "").lower() != "open":
            continue
        labels = _label_names(issue)
        if int(num) in open_pr_issues:
            if "no-pr" in labels:
                findings.append(_finding(
                    "open_pr_label_drift", int(num), SEV_HINT, "label-drift",
                    {"has_label": "no-pr", "open_pr_linked": True},
                    "OPEN PR লিঙ্কড অবস্থায় `no-pr` — `has-pr` দিয়ে `no-pr` সরানো হোক (label owner: existing writer)",
                ))
            elif "has-pr" not in labels:
                findings.append(_finding(
                    "open_pr_label_drift", int(num), SEV_HINT, "missing-has-pr",
                    {"open_pr_linked": True},
                    "OPEN PR লিঙ্কড অবস্থায় `has-pr` নেই (Protocol 3)",
                ))
    return findings


def _latest_claim_ts(comments: List[Dict[str, Any]], issue_number: int) -> Optional[datetime.datetime]:
    latest: Optional[datetime.datetime] = None
    for c in comments:
        m = ATOMIC_CLAIM_RE.search(str(c.get("body") or ""))
        if m and int(m.group(1)) == int(issue_number):
            ts = _parse_iso(m.group(3))
            if ts and (latest is None or ts > latest):
                latest = ts
    return latest


def _findings_stale_claims(issues, open_pr_issues, comments_by_issue, events_by_issue,
                           now, claim_to_branch_min, branch_to_pr_min) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    stale = evaluate_graduated_claims(
        [i for i in issues if isinstance(i, dict)],
        open_pr_refs=open_pr_issues,
        remote_branches=[],  # dry-run bundle-এ branch নেই — stage-1 মূল্যায়নই সম্ভব
        claim_to_branch_min=claim_to_branch_min,
        branch_to_pr_min=branch_to_pr_min,
        now=now,
        events_by_issue=events_by_issue,
    )
    stale_map = {s["number"]: s for s in stale}
    for issue in issues:
        num = issue.get("number")
        if not num or int(num) not in stale_map:
            continue
        s = stale_map[int(num)]
        comments = comments_by_issue.get(int(num)) or []
        order_anomalies = claim_marker_conflicts(comments, int(num))
        labels_now = _label_names(issue)
        assignees_now = [str(a.get("login", "")) for a in (issue.get("assignees") or []) if isinstance(a, dict)]
        claim_dt, clock_source = resolve_lease_clock(
            issue, events_by_issue.get(int(num)),
            any(cl in labels_now for cl in CLAIMED_LABELS), assignees_now,
        )
        latest_claim = _latest_claim_ts(comments, int(num))
        newer_claim = bool(latest_claim and claim_dt and latest_claim > claim_dt)
        if order_anomalies or newer_claim:
            findings.append(_finding(
                "claim_conflict_review", int(num), SEV_REVIEW, "UNKNOWN",
                {"lease": s, "order_anomalies": order_anomalies,
                 "lease_clock": claim_dt.isoformat() if claim_dt else None,
                 "clock_source": clock_source,
                 "latest_claim_ts": latest_claim.isoformat() if latest_claim else None,
                 "newer_claim_after_clock": newer_claim},
                "শেষ ক্লেইম-ই জয়ী — auto-release বাদ; lease ঘড়ি, expiry ও claim-এর delivery order মিলিয়ে review",
            ))
        else:
            plan = build_release_plan(_label_names(issue), issue.get("assignees") or [])
            findings.append(_finding(
                "stale_claim_release_candidate", int(num), SEV_HINT, "release-plan-ready",
                {"lease": s, "planned_ops": [p["op"] for p in plan]},
                "claim_lease authority অনুযায়ী stale — plan প্রস্তুত; dry-run-এ চলবে না (operator execute করবে)",
            ))
    return findings


def _findings_reopened_after_merge(issues, events_by_issue, pr_by_issue_close, pr_by_issue_refs) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    for issue in issues:
        num = issue.get("number")
        if not num or str(issue.get("state") or "").lower() != "open":
            continue
        events = events_by_issue.get(int(num)) or []
        reopened = [e for e in events if isinstance(e, dict) and str(e.get("event") or "") == "reopened"]
        if not reopened:
            continue
        merged = [p for p in (pr_by_issue_close.get(int(num), []) + pr_by_issue_refs.get(int(num), []))
                  if str(p.get("state") or "").lower() == "closed" and p.get("merged")]
        if merged:
            findings.append(_finding(
                "reopened_after_merge", int(num), SEV_REVIEW, "UNKNOWN",
                {"reopened_events": len(reopened), "merged_prs": [p.get("number") for p in merged]},
                "merge-এর পরে reopen = সম্ভবত রিগ্রেশন/অসম্পূর্ণ acceptance — review",
            ))
    return findings


def _findings_bot_delivery_order(issues, comments_by_issue) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    for issue in issues:
        num = issue.get("number")
        if not num:
            continue
        for anomaly in claim_marker_conflicts(comments_by_issue.get(int(num)) or [], int(num)):
            findings.append(_finding(
                "bot_delivery_order_anomaly", int(num), SEV_REVIEW, "UNKNOWN",
                anomaly,
                "expiry-র এমবেডেড ts পরবর্তী ক্লেইমের চেয়ে নতুন — delivery order যাচাই",
            ))
    return findings


def _findings_mirror_conflicts(issues, mirror_pairs) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    for pair in mirror_pairs or []:
        local = pair.get("local")
        peer_state = str(pair.get("peer_state") or "").lower()
        issue = next((i for i in issues if i.get("number") == local), None)
        if issue is None:
            continue
        local_state = str(issue.get("state") or "").lower()
        if local_state != peer_state:
            findings.append(_finding(
                "mirror_state_conflict", int(local), SEV_REVIEW, "UNKNOWN",
                {"peer_repo": pair.get("peer_repo"), "peer_number": pair.get("peer_number"),
                 "local_state": local_state, "peer_state": peer_state or "unknown"},
                "mirror জোড়ার state অসামঞ্জস্য — peer-পাশের সত্য মিলিয়ে review",
            ))
    return findings


def reconcile(
    issues: List[Dict[str, Any]],
    prs: List[Dict[str, Any]],
    comments_by_issue: Optional[Dict[int, List[Dict[str, Any]]]] = None,
    events_by_issue: Optional[Dict[int, List[Dict[str, Any]]]] = None,
    mirror_pairs: Optional[List[Dict[str, Any]]] = None,
    now: Optional[datetime.datetime] = None,
    claim_to_branch_min: float = 10.0,
    branch_to_pr_min: float = 30.0,
    branch_files: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """সম্পূর্ণ board রিকনসিলিয়েশন — ফেরত দেয় শুধু রিপোর্ট; কোনো op নেই।"""
    if now is None:
        now = datetime.datetime.now(datetime.timezone.utc)
    comments_by_issue, events_by_issue = _normalize_comments_events(comments_by_issue, events_by_issue)
    mirror_pairs = mirror_pairs or []

    (pr_by_issue_close, pr_by_issue_refs, pr_by_issue_branch,
     _pr_by_issue_title_only, open_pr_issues, linked_title_only) = _index_prs(prs)

    findings: List[Dict[str, Any]] = []
    findings.extend(_findings_title_only(linked_title_only))
    findings.extend(_findings_merged_work_open(issues, pr_by_issue_close, pr_by_issue_refs))
    # বাংলা (#2892): branch-signal-only merge আলাদা ক্যাটাগরি — স্টেল-চক্রের বাস্তব-প্রমাণ
    findings.extend(_findings_merged_work_branch_only(
        issues, pr_by_issue_branch, pr_by_issue_close, pr_by_issue_refs))
    findings.extend(_findings_label_drift(issues, open_pr_issues))
    findings.extend(_findings_stale_claims(
        issues, open_pr_issues, comments_by_issue, events_by_issue, now,
        claim_to_branch_min, branch_to_pr_min,
    ))
    findings.extend(_findings_reopened_after_merge(issues, events_by_issue, pr_by_issue_close, pr_by_issue_refs))
    findings.extend(_findings_bot_delivery_order(issues, comments_by_issue))
    findings.extend(_findings_mirror_conflicts(issues, mirror_pairs))
    # বাংলা (#2911): push_file blob-damage — branch-ফাইল ডাবল-encode শনাক্তকরণ (ঐচ্ছিক ইনপুট)
    findings.extend(_findings_push_file_blob_damage(branch_files))

    counts: Dict[str, int] = {}
    for f in findings:
        counts[f["category"]] = counts.get(f["category"], 0) + 1
    return {
        "mode": "dry-run",
        "generated_at": now.isoformat(),
        "authority": "ops/ci/claim_lease.py (reused SSOT)",
        "counts": counts,
        "findings": findings,
    }


# ---- Demo bundle (self-test: ৮ ক্যাটাগরির hermetic reproduction) -----------

def _demo_bundle():
    """বাংলা: প্রতিটি ক্যাটাগরির ন্যূনতম reproduction — fixtures-এর মতোই REST-shaped।"""
    t0 = "2026-11-01T00:00:00Z"
    t1 = "2026-11-01T00:05:00Z"   # ক্লেইম মুহূর্ত (stage-1 expiry = +10m)
    now = "2026-11-01T01:00:00Z"
    issues = [
        {"number": 101, "title": "merged full PR খোলা ইস্যু", "state": "open",
         "labels": [{"name": "no-pr"}], "assignees": [], "updatedAt": t0},
        {"number": 102, "title": "partial refs merge", "state": "open",
         "labels": [{"name": "has-pr"}], "assignees": [], "updatedAt": t0},
        {"number": 103, "title": "stale claim (নতুন ক্লেইম নেই)", "state": "open",
         "labels": [{"name": "status:claimed"}], "assignees": [], "updatedAt": t1},
        {"number": 104, "title": "stale claim + নতুন ক্লেইম", "state": "open",
         "labels": [{"name": "status:claimed"}], "assignees": [], "updatedAt": now},
        {"number": 105, "title": "reopen after merge", "state": "open",
         "labels": [], "assignees": [], "updatedAt": t0},
        {"number": 106, "title": "delivery order anomaly #101 ধরনের", "state": "open",
         "labels": [], "assignees": [], "updatedAt": t0},
        {"number": 107, "title": "mirror conflict", "state": "open",
         "labels": [], "assignees": [], "updatedAt": t0},
        {"number": 108, "title": "title-only ref #101", "state": "open",
         "labels": [], "assignees": [], "updatedAt": t0},
        {"number": 109, "title": "branch-signal-only merged কাজ (closing-ref নেই)", "state": "open",
         "labels": [], "assignees": [], "updatedAt": t0},
    ]
    prs = [
        {"number": 201, "title": "fix: কিছু (#101)", "body": "Closes #101", "state": "closed",
         "merged": True, "merged_at": t0, "headRefName": "agent/101-fix"},
        {"number": 202, "title": "partial: কিছু", "body": "Refs #102", "state": "closed",
         "merged": True, "merged_at": t0, "headRefName": "agent/102-x"},
        {"number": 203, "title": "open pr for 101", "body": "Closes #101", "state": "open",
         "merged": False, "headRefName": "agent/101-open"},
        {"number": 204, "title": "fix(#105)", "body": "Closes #105", "state": "closed",
         "merged": True, "merged_at": t0, "headRefName": "agent/105-r"},
        {"number": 205, "title": "title-only #108", "body": "কোনো linkage নেই", "state": "open",
         "merged": False, "headRefName": "agent/random-x"},
        # বাংলা (#2892): title-মার্কার আছে, বডিতে নেই, branch-signal আছে → merged_work_no_closing_ref
        {"number": 209, "title": "fix(#109)", "body": "কোনো linkage নেই", "state": "closed",
         "merged": True, "merged_at": t0, "headRefName": "agent/109-fix"},
    ]
    comments = {
        103: [{"createdAt": t1, "body": f"<!-- atomic-claim:issue=103,agent=alpha,ts={t1} -->\nclaim"}],
        104: [
            {"createdAt": t1, "body": f"<!-- atomic-claim:issue=104,agent=alpha,ts={t1} -->\nclaim"},
            {"createdAt": "2026-11-01T00:12:00Z", "body": "Claim expired at 2026-11-01T00:30:00Z"},
            {"createdAt": "2026-11-01T00:20:00Z", "body": f"<!-- atomic-claim:issue=104,agent=beta,ts={t1} -->\nre-claim"},
        ],
    }
    events = {
        103: [{"event": "labeled", "created_at": t1, "label": {"name": "status:claimed"}}],
        104: [{"event": "labeled", "created_at": t1, "label": {"name": "status:claimed"}}],
        105: [{"event": "reopened", "created_at": t0}],
    }
    mirrors = [
        {"local": 107, "peer_repo": "Supremeai-bd/supremeai-public", "peer_number": 918, "peer_state": "closed"},
    ]
    return issues, prs, comments, events, mirrors


# বাংলা (#2911): self-test-এর hermetic blob-damage বান্ডিল — ইস্যু 901-ফিক্স-ব্রাঞ্চের
# দুই ফাইল ডাবল-encode-এ এক-লাইনের blob হয়ে গেছে (বাস্তব ইনসিডেন্ট-আকৃতি);
# সুস্থ ফাইল ও সত্যিই ছোট ফাইল দুটোই negative control।
_DEMO_BRANCH_FILES = [
    {"branch": "agent/901-fix", "path": "ops/ci/issue_lifecycle_reconciliation.py",
     "line_count": 1, "size_bytes": 49152},
    {"branch": "agent/901-fix", "path": "tests/ci/test_issue_lifecycle_reconciliation.py",
     "line_count": 1, "size_bytes": 21504},
    {"branch": "agent/901-fix", "path": "ops/ci/healthy_module.py",
     "line_count": 210, "size_bytes": 8192},
    {"branch": "agent/901-fix", "path": "config/tiny.json",
     "line_count": 1, "size_bytes": 512},
]


# ---- CLI (fixture files in; report out; no writes) --------------------------

def _load_json(path: str) -> Any:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only issue lifecycle reconciler")
    parser.add_argument("--issues", help="issues JSON (GitHub REST shape)")
    parser.add_argument("--prs", help="PRs JSON (GitHub REST shape)")
    parser.add_argument("--comments", help="comments-by-issue JSON (dict int->list)")
    parser.add_argument("--events", help="events-by-issue JSON (dict int->list)")
    parser.add_argument("--mirror-pairs", help="mirror pairs JSON (list)")
    parser.add_argument("--branch-files", help="branch file metadata JSON (list; #2911 blob-damage input)")
    parser.add_argument("--now", help="override now (ISO-8601) — hermetic runs")
    parser.add_argument("--format", choices=["json", "text"], default="json")
    parser.add_argument("--json", action="store_true",
                        help="JSON output (default; alias of --format json — agent contract)")
    parser.add_argument("--strict", action="store_true",
                        help="exit 1 যদি severity 'review' finding থাকে")
    parser.add_argument("--self-test", action="store_true",
                        help="hermetic demo bundle চালিয়ে ক্যাটাগরি কাভারেজ প্রমাণ")
    args = parser.parse_args(argv)

    if args.self_test:
        # বাংলা: hermetic ডেমো বান্ডিল — ১০ ক্যাটাগরির প্রতিটি অন্তত একবার ধরা পড়ে কি না
        t0 = "2026-12-12T00:00:00Z"
        issues_demo, prs_demo, comments_demo, events_demo, mirrors_demo = _demo_bundle()
        rep = reconcile(issues_demo, prs_demo, comments_demo, events_demo,
                        mirrors_demo, now=_parse_iso(t0), branch_files=_DEMO_BRANCH_FILES)
        needed = {
            "merged_work_open_issue", "merged_work_no_closing_ref",
            "push_file_blob_damage",
            "open_pr_label_drift",
            "stale_claim_release_candidate", "claim_conflict_review",
            "reopened_after_merge", "bot_delivery_order_anomaly",
            "mirror_state_conflict", "title_only_linkage",
        }
        missing = needed - set(rep["counts"])
        if missing:
            print("SELF-TEST FAIL — অনুপস্থিত ক্যাটাগরি:", sorted(missing), file=sys.stderr)
            return 1
        print(f"SELF-TEST PASS — counts={rep['counts']}")
        return 0

    if not args.issues or not args.prs:
        parser.error("--issues ও --prs আবশ্যক (অথবা --self-test)")

    issues = _load_json(args.issues)
    prs = _load_json(args.prs)
    comments = _load_json(args.comments) if args.comments else {}
    events = _load_json(args.events) if args.events else {}
    mirrors = _load_json(args.mirror_pairs) if args.mirror_pairs else []
    branch_files = _load_json(args.branch_files) if args.branch_files else None
    now_dt = _parse_iso(args.now) or datetime.datetime.now(datetime.timezone.utc)

    report = reconcile(issues, prs, comments, events, mirrors, now_dt, branch_files=branch_files)

    if args.format == "text" and not args.json:
        print(f"mode={report['mode']} authority={report['authority']}")
        print(f"counts={report['counts']}")
        for f in report["findings"]:
            print(f"  [{f['severity']:>10}] {f['category']} issue=#{f['issue']} "
                  f"status={f['status']}")
    else:
        print(json.dumps(report, ensure_ascii=False, indent=1))

    if args.strict and any(f["severity"] == SEV_REVIEW for f in report["findings"]):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
