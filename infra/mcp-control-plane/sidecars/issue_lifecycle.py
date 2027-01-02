#!/usr/bin/env python3
"""Issue/claim/PR lifecycle SSOT (#1435), shared by events and maintenance.

বাংলা: snapshot নয়, সব-page live evidence; unknown API result কখনো empty নয়।
এক request-এ বিপরীত labels বদলায়; expiry-র আগে claim এবং PR আবার পড়া হয়।
Refs/bare mentions থেকে issue close করা বা PR body rewrite এখানে নিষিদ্ধ —
কেবল GitHub-স্বীকৃত closingIssuesReference যুক্ত MERGED PR (#2847) এবং
মার্জড PR-এর commit-message-এর standalone closing-keyword (#3025 Option-1 —
GitHub-এর default-branch auto-close সিমান্টিকসেরই সমতুল্য same-repo প্রমাণ) দেখে
ইস্যু-সেটলমেন্ট হবে: মার্জড কাজের ইস্যু আর কখনো status:unclaimed দেখাবে না।

তৃতীয়, দুর্বল-প্রমাণ স্তর (#3281): এজেন্ট ভেরিফিকেশন-কমেন্টের
``verified-fix:issue=N,commit=SHA`` HTML মার্কার খোলা-আনক্লেইমড-no-pr ইস্যুতে
৪৮ঘ গ্রেস-উইন্ডো পার করলে advisory লেবেল ``fix-landed:needs-owner-close`` বসে —
কখনোই close নয়, নাটাই owner-এর; settlement চুক্তি (#2847/#3025) অপরিবর্তিত।
Default is dry-run. No third-party dependencies, no code from PR heads executed.
"""
from __future__ import annotations

import argparse
import json
import time
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any

REPOS = ("Supremeai-bd/supremeai", "Supremeai-bd/supremeai-public")
ACTIVE = {"status:claimed", "status:in-progress"}
MANAGED = ACTIVE | {"status:unclaimed", "has-pr", "no-pr"}
TTL = timedelta(minutes=30)
PENDING_NOTE = "claim:expiry-note-pending"
# বাংলা মন্তব্য (#3281): verified-fix মার্কার চুক্তি — এজেন্ট যাচাই-কমেন্টে
# verified-fix:issue=N,commit=SHA টীকা দিলে reconciler গ্রেস-পার হলে
# fix-landed:needs-owner-close advisory লেবেল বসায় (লেবেল-কেবল, কখনো close নয়)।
# ঘড়ি = সার্ভার-তৈরি কমেন্ট-টাইমস্ট্যাম্প; এমবেডেড সময় নেই বলে future-skew খেলা অসম্ভব।
VERIFIED = re.compile(r"<!--\s*verified-fix:issue=(\d+),commit=([0-9a-f]{7,40})\s*-->")
VERIFIED_NOTE = "fix-landed:needs-owner-close"
VERIFIED_GRACE = timedelta(hours=48)
# Owner ledger is explicitly protected by AGENTS.md, not an ordinary work item.
PROTECTED_ISSUES = {("Supremeai-bd/supremeai", 966)}
CLAIM = re.compile(r"<!--\s*atomic-claim:issue=(\d+),agent=([\w.:-]+),ts=([^,]+),ttl=\d+m\s*-->")
EXPIRY = re.compile(r"<!--\s*atomic-claim-expiry:issue=(\d+),through=([^,]+?)\s*-->")
RELEASE = re.compile(r"<!--\s*atomic-claim-release:issue=(\d+),agent=([\w.:-]+),ts=([^,]+?)\s*-->")
SOURCE = re.compile(r"cross-repo-sync:pair=[^,\s]+,src=([^#\s,]+)#(\d+)")
# Explicit, standalone work links only; dependency prose/code examples are not links.
WORK_LINK = re.compile(
    r"(?im)^\s*(?:[-*]\s+)?(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?|refs?)\s+"
    r"(?:(https://github\.com/[^/\s]+/[^/\s]+/issues/\d+)|"
    r"((?:[\w.-]+/[\w.-]+)?#\d+))\s*[.!]?\s*$"
)
# বাংলা মন্তব্য (#3025): মার্জড PR-এর commit-message-এ standalone closing-keyword লাইন —
# GitHub নিজেই default-branch commit-message-এ এই প্যাটার্ন দেখে ইস্যু auto-close করে,
# তাই এটি bare mention/Refs নয়, GitHub-নেটিভ সেটলমেন্ট সিমান্টিকস। WORK_LINK-এর মতোই
# স্ট্যান্ডঅ্যালোন লাইন কেবল; কেবল `refs?` বাদ (Refs কখনো সেটল নয় — #2847 চুক্তি)।
MERGE_COMMIT_SETTLE = re.compile(
    r"(?im)^\s*(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+"
    r"(?:(https://github\.com/[^/\s]+/[^/\s]+/issues/\d+)|"
    r"((?:[\w.-]+/[\w.-]+)?#\d+))\s*[.!]?\s*$"
)


def stamp(value: str) -> datetime:
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("timezone required")
    return result.astimezone(timezone.utc)


def iso(value: datetime) -> str:
    return value.isoformat(timespec="seconds").replace("+00:00", "Z")


def labels(issue: dict) -> set[str]:
    value = issue["labels"]
    if not isinstance(value, list):
        raise ValueError("invalid labels")
    return {x["name"] if isinstance(x, dict) else x for x in value}


def is_managed(issue: dict, repo: str) -> bool:
    if issue.get("pull_request") or (repo, issue["number"]) in PROTECTED_ISSUES:
        return False
    if labels(issue) & {"type:ledger", "owner-only"}:
        return False
    source = SOURCE.search(issue.get("body") or "")
    # Cross-repo mirrored operational state is projected by the existing sync engine.
    return not source or source[1].lower() == repo.lower()


def work_refs(body: str, repo: str, source_repo: str | None = None) -> set[int]:
    """Explicit Refs may set has-pr, never authorize closing an issue."""
    text = re.sub(r"```[\s\S]*?```|<!--[\s\S]*?-->", "", body or "")
    result = set()
    for match in WORK_LINK.finditer(text):
        target = match[1] or match[2]
        if target.startswith("https:"):
            parts = target.split("/")
            target_repo, number = "/".join(parts[3:5]), parts[-1]
        elif target.startswith("#"):
            target_repo, number = source_repo or repo, target[1:]
        else:
            target_repo, number = target.rsplit("#", 1)
        if target_repo.lower() == repo.lower():
            result.add(int(number))
    return result


def commit_settle_refs(pr: dict, source_repo: str) -> set[tuple[str, int]]:
    """মার্জড PR commit-message-এর standalone closing-keyword refs (#3025 Option-1)।

    বাংলা: GitHub-এর default-branch auto-close সিমান্টিকস same-repo refs-এ কেবল কাজ করে,
    তাই এখানেও same-repo closing-keyword কেবল — cross-repo বা prose উল্লেখ প্রমাণ নয়
    (#2847 চুক্তি অক্ষুণ্ণ)। commit-page ট্রাঙ্কেটেড (প্রথম ২০-এর বেশি) হলে fail-closed:
    আংশিক স্ক্যানে কখনো সেটল নয় — মিসড সিগনাল ≡ পরিবর্তনের আগের অবস্থা।
    """
    commits = pr.get("commits") or {}
    if not isinstance(commits, dict) or (commits.get("pageInfo") or {}).get("hasNextPage"):
        return set()
    result: set[tuple[str, int]] = set()
    for node in commits.get("nodes") or []:
        message = (node.get("commit") or {}).get("message") or ""
        for match in MERGE_COMMIT_SETTLE.finditer(message):
            target = match[1] or match[2]
            if target.startswith("https:"):
                parts = target.split("/")
                target_repo, number = "/".join(parts[3:5]), int(parts[-1])
            elif target.startswith("#"):
                target_repo, number = source_repo, int(target[1:])
            else:
                target_repo, raw_number = target.rsplit("#", 1)
                number = int(raw_number)
            if target_repo.lower() == source_repo.lower():
                result.add((source_repo, number))
    return result


def verified_age(comments: list[dict], number: int, now: datetime) -> timedelta | None:
    """নতুনতম verified-fix মার্কারের বয়স; সার্ভার-তৈরি কমেন্ট-টাইমই একমাত্র ঘড়ি।

    বাংলা (#3281): ভিন্ন-ইস্যুর মার্কার ও ভবিষ্যতের টাইমস্ট্যাম্প ignore —
    কোনো মার্কার না পেলে None (পরিবর্তনের আগের অবস্থা, fail-closed)।
    """
    latest: datetime | None = None
    for comment in comments:
        match = VERIFIED.search(comment.get("body") or "")
        if not match or int(match[1]) != number:
            continue
        served = stamp(comment["created_at"])
        if served <= now and (latest is None or served > latest):
            latest = served
    return now - latest if latest else None


def claim_clock(issue: dict, events: list[dict], comments: list[dict], now: datetime) -> datetime | None:
    """Label/assignment/renewal clock, never generic updated_at or a branch push.

    Marker time is capped by its server-created timestamp. Full label/assignee
    timeline is read before expiring; no timeline/clock means keep, not release.
    """
    clocks = []
    current_labels = labels(issue)
    assignees = {x["login"] for x in issue.get("assignees", [])}
    for event in events:
        relevant = (
            event.get("event") == "labeled" and event.get("label", {}).get("name") in current_labels & ACTIVE
        ) or (
            event.get("event") == "assigned" and event.get("assignee", {}).get("login") in assignees
        )
        if relevant:
            clocks.append(stamp(event["created_at"]))
    markers = []
    for comment in comments:
        body = comment.get("body") or ""
        expiry = EXPIRY.search(body)
        if expiry and int(expiry[1]) == issue["number"]:
            markers.append((stamp(expiry[2]), True))
            continue
        match = RELEASE.search(body) or CLAIM.search(body)
        if match and int(match[1]) == issue["number"]:
            server_time = stamp(comment["created_at"])
            marker_time = stamp(match[3])
            markers.append((min(server_time, marker_time), bool(RELEASE.search(body))))
    if markers:
        latest, released = max(markers, key=lambda item: (item[0], item[1]))
        if not released:
            clocks.append(latest)
    if not clocks:
        return None
    latest = max(clocks)
    # Future server events are clock-skew/unknown, not an expiry opportunity.
    return latest if latest <= now else None


def plan(issue: dict, repo: str, pr_numbers: set[int], clock: datetime | None, now: datetime,
         marker_claim: bool = False, merged_refs: set[int] | None = None,
         verified: bool = False) -> dict:
    current = labels(issue)
    if not is_managed(issue, repo):
        return {"skip": True}
    desired = current - MANAGED
    if issue["state"] != "open":
        return {"labels": sorted(desired - {PENDING_NOTE} - {VERIFIED_NOTE}), "expire": False, "reason": "closed"}
    # বাংলা মন্তব্য (#2847): merged-PR-এর অফিসিয়াল closing-ref থাকলে কাজ ইন্টিগ্রেটেড —
    # খোলা ইস্যু সেটলমেন্ট প্রার্থী; কেবল তখনই যখন কোনো খোলা PR নেই (fail-closed)।
    if merged_refs and not pr_numbers:
        return {"labels": sorted(desired - {PENDING_NOTE} - {VERIFIED_NOTE}), "expire": False,
                "reason": "merged-pr-closing-ref", "close": True,
                "merged_prs": sorted(merged_refs)}
    claimed = bool(current & ACTIVE or issue.get("assignees") or marker_claim)
    expired = claimed and not pr_numbers and clock is not None and now - clock >= TTL
    if claimed and not expired:
        desired.add("status:claimed")
        # বাংলা মন্তব্য (#3281): কেউ ক্লেইম করলে প্রস্তাব-লেবেল বিভ্রান্তিকর — সরিয়ে দিই।
        desired.discard(VERIFIED_NOTE)
    else:
        desired.add("status:unclaimed")
        # বাংলা মন্তব্য (#3281): যাচাইকৃত-ফিক্স প্রস্তাব কেবল খোলা-আনক্লেইমড-no-pr অবস্থায়;
        # খোলা PR এলে প্রস্তাব অপ্রসঙ্গ — লেবেল সরে যায় (লেবেল-কেবল, close কখনো নয়)।
        if verified and not pr_numbers:
            desired.add(VERIFIED_NOTE)
        else:
            desired.discard(VERIFIED_NOTE)
    desired.add("has-pr" if pr_numbers else "no-pr")
    if expired:
        desired.add(PENDING_NOTE)
    return {"labels": sorted(desired), "expire": expired,
            "reason": "no-pr-30m" if expired else "reconcile",
            "clock": iso(clock) if clock else None}


class GitHub:
    def __init__(self, token: str | None = None, opener=urllib.request.urlopen):
        self.token = token or os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
        self.opener = opener

    def http(self, endpoint: str, payload: dict | None, method: str, pages: bool) -> Any:
        if not self.token:
            raise RuntimeError("GitHub lifecycle token missing")
        url = "https://api.github.com/" + endpoint
        collected = []
        while url:
            parsed = urllib.parse.urlparse(url)
            if parsed.scheme != "https" or parsed.netloc != "api.github.com":
                raise ValueError("unexpected GitHub pagination origin")
            request = urllib.request.Request(url, method=method, headers={
                "Authorization": "Bearer " + self.token,
                "Accept": "application/vnd.github+json",
                "Content-Type": "application/json",
                "User-Agent": "SupremeAI-Issue-Lifecycle",
                "X-GitHub-Api-Version": "2022-11-28",
            }, data=json.dumps(payload).encode() if payload is not None else None)
            # বাংলা (#3314 A.6): ক্ষণস্থায়ী GitHub 5xx/429/network ব্যর্থতায় retry —
            # একটি ব্যর্থ GET-এই নাইটলি reconcile জব লাল হয়ে যেত (#300 রসিদ)।
            # sync_issue_cross_repo.py-র প্রমাণিত নকশা: 3 attempt + exponential backoff।
            value = link = None
            attempts, delay = 3, 2.0
            for attempt in range(1, attempts + 1):
                try:
                    with self.opener(request, timeout=30) as response:
                        raw = response.read()
                        value = json.loads(raw) if raw else None
                        link = response.headers.get("Link", "")
                    break
                except (urllib.error.URLError, TimeoutError) as exc:
                    transient = isinstance(getattr(exc, "code", None), int) and getattr(exc, "code") >= 500 or not isinstance(getattr(exc, "code", None), int)
                    if attempt == attempts or not transient:
                        raise RuntimeError(f"GitHub lifecycle {method} request failed ({type(exc).__name__})") from None
                    print(f"[issue-lifecycle] attempt {attempt}/{attempts} failed ({type(exc).__name__}); retrying in {delay}s", file=sys.stderr)
                    time.sleep(delay)
                    delay *= 2
                    request = urllib.request.Request(url, method=method, headers={
                        "Authorization": "Bearer " + self.token,
                        "Accept": "application/vnd.github+json",
                        "Content-Type": "application/json",
                        "User-Agent": "SupremeAI-Issue-Lifecycle",
                        "X-GitHub-Api-Version": "2022-11-28",
                    }, data=json.dumps(payload).encode() if payload is not None else None)
            if isinstance(value, dict) and value.get("errors"):
                raise RuntimeError("GitHub GraphQL evidence unavailable")
            if not pages:
                return value
            if not isinstance(value, list):
                raise ValueError("expected complete array pages")
            collected.extend(value)
            match = re.search(r'<([^>]+)>;\s*rel="next"', link)
            url = match[1] if match else ""
        return collected

    def call(self, endpoint: str, *, payload: dict | None = None, method: str = "GET", pages: bool = False) -> Any:
        return self.http(endpoint, payload, method, pages)

    def ensure_labels(self, repo: str) -> None:
        # The old repos have no no-pr definition. Create only the fixed machine
        # vocabulary, never arbitrary user-provided labels. Do not rewrite colors.
        existing = {label["name"] for label in self.call(f"repos/{repo}/labels?per_page=100", pages=True)}
        # বাংলা মন্তব্য (#3281): verified-fix প্রস্তাব-লেবেলও নির্দিষ্ট মেশিন-শব্দভাণ্ডারের অংশ।
        for name in sorted((MANAGED | {PENDING_NOTE, VERIFIED_NOTE}) - existing):
            self.call(f"repos/{repo}/labels", method="POST", payload={
                "name": name, "color": "d4c5f9", "description": "Automatic issue lifecycle state (#1435)"})

    def _prs_in_state(self, repo: str, states: list[str], include_commits: bool = False) -> list[dict]:
        # বাংলা মন্তব্য (#2847): OPEN ও MERGED উভয় অবস্থার PR একই কোয়েরি-পথে পড়ি —
        # DRY; truncation হলে fail-closed (আংশিক প্রমাণে কখনো রিকনসিল নয়)।
        # বাংলা মন্তব্য (#3025): মার্জড পাঠে কেবল commit-message-ও চাই (first:20);
        # ট্রাঙ্কেশনে commit-সিগনাল fail-closed skip — মূল closing-ref প্রমাণ অপ্রভাবিত।
        commits_field = (
            "\n        commits(first:20) { totalCount pageInfo { hasNextPage } "
            "nodes { commit { message } } }" if include_commits else ""
        )
        owner, name = repo.split("/")
        cursor = None
        result: list[dict] = []
        while True:
            data = self.call("graphql", method="POST", payload={"query": """
query($owner:String!, $name:String!, $cursor:String, $states:[PullRequestState!]!) {
  repository(owner:$owner, name:$name) {
    pullRequests(states:$states, first:100, after:$cursor) {
      nodes { number body""" + commits_field + """
        closingIssuesReferences(first:100) {
        nodes { number repository { nameWithOwner } } pageInfo { hasNextPage }
      } } pageInfo { hasNextPage endCursor }
    }
  }
}""", "variables": {"owner": owner, "name": name, "cursor": cursor, "states": states}})
            connection = data["data"]["repository"]["pullRequests"]
            if not isinstance(connection["nodes"], list):
                raise ValueError("invalid PR evidence")
            for pr in connection["nodes"]:
                closing = pr["closingIssuesReferences"]
                if closing["pageInfo"]["hasNextPage"]:
                    raise ValueError("truncated closing links: refusing reconciliation")
                result.append(pr)
            if not connection["pageInfo"]["hasNextPage"]:
                return result
            next_cursor = connection["pageInfo"]["endCursor"]
            if not next_cursor or next_cursor == cursor:
                raise ValueError("invalid PR pagination cursor")
            cursor = next_cursor

    def _open_prs(self, repo: str) -> list[dict]:
        return self._prs_in_state(repo, ["OPEN"])

    def _merged_prs(self, repo: str) -> list[dict]:
        # বাংলা মন্তব্য (#2847): মার্জড PR প্রমাণ-হিসেবে পড়ি — এগুলির closingIssuesReference
        # ই GitHub-এর অফিসিয়াল "কাজ ইন্টিগ্রেটেড" সংকেত; bare mentions এখানে কখনো নয়।
        # বাংলা মন্তব্য (#3025): commit-message সহ পড়ি — standalone closing-keyword-ও
        # GitHub-নেটিভ settlement প্রমাণ (Option-1)।
        return self._prs_in_state(repo, ["MERGED"], include_commits=True)

    def _canonical_map(self, repo: str, pr_lists: dict[str, list[dict]], commit_settle: bool = False) -> dict[int, set[int]]:
        # Both repositories may implement a canonical task. A public PR against
        # its mirror must protect the private claim too (and vice versa).
        result: dict[int, set[int]] = {}
        mirrors: dict[tuple[str, int], tuple[str, int]] = {}
        for source in REPOS:
            for pr in pr_lists[source]:
                refs = {(target, number) for target in REPOS
                        for number in work_refs(pr["body"], target, source)}
                refs.update((n["repository"]["nameWithOwner"], n["number"])
                            for n in pr["closingIssuesReferences"]["nodes"]
                            if n["repository"]["nameWithOwner"] in REPOS)
                if commit_settle:
                    # বাংলা মন্তব্য (#3025): মার্জড PR-এর commit-message standalone closing-keyword
                    # অতিরিক্ত settlement প্রমাণ (same-repo কেবল — GitHub auto-close সিমান্টিকস)।
                    refs.update(commit_settle_refs(pr, source))
                for target, number in refs:
                    key = (target, number)
                    if key not in mirrors:
                        linked = self.issue(target, number)
                        marker = SOURCE.search(linked.get("body") or "")
                        mirrors[key] = (marker[1], int(marker[2])) if marker and marker[1] in REPOS and marker[1] != target else key
                    canonical_repo, canonical_number = mirrors[key]
                    if canonical_repo == repo:
                        result.setdefault(canonical_number, set()).add(pr["number"])
        return result

    def prs(self, repo: str) -> dict[int, set[int]]:
        return self._canonical_map(repo, {r: self._open_prs(r) for r in REPOS})

    def merged_prs(self, repo: str) -> dict[int, set[int]]:
        # বাংলা মন্তব্য (#2847): মার্জড PR → canonical ইস্যু ম্যাপ; reconcile এটি দেখে
        # খোলা ইস্যু সেটল (বন্ধ) করবে — মার্জড কাজের ইস্যু কিউ-তে মিথ্যা unclaimed হবে না।
        # বাংলা মন্তব্য (#3025): commit-message-এর standalone closing-keyword-ও এখন
        # settlement প্রমাণ — বডিতে closing keyword না থাকা মার্জড কাজ আর আটকে থাকবে না।
        return self._canonical_map(repo, {r: self._merged_prs(r) for r in REPOS}, commit_settle=True)

    def issue(self, repo: str, number: int) -> dict:
        value = self.call(f"repos/{repo}/issues/{number}")
        if value.get("number") != number or value.get("state") not in {"open", "closed"}:
            raise ValueError("invalid issue evidence")
        labels(value)
        return value

    def clock(self, repo: str, issue: dict, now: datetime) -> datetime | None:
        root = f"repos/{repo}/issues/{issue['number']}"
        events = self.call(root + "/events?per_page=100", pages=True)
        comments = self.call(root + "/comments?per_page=100", pages=True)
        return claim_clock(issue, events, comments, now)


def identity(issue: dict) -> tuple:
    return (issue["state"], issue.get("updated_at"), sorted(labels(issue)),
            sorted(x["login"] for x in issue.get("assignees", [])))


def finish_expiry_note(api: GitHub, repo: str, issue: dict) -> None:
    """Durable outbox: failure after release is retried, never silently forgotten.

    The pending-label's server timestamp is the release epoch, not retry time:
    a delayed audit note cannot invalidate a newer agent's claim marker.
    """
    root = f"repos/{repo}/issues/{issue['number']}"
    events = api.call(root + "/events?per_page=100", pages=True)
    pending = [stamp(e["created_at"]) for e in events
               if e.get("event") == "labeled" and e.get("label", {}).get("name") == PENDING_NOTE]
    if not pending:
        raise ValueError("pending expiry note has no server clock; retry later")
    released_at = iso(max(pending))
    # Close only claims old enough for this expiry, not a re-claim arriving in
    # the same second before an outbox retry. This is a cutoff, not a fake time.
    expired_through = iso(max(pending) - TTL)
    marker = f"<!-- lifecycle-expiry:{released_at} -->"
    comments = api.call(root + "/comments?per_page=100", pages=True)
    if not any(marker in (c.get("body") or "") for c in comments):
        body = (f"<!-- cross-repo-local -->\n{marker}\n"
                f"<!-- atomic-claim-expiry:issue={issue['number']},through={expired_through} -->\n"
                "### Claim expired — no open PR\n"
                f"Released at `{released_at}` after 30 minutes without a linked open PR.\n"
                "ওই claim-এর claimed/in-progress ও assignee lock সরিয়ে `status:unclaimed` + `no-pr` "
                "করা হয়েছে। এই note বিলম্বে এলে পরবর্তী নতুন claim অপরিবর্তিত থাকে।")
        api.call(root + "/comments", method="POST", payload={"body": body})
    # Delete only the outbox label; never overwrite a newer claim's labels.
    api.call(root + "/labels/" + PENDING_NOTE.replace(":", "%3A"), method="DELETE")


def reconcile(api: GitHub, repo: str, now: datetime, apply: bool = False, number: int | None = None) -> list[dict]:
    if repo not in REPOS:
        raise ValueError("repository outside lifecycle allowlist")
    prs = api.prs(repo)  # Complete evidence BEFORE ANY write, including on PR close.
    merged = api.merged_prs(repo)  # বাংলা মন্তব্য (#2847): merged-PR প্রমাণও আগেই সম্পূর্ণ পড়ি।
    issues = [api.issue(repo, number)] if number else api.call(
        f"repos/{repo}/issues?state=open&per_page=100", pages=True)
    report = []
    if apply:
        api.ensure_labels(repo)
    for old in issues:
        if not is_managed(old, repo):
            continue
        issue = old  # list evidence is refreshed immediately before any write
        if PENDING_NOTE in labels(issue) and issue["state"] == "open":
            if apply:
                finish_expiry_note(api, repo, issue)
                issue = api.issue(repo, issue["number"])
            else:
                report.append({"repo": repo, "issue": issue["number"], "reason": "retry-expiry-note", "applied": False})
        missing_state = not labels(issue) & (ACTIVE | {"status:unclaimed"})
        clock = api.clock(repo, issue, now) if missing_state or labels(issue) & ACTIVE or issue.get("assignees") else None
        marker_claim = missing_state and clock is not None and now - clock < TTL
        # বাংলা মন্তব্য (#3281): verified-fix পাঠ কেবল টার্গেট-অবস্থায় (খোলা-আনক্লেইমড-no-pr,
        # সেটলমেন্ট-প্রার্থী নয়) — claimed/has-pr/merged পথে অতিরিক্ত API পাঠ হয় না (zero-waste)।
        merged_here = merged.get(issue["number"])
        open_here = prs.get(issue["number"], set())
        verified = False
        if not merged_here and not open_here and not labels(issue) & ACTIVE and not issue.get("assignees"):
            comments = api.call(f"repos/{repo}/issues/{issue['number']}/comments?per_page=100", pages=True)
            age = verified_age(comments, issue["number"], now)
            verified = age is not None and age >= VERIFIED_GRACE
        decision = plan(issue, repo, open_here, clock, now, marker_claim,
                        merged_refs=merged_here, verified=verified)
        if decision.get("skip"):
            continue
        # বাংলা মন্তব্য (#2847): close-সিদ্ধান্ত লেবেল-সমতায় কাটা পড়বে না — সেটলমেন্টই মুখ্য।
        if labels(issue) == set(decision["labels"]) and not decision["expire"] and not decision.get("close"):
            continue
        row = {"repo": repo, "issue": issue["number"], **decision, "applied": False}
        if apply:
            # GitHub has no transactional labels+comments CAS. Narrow the race:
            # re-read state and live PR inventory immediately before destructive expiry.
            if decision.get("close"):
                # বাংলা মন্তব্য (#2847): বন্ধ-প্রয়োগের আগে প্রমাণ-পুনঃপাঠ — merged closing-ref
                # এখনো বিদ্যমান এবং কোনো খোলা PR আসেনি, তা না হলে retry (fail-closed)।
                fresh_merged = api.merged_prs(repo)
                fresh_prs = api.prs(repo)
                fresh = api.issue(repo, issue["number"])
                if identity(fresh) != identity(issue) or not fresh_merged.get(issue["number"]) or fresh_prs.get(issue["number"]):
                    row["reason"] = "concurrent-change-retry"
                    report.append(row)
                    continue
            elif decision["expire"]:
                fresh_prs = api.prs(repo)
                fresh = api.issue(repo, issue["number"])
                fresh_clock = api.clock(repo, fresh, now)
                if identity(fresh) != identity(issue) or fresh_clock != clock or fresh_prs.get(issue["number"]):
                    row["reason"] = "concurrent-change-retry"
                    report.append(row)
                    continue
            else:
                fresh = api.issue(repo, issue["number"])
                if identity(fresh) != identity(issue):
                    row["reason"] = "concurrent-change-retry"
                    report.append(row)
                    continue
            payload: dict = {"labels": decision["labels"]}
            if decision.get("close"):
                # বাংলা মন্তব্য (#2847): সেটলমেন্ট-চুক্তি — কমেন্ট-মার্কার আগে (দুর্ঘটনা-পুনরাবৃত্তি
                # এড়াতে), তারপর PATCH state=closed; যেকোনো ব্যর্থতা সত্য-ব্যর্থতা (fail-closed)।
                marker = "".join(
                    f"<!-- lifecycle-completed:issue={issue['number']},pr={n} -->\n"
                    for n in decision["merged_prs"])
                comments = api.call(f"repos/{repo}/issues/{issue['number']}/comments?per_page=100", pages=True)
                if not any(marker.strip() in (c.get("body") or "") for c in comments):
                    note = (f"<!-- cross-repo-local -->\n{marker}"
                            "### কাজ সম্পন্ন — merged PR দ্বারা সেটল (#2847)\n\n"
                            f"Linked PR {'#' + ' #'.join(str(n) for n in decision['merged_prs'])} **merged** — "
                            "GitHub-এর অফিসিয়াল closing-reference প্রমাণসহ ইস্যু সেটল করা হয়েছে। "
                            "পরবর্তী কেউ এটি ক্লেইম করবেন না — কাজ ইতোমধ্য ইন্টিগ্রেটেড।")
                    api.call(f"repos/{repo}/issues/{issue['number']}/comments", method="POST", payload={"body": note})
                payload["state"] = "closed"
            if decision["expire"] and issue.get("assignees"):
                payload["assignees"] = []
            # One PATCH, not add-then-delete: unrelated priority/hold labels preserved.
            api.call(f"repos/{repo}/issues/{issue['number']}", method="PATCH", payload=payload)
            row["applied"] = True
            if decision["expire"]:
                finish_expiry_note(api, repo, issue)
        report.append(row)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--repo", choices=REPOS)
    parser.add_argument("--issue", type=int)
    args = parser.parse_args()
    try:
        if args.issue is not None and (not args.repo or args.issue <= 0):
            raise ValueError("--issue requires a positive number and explicit --repo")
        work = [(args.repo, args.issue)] if args.repo else [(r, None) for r in REPOS]
        api = GitHub()
        now = datetime.now(timezone.utc)
        for repo, number in work:
            print(json.dumps(reconcile(api, repo, now, args.apply, number), ensure_ascii=False))
        return 0
    except (KeyError, TypeError, ValueError, RuntimeError, OSError) as exc:
        print(f"lifecycle reconcile FAILED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
