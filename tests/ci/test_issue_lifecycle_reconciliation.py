#!/usr/bin/env python3
"""Issue lifecycle reconciliation — hermetic tests (#2119 / public#918).

Two layers, same file:
  UNIT      — reconcile() ক্যাটাগরি ম্যাট্রিক্স + linkage আইন (explicit-only) +
              read-only চুক্তি (প্রতিটি finding-এ auto_action=None)। শূন্য নেটওয়ার্ক।
  CLI       — fixture bundle দিয়ে subprocess রান (json+text, --strict exit-code)।

#2892 কেস: নতুন ক্যাটাগরি ``merged_work_no_closing_ref`` — branch-signal-only merged PR রিভিউ-প্রম্পট।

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

    def test_merged_branch_only_pr_without_closing_ref_is_review(self):
        # #2892: merged PR + branch-signal (agent/10-a), বডিতে কোনো marker নেই → review ফাইন্ডিং
        rep = reconcile(
            [_issue(10)],
            [_pr(20, title="fix(#10)", body="কোনো marker নেই", state="closed", merged=True,
                branch="agent/10-a")],
            now=self.now,
        )
        f = [x for x in rep["findings"] if x["category"] == "merged_work_no_closing_ref"]
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["status"], "no-closing-ref")
        self.assertEqual(f[0]["severity"], "review")
        self.assertIsNone(f[0]["auto_action"])  # read-only চুক্তি অপরিবর্তিত
        self.assertTrue(f[0]["evidence"]["title_marker_only"])
        self.assertEqual(f[0]["evidence"]["branch"], "agent/10-a")

    def test_branch_without_title_marker_still_flagged(self):
        # title-মার্কার না থাকলেও branch-signal একাই review-প্রম্পট দেয় (সিদ্ধান্ত নয়)
        rep = reconcile(
            [_issue(10)],
            [_pr(20, title="chore", body="nothing relevant", state="closed", merged=True,
                branch="agent/10-cleanup")],
            now=self.now,
        )
        f = [x for x in rep["findings"] if x["category"] == "merged_work_no_closing_ref"]
        self.assertEqual(len(f), 1)
        self.assertFalse(f[0]["evidence"]["title_marker_only"])

    def test_refs_body_pr_not_double_flagged_as_branch_only(self):
        # বডিতে Refs থাকলে partial-intent ক্যাটাগরিতেই যায় — নতুন ক্যাটাগরিতে ডুপ্লিকেট নয়
        rep = reconcile(
            [_issue(10)],
            [_pr(20, body="Refs #10", state="closed", merged=True, branch="agent/10-a")],
            now=self.now,
        )
        cats = {x["category"] for x in rep["findings"]}
        self.assertNotIn("merged_work_no_closing_ref", cats)
        self.assertIn("merged_work_open_issue", cats)

    def test_unmerged_or_closed_issue_branch_only_not_flagged(self):
        # খোলা (unmerged) PR branch-signal হলে ফ্ল্যাগ নয়; বন্ধ ইস্যুও নয়
        rep = reconcile(
            [_issue(10), _issue(11, state="closed")],
            [_pr(20, title="fix(#10)", body="x", state="open", branch="agent/10-a"),
             _pr(21, title="fix(#11)", body="x", state="closed", merged=True, branch="agent/11-a")],
            now=self.now,
        )
        cats = {x["category"] for x in rep["findings"]}
        self.assertNotIn("merged_work_no_closing_ref", cats)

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


class TestPushFileBlobDamage(unittest.TestCase):
    """#2911 কেস: push_file base64 double-encode-এ ধ্বংস হওয়া branch-ফাইল শনাক্তকরণ।

    আকৃতি-আইন: line_count<=2 && size_bytes>=4096 (main_line_count জানা থাকলে ≥১০)।
    বাস্তব-প্রমাণ: agent/2892-merged-no-closing-ref-review-এর ৪ কমিটে ফাইল
    এক-লাইনের blob হয়ে গিয়েছিল (নেট −১০১৯ লাইন)।
    """

    def setUp(self):
        self.now = T0 + timedelta(hours=2)

    def test_blob_shaped_file_is_review_finding(self):
        bf = [{"branch": "agent/901-fix", "path": "ops/ci/x.py",
               "line_count": 1, "size_bytes": 49152}]
        rep = reconcile([_issue(901)], [], branch_files=bf, now=self.now)
        f = [x for x in rep["findings"] if x["category"] == "push_file_blob_damage"]
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["severity"], "review")
        self.assertEqual(f[0]["status"], "suspected-base64-blob")
        self.assertIsNone(f[0]["auto_action"])  # read-only চুক্তি অপরিবর্তিত
        self.assertEqual(f[0]["issue"], 901)  # branch-signal থেকে ইস্যু-নম্বর বের করা
        self.assertEqual(f[0]["evidence"]["branch"], "agent/901-fix")

    def test_plain_multiline_file_never_flagged(self):
        bf = [{"branch": "agent/901-fix", "path": "ops/ci/x.py",
               "line_count": 210, "size_bytes": 8192}]
        rep = reconcile([_issue(901)], [], branch_files=bf, now=self.now)
        cats = {x["category"] for x in rep["findings"]}
        self.assertNotIn("push_file_blob_damage", cats)

    def test_small_file_never_flagged(self):
        bf = [{"branch": "agent/901-fix", "path": "config/tiny.json",
               "line_count": 1, "size_bytes": 512}]
        rep = reconcile([_issue(901)], [], branch_files=bf, now=self.now)
        cats = {x["category"] for x in rep["findings"]}
        self.assertNotIn("push_file_blob_damage", cats)

    def test_main_line_count_guard_blocks_false_positive(self):
        # main-এও এক-লাইন হলে প্রমাণ নয় — ফাইলটি সত্যিই ছোট/এক-লাইন-জাতীয়
        bf = [{"branch": "agent/901-fix", "path": "ops/ci/x.py",
               "line_count": 1, "size_bytes": 8192, "main_line_count": 1}]
        rep = reconcile([_issue(901)], [], branch_files=bf, now=self.now)
        cats = {x["category"] for x in rep["findings"]}
        self.assertNotIn("push_file_blob_damage", cats)

    def test_main_line_count_healthy_still_flagged(self):
        # main-এ ২১০ লাইন আছে, ব্রাঞ্চে ১ লাইন + ২১KB → ডাবল-encode প্রমাণ
        bf = [{"branch": "fix/901-y", "path": "ops/ci/x.py",
               "line_count": 1, "size_bytes": 21504, "main_line_count": 210}]
        rep = reconcile([_issue(901)], [], branch_files=bf, now=self.now)
        f = [x for x in rep["findings"] if x["category"] == "push_file_blob_damage"]
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["evidence"]["main_line_count"], 210)

    def test_no_branch_files_input_means_silent_category(self):
        # ইনপুট ঐচ্ছিক — না দিলে ক্যাটাগরি নীরব (প্রমাণ ছাড়া সিদ্ধান্ত নয়)
        rep = reconcile([_issue(901)], [], now=self.now)
        cats = {x["category"] for x in rep["findings"]}
        self.assertNotIn("push_file_blob_damage", cats)

    def test_branch_without_issue_number_uses_zero_sentinel(self):
        bf = [{"branch": "arena/xyz-supremeai", "path": "ops/ci/x.py",
               "line_count": 1, "size_bytes": 8192}]
        rep = reconcile([], [], branch_files=bf, now=self.now)
        f = [x for x in rep["findings"] if x["category"] == "push_file_blob_damage"]
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["issue"], 0)


class TestCliFixtures(unittest.TestCase):
    """Fixture bundle দিয়ে প্রকৃত CLI রান — json/text ফরম্যাট ও --strict exit code।"""

    def setUp(self):
        self.script = SCRIPTS_CI / "issue_lifecycle_reconciliation.py"
        self.issues = str(FIXTURES / "issues.json")
        self.prs = str(FIXTURES / "prs.json")
        self.comments = str(FIXTURES / "comments_by_issue.json")
        self.events = str(FIXTURES / "events_by_issue.json")
        self.mirrors = str(FIXTURES / "mirror_pairs.json")
        self.branch_files = str(FIXTURES / "branch_files.json")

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
        for cat in ("merged_work_open_issue", "merged_work_no_closing_ref",
                    "open_pr_label_drift",
                    "stale_claim_release_candidate", "claim_conflict_review",
                    "reopened_after_merge", "bot_delivery_order_anomaly",
                    "mirror_state_conflict", "title_only_linkage"):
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

    def test_cli_branch_files_flags_blob_damage(self):
        # #2911: --branch-files ইনপুটে blob-আকৃতির ফাইল review-ফাইন্ডিং হয় (CLI-পথ)
        r = self._run("--format", "text", "--branch-files", self.branch_files)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("push_file_blob_damage", r.stdout)
        self.assertIn("suspected-base64-blob", r.stdout)

    def test_cli_json_flag_matches_format_json(self):
        a = self._run("--format", "json")
        b = self._run("--json")
        self.assertEqual(a.returncode, 0, a.stderr)
        self.assertEqual(b.returncode, 0, b.stderr)
        self.assertEqual(json.loads(a.stdout), json.loads(b.stdout))


if __name__ == "__main__":
    unittest.main()
