#!/usr/bin/env python3
"""Issue lifecycle reconciliation — hermetic tests (#2119 / public#918).

Two layers, same file:
  UNIT      — reconcile() ক্যাটাগরি ম্যাট্রিক্স + linkage আইন (explicit-only) +
              read-only চুক্তি (প্রতিটি finding-এ auto_action=None)। শূন্য নেটওয়ার্ক।
  CLI       — fixture bundle দিয়ে subprocess রান (json+text, --strict exit-code)।

Run modes (dual-mode doctrine):
  pytest tests/ci/test_issue_lifecycle_reconciliation.py
  python3 tests/ci/test_issue_lifecycle_reconciliation.py   (stdlib unittest)

কর্তৃত্ব: claim-অবস্থা সবসময় ``ops/ci/claim_lease.py`` থেকে — এখানে নকল নয়;
টেস্ট প্রমাণ করে reconciler-এর stale-সিদ্ধান্ত claim_lease-এর মূল্যায়নের সাথে সংগতিপূর্ণ।
"""

from __future__ import annotations

import json
import os
import subprocess  # nosec B404 - tests run the real script with fixture files
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
SCRIPTS_CI = REPO / "ops" / "ci"
FIXTURES = HERE / "fixtures" / "issue_lifecycle"
if str(SCRIPTS_CI) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_CI))

from issue_lifecycle_reconciliation import (  # noqa: E402
    extract_explicit_links,
    claim_marker_conflicts,
    reconcile,
    _demo_bundle,
)

T0 = datetime(2026, 11, 1, 0, 5, 0, tzinfo=timezone.utc)


def _ts(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _issue(num, title="t", state="open", labels=(), assignees=(), updated=None):
    return {
        "number": num,
        "title": title,
        "state": state,
        "labels": [{"name": x} for x in labels],
        "assignees": [{"login": a} for a in assignees],
        "updatedAt": _ts(updated or T0),
    }


def _pr(num, title="", body="", state="open", merged=False, branch="agent/x", merged_at=None):
    return {
        "number": num,
        "title": title,
        "body": body,
        "state": state,
        "merged": merged,
        "merged_at": _ts(merged_at or T0) if merged else None,
        "headRefName": branch,
    }


class TestExplicitLinkageLaw(unittest.TestCase):
    """লিঙ্কেজ আইন: body-র explicit marker > branch > title (title কখনো সিদ্ধান্ত নয়)।"""

    def test_close_intent_in_body(self):
        links = extract_explicit_links(_pr(1, body="Closes #12 and fixes #13"))
        self.assertEqual(links["close_intent"], [12, 13])
        self.assertEqual(links["title_only"], [])

    def test_refs_intent_is_partial_not_close(self):
        links = extract_explicit_links(_pr(1, body="Refs #12, related #13"))
        self.assertEqual(links["close_intent"], [])
        self.assertEqual(sorted(links["refs_intent"]), [12, 13])

    def test_title_hash_never_becomes_decision_signal(self):
        # title-এ #N থাকলেও body/branch-এ কিছু না থাকলে → title_only বাকেট
        pr = _pr(1, title="fix for #99 (#12)", body="unrelated text", branch="agent/random")
        links = extract_explicit_links(pr)
        self.assertIn(99, links["title_only"])
        self.assertIn(12, links["title_only"])
        self.assertEqual(links["close_intent"], [])

    def test_branch_number_is_secondary_signal(self):
        links = extract_explicit_links(_pr(1, body="no marker", branch="agent/951-security-fix"))
        self.assertEqual(links["branch_numbers"], [951])

    def test_case_insensitive_and_dedup(self):
        links = extract_explicit_links(_pr(1, body="CLOSES #12\nfixes #12"))
        self.assertEqual(links["close_intent"], [12])


class TestClaimMarkerConflicts(unittest.TestCase):
    """Bot delivery order: expiry-র এমবেডেড ts পরবর্তী ক্লেইমের চেয়ে নতুন হলে anomaly।"""

    def test_expiry_ts_newer_than_later_claim_is_anomaly(self):
        comments = [
            {"createdAt": _ts(T0), "body": f"<!-- atomic-claim:issue=7,agent=a,ts={_ts(T0)} -->\nclaim"},
            {"createdAt": _ts(T0 + timedelta(minutes=7)),
             "body": f"Claim expired at {_ts(T0 + timedelta(minutes=25))}"},
            {"createdAt": _ts(T0 + timedelta(minutes=15)),
             "body": f"<!-- atomic-claim:issue=7,agent=b,ts={_ts(T0)} -->\nre-claim"},
        ]
        out = claim_marker_conflicts(comments, 7)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["later_claim_agent"], "b")
        self.assertEqual(out[0]["delivered_order"], ["expiry", "claim"])

    def test_healthy_order_has_no_anomaly(self):
        comments = [
            {"createdAt": _ts(T0), "body": f"<!-- atomic-claim:issue=7,agent=a,ts={_ts(T0)} -->\nclaim"},
            {"createdAt": _ts(T0 + timedelta(minutes=20)),
             "body": f"Claim expired at {_ts(T0 + timedelta(minutes=5))}"},
        ]
        self.assertEqual(claim_marker_conflicts(comments, 7), [])

    def test_other_issues_markers_ignored(self):
        comments = [
            {"createdAt": _ts(T0), "body": f"<!-- atomic-claim:issue=8,agent=a,ts={_ts(T0)} -->"},
        ]
        self.assertEqual(claim_marker_conflicts(comments, 7), [])


class TestReconcileCategories(unittest.TestCase):
    def setUp(self):
        self.now = T0 + timedelta(hours=2)

    def test_merged_full_pr_open_issue_is_close_candidate(self):
        rep = reconcile(
            [_issue(10, labels=("no-pr",))],
            [_pr(20, body="Closes #10", state="closed", merged=True, branch="agent/10-a")],
            now=self.now,
        )
        f = [x for x in rep["findings"] if x["category"] == "merged_work_open_issue"]
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["status"], "close-candidate")
        self.assertEqual(f[0]["evidence"]["intent"], "full")
        self.assertIsNone(f[0]["auto_action"])  # read-only চুক্তি

    def test_partial_refs_merge_is_review_not_close(self):
        rep = reconcile(
            [_issue(10)],
            [_pr(20, body="Refs #10", state="closed", merged=True, branch="agent/10-a")],
            now=self.now,
        )
        f = [x for x in rep["findings"] if x["category"] == "merged_work_open_issue"]
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["status"], "partial-intent")
        self.assertEqual(f[0]["severity"], "review")

    def test_multiple_merged_prs_flagged_for_review(self):
        rep = reconcile(
            [_issue(10)],
            [_pr(20, body="Closes #10", state="closed", merged=True, branch="agent/10-a"),
             _pr(21, body="Closes #10", state="closed", merged=True, branch="agent/10-b")],
            now=self.now,
        )
        f = [x for x in rep["findings"] if x["category"] == "merged_work_open_issue"]
        self.assertEqual(len(f), 2)
        self.assertTrue(all(x["status"] == "multi-pr-review" for x in f))

    def test_open_pr_with_no_pr_label_drifts(self):
        rep = reconcile(
            [_issue(10, labels=("no-pr",))],
            [_pr(20, body="Closes #10")],
            now=self.now,
        )
        cats = {x["category"] for x in rep["findings"]}
        self.assertIn("open_pr_label_drift", cats)

    def test_open_pr_without_has_pr_flagged(self):
        rep = reconcile(
            [_issue(10)],
            [_pr(20, body="Closes #10")],
            now=self.now,
        )
        f = [x for x in rep["findings"] if x["category"] == "open_pr_label_drift"]
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["status"], "missing-has-pr")

    def test_stale_claim_matches_claim_lease_authority(self):
        # কর্তৃত্ব-সংগতি: reconciler ও claim_lease একই ঘড়ি/স্টেজ বলে
        from claim_lease import evaluate_graduated_claims
        issue = _issue(30, labels=("status:claimed",), updated=T0)
        events = {30: [{"event": "labeled", "created_at": _ts(T0),
                        "label": {"name": "status:claimed"}}]}
        rep = reconcile([issue], [], events_by_issue=events, now=self.now)
        lease = evaluate_graduated_claims([issue], open_pr_refs=set(),
                                          remote_branches=[], now=self.now,
                                          events_by_issue=events)
        f = [x for x in rep["findings"] if x["category"] == "stale_claim_release_candidate"]
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["evidence"]["lease"]["stage"], lease[0]["stage"])
        self.assertIn("planned_ops", f[0]["evidence"])

    def test_newer_claim_becomes_conflict_not_release(self):
        # stale + পরবর্তী নতুন claim → claim_conflict_review (auto-release বাদ)
        issue = _issue(30, labels=("status:claimed",), updated=T0)
        events = {30: [{"event": "labeled", "created_at": _ts(T0),
                        "label": {"name": "status:claimed"}}]}
        comments = {30: [
            {"createdAt": _ts(T0 + timedelta(minutes=90)),
             "body": f"<!-- atomic-claim:issue=30,agent=new,ts={_ts(T0 + timedelta(minutes=90))} -->"},
        ]}
        rep = reconcile([issue], [], comments, events, now=self.now)
        cats = {x["category"] for x in rep["findings"]}
        self.assertIn("claim_conflict_review", cats)
        self.assertNotIn("stale_claim_release_candidate", cats)

    def test_reopened_after_merge_is_unknown(self):
        issue = _issue(10)
        events = {10: [{"event": "reopened", "created_at": _ts(T0)}]}
        rep = reconcile(
            [issue],
            [_pr(20, body="Closes #10", state="closed", merged=True, branch="agent/10-a")],
            {}, events, now=self.now,
        )
        f = [x for x in rep["findings"] if x["category"] == "reopened_after_merge"]
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["status"], "UNKNOWN")

    def test_mirror_state_conflict_detected(self):
        rep = reconcile(
            [_issue(10)],
            [],
            mirror_pairs=[{"local": 10, "peer_repo": "Supremeai-bd/supremeai",
                           "peer_number": 999, "peer_state": "closed"}],
            now=self.now,
        )
        f = [x for x in rep["findings"] if x["category"] == "mirror_state_conflict"]
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["evidence"]["peer_state"], "closed")

    def test_closed_issue_never_reported_as_open_drift(self):
        rep = reconcile(
            [_issue(10, state="closed")],
            [_pr(20, body="Closes #10", state="closed", merged=True, branch="agent/10-a")],
            now=self.now,
        )
        self.assertEqual(rep["findings"], [])

    def test_readonly_contract_every_finding_has_null_auto_action(self):
        # চুক্তি: reconciler কখনো লেখে না — সব finding-এ auto_action=None
        issues, prs, comments, events, mirrors = _demo_bundle()
        rep = reconcile(issues, prs, comments, events, mirrors, now=self.now)
        self.assertTrue(rep["findings"], "demo bundle-এ finding থাকা আবশ্যক")
        for f in rep["findings"]:
            self.assertIsNone(f["auto_action"])
        self.assertEqual(rep["mode"], "dry-run")


class TestMergedWorkNoClosingRef(unittest.TestCase):
    """#2892 ক্যাটাগরি ৯: merged PR branch-signal-only (body-তে explicit marker নেই) →
    review ফাইন্ডিং; এই ইস্যুর জন্য close/ref intent থাকলে অন্য ক্যাটাগরি — ডুপ্লিকেট নয়;
    auto-close কখনোই নয় (fail-closed চুক্তি)।"""

    def setUp(self):
        self.now = T0 + timedelta(hours=2)

    def _cat(self, rep):
        return [x for x in rep["findings"] if x["category"] == "merged_work_no_closing_ref"]

    def test_merged_branch_signal_only_pr_is_review_finding(self):
        rep = reconcile(
            [_issue(10, labels=("status:unclaimed",))],
            [_pr(20, body="কোনো explicit marker নেই", state="closed", merged=True,
                 branch="agent/10-solo")],
            now=self.now,
        )
        f = self._cat(rep)
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["severity"], "review")
        self.assertEqual(f[0]["status"], "no-closing-ref")
        self.assertEqual(f[0]["evidence"]["merged_pr"], 20)
        self.assertEqual(f[0]["evidence"]["head_ref"], "agent/10-solo")
        self.assertEqual(f[0]["evidence"]["branch_signal"], [10])
        self.assertIsNone(f[0]["auto_action"])  # fail-closed চুক্তি: রিপোর্টার লেখে না

    def test_full_close_intent_not_duplicated(self):
        rep = reconcile(
            [_issue(10)],
            [_pr(20, body="Closes #10", state="closed", merged=True, branch="agent/10-a")],
            now=self.now,
        )
        self.assertEqual(self._cat(rep), [])

    def test_partial_refs_intent_not_duplicated(self):
        rep = reconcile(
            [_issue(10)],
            [_pr(20, body="Refs #10", state="closed", merged=True, branch="agent/10-a")],
            now=self.now,
        )
        self.assertEqual(self._cat(rep), [])

    def test_close_intent_for_other_issue_still_flags_branch_parent(self):
        # body Closes #555 + branch agent/10-orphan → 10-এর কাজ merged হলেও কোনো intent 10-এ নেই
        rep = reconcile(
            [_issue(10)],
            [_pr(20, body="Closes #555", state="closed", merged=True, branch="agent/10-orphan")],
            now=self.now,
        )
        f = self._cat(rep)
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["issue"], 10)

    def test_closed_issue_silent(self):
        rep = reconcile(
            [_issue(10, state="closed")],
            [_pr(20, body="no markers", state="closed", merged=True, branch="agent/10-x")],
            now=self.now,
        )
        self.assertEqual(self._cat(rep), [])

    def test_open_branch_signal_pr_not_reported(self):
        # খোলা PR branch-signal → এই ক্যাটাগরি নয় (label-drift ই সঠিক ক্যাটাগরি)
        rep = reconcile(
            [_issue(10)],
            [_pr(20, body="no markers", branch="agent/10-wip")],
            now=self.now,
        )
        self.assertEqual(self._cat(rep), [])



class TestCliFixtures(unittest.TestCase):
    """Fixture bundle দিয়ে প্রকৃত CLI রান — json/text ফরম্যাট ও --strict exit code।"""

    def setUp(self):
        self.script = SCRIPTS_CI / "issue_lifecycle_reconciliation.py"
        self.issues = str(FIXTURES / "issues.json")
        self.prs = str(FIXTURES / "prs.json")
        self.comments = str(FIXTURES / "comments_by_issue.json")
        self.events = str(FIXTURES / "events_by_issue.json")
        self.mirrors = str(FIXTURES / "mirror_pairs.json")

    def _run(self, *extra):
        cmd = [sys.executable, str(self.script), "--issues", self.issues,
               "--prs", self.prs, "--comments", self.comments,
               "--events", self.events, "--mirror-pairs", self.mirrors,
               "--now", "2026-11-01T01:00:00Z", *extra]
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")

    def test_cli_json_report_has_all_categories(self):
        r = self._run("--format", "json")
        self.assertEqual(r.returncode, 0, r.stderr)
        rep = json.loads(r.stdout)
        self.assertEqual(rep["mode"], "dry-run")
        for cat in ("merged_work_open_issue", "open_pr_label_drift",
                    "stale_claim_release_candidate", "claim_conflict_review",
                    "reopened_after_merge", "bot_delivery_order_anomaly",
                    "mirror_state_conflict", "title_only_linkage",
                    "merged_work_no_closing_ref"):
            self.assertIn(cat, rep["counts"], f"missing category: {cat}")

    def test_cli_text_report_lists_findings(self):
        r = self._run("--format", "text")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("dry-run", r.stdout)
        self.assertIn("issue=", r.stdout)

    def test_cli_strict_exits_one_on_review_findings(self):
        r = self._run("--strict")
        self.assertEqual(r.returncode, 1)

    def test_missing_required_args_errors(self):
        cmd = [sys.executable, str(self.script)]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
        self.assertNotEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
