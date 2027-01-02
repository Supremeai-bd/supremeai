"""Offline #1435 state/clock/transport/race/wiring contracts; no live gh calls."""
from __future__ import annotations

import copy
import json
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest
import urllib.error
import unittest
from nightly_ops_support import nightly_text  # noqa: E402 — split nightly workflow loader

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("issue_lifecycle", ROOT / "infra/mcp-control-plane/sidecars/issue_lifecycle.py")
life = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(life)
REPO, PUBLIC = life.REPOS
NOW = life.stamp("2026-12-02T12:30:00Z")


def issue(state_labels=(), **kw):
    return {"number": 1435, "state": "open", "body": "", "labels": list(state_labels),
            "assignees": [], "updated_at": "2026-12-02T12:00:00Z", **kw}


def claim_event(ts="2026-12-02T12:00:00Z"):
    return {"event": "labeled", "label": {"name": "status:claimed"}, "created_at": ts}


class FakeAPI:
    def __init__(self, value=None, prs=None, merged=None):
        self.value = value or issue(["status:claimed", "P1-high", "hold:needs-fix"])
        self.linked = prs or {}
        self.merged = merged or {}
        self.writes = []
        self.events = [claim_event()]
        self.comments = []
        self.fail_prs = False
        self.fail_write = False
        self.fail_comment = False
        self.pr_calls = 0
        self.merged_calls = 0
        self.race_pr = False
        self.race_claim = False
        self.race_merged = False
        self.clock_calls = 0

    def ensure_labels(self, repo):
        pass

    def prs(self, repo):
        self.pr_calls += 1
        if self.fail_prs:
            raise RuntimeError("unknown PR evidence")
        return {1435: {42}} if self.race_pr and self.pr_calls > 1 else self.linked

    def merged_prs(self, repo):
        # বাংলা মন্তব্য (#2847): merged-PR প্রমাণ মক — race_merged তে দ্বিতীয় পাঠে প্রমাণ গায়েব।
        self.merged_calls += 1
        if self.fail_prs:
            raise RuntimeError("unknown PR evidence")
        if self.race_merged and self.merged_calls > 1:
            return {}
        return copy.deepcopy(self.merged)

    def issue(self, repo, number):
        return copy.deepcopy(self.value)

    def clock(self, repo, item, now):
        self.clock_calls += 1
        if self.race_claim and self.clock_calls > 1:
            return NOW
        return life.claim_clock(item, self.events, self.comments, now)

    def call(self, path, *, method="GET", payload=None, pages=False):
        if method == "GET":
            if "/events?" in path:
                return copy.deepcopy(self.events)
            if "/comments?" in path:
                return copy.deepcopy(self.comments)
            return [copy.deepcopy(self.value)]
        if self.fail_write or (self.fail_comment and path.endswith("/comments")):
            raise RuntimeError("write failed")
        self.writes.append((method, path, copy.deepcopy(payload)))
        if method == "PATCH":
            if life.PENDING_NOTE in payload.get("labels", []) and life.PENDING_NOTE not in self.value["labels"]:
                self.events.append({"event": "labeled", "label": {"name": life.PENDING_NOTE}, "created_at": life.iso(NOW)})
            self.value.update(copy.deepcopy(payload))
        elif method == "POST":
            self.comments.append({**payload, "created_at": life.iso(NOW)})
        elif method == "DELETE":
            self.value["labels"] = [x for x in self.value["labels"] if x != life.PENDING_NOTE]
        return {}


class StateTests(unittest.TestCase):
    def test_new_issue_defaults_and_non_state_labels_preserved(self):
        result = life.plan(issue(["area:ci", "P1-high"]), REPO, set(), None, NOW)
        self.assertEqual(set(result["labels"]), {"area:ci", "P1-high", "status:unclaimed", "no-pr"})

    def test_exclusive_pairs_all_combinations(self):
        managed = sorted(life.MANAGED)
        for mask in range(1 << len(managed)):
            current = {name for bit, name in enumerate(managed) if mask & (1 << bit)}
            for prs in [set(), {42}]:
                for clock in [None, NOW, NOW - life.TTL]:
                    result = life.plan(issue(current), REPO, prs, clock, NOW)
                    result_labels = set(result["labels"])
                    self.assertEqual(len(result_labels & {"status:claimed", "status:unclaimed"}), 1)
                    self.assertEqual(len(result_labels & {"has-pr", "no-pr"}), 1)
                    self.assertNotIn("status:in-progress", result_labels)
                    again = life.plan(issue(result_labels), REPO, prs, clock, NOW)
                    self.assertEqual(again["labels"], result["labels"])

    def test_exact_30m_expires_no_pr(self):
        for seconds, expected in [(1799, False), (1800, True), (1801, True)]:
            result = life.plan(issue(["status:claimed"]), REPO, set(), NOW - life.timedelta(seconds=seconds), NOW)
            self.assertEqual(result["expire"], expected)

    def test_linked_pr_protects_old_foreign_claim(self):
        result = life.plan(issue(["status:claimed", "no-pr"]), REPO, {42}, NOW - life.TTL, NOW)
        self.assertFalse(result["expire"])
        self.assertEqual(set(result["labels"]), {"status:claimed", "has-pr"})

    def test_unknown_clock_does_not_release(self):
        self.assertFalse(life.plan(issue(["status:claimed"]), REPO, set(), None, NOW)["expire"])

    def test_closed_issue_clears_operational_labels_without_close_action(self):
        result = life.plan(issue(["has-pr", "status:claimed", "P1-high"], state="closed"), REPO, set(), None, NOW)
        self.assertEqual(result["labels"], ["P1-high"])
        self.assertNotIn("state", result)

    def test_ledgers_and_cross_repo_mirrors_are_not_reset(self):
        for item in [issue(number=966), issue(["type:ledger"]),
                     issue(body=f"<!-- cross-repo-sync:pair=x,src={PUBLIC}#518,peer={REPO}#1435 -->")]:
            self.assertTrue(life.plan(item, REPO, set(), None, NOW)["skip"])


class ClockTests(unittest.TestCase):
    def test_unrelated_issue_update_does_not_renew(self):
        item = issue(["status:claimed"], updated_at=life.iso(NOW))
        self.assertEqual(life.claim_clock(item, [claim_event()], [], NOW), NOW - life.TTL)

    def test_latest_assignment_and_reclaim_win(self):
        item = issue(["status:claimed"], assignees=[{"login": "agent"}])
        events = [claim_event(), {"event": "assigned", "assignee": {"login": "agent"}, "created_at": life.iso(NOW)}]
        self.assertEqual(life.claim_clock(item, events, [], NOW), NOW)

    def test_renewal_marker_extends_but_branch_push_does_not(self):
        body = "<!-- atomic-claim:issue=1435,agent=a,ts=2026-12-02T12:25:00Z,ttl=30m -->"
        comments = [{"body": body, "created_at": "2026-12-02T12:25:00Z"}]
        self.assertEqual(life.claim_clock(issue(["status:claimed"]), [claim_event()], comments, NOW),
                         life.stamp("2026-12-02T12:25:00Z"))

    def test_release_marker_ends_marker_epoch(self):
        comments = [
            {"body": "<!-- atomic-claim:issue=1435,agent=a,ts=2026-12-02T12:00:00Z,ttl=30m -->", "created_at": "2026-12-02T12:00:00Z"},
            {"body": "<!-- atomic-claim-release:issue=1435,agent=a,ts=2026-12-02T12:05:00Z -->", "created_at": "2026-12-02T12:05:00Z"}]
        self.assertIsNone(life.claim_clock(issue(["status:claimed"]), [], comments, NOW))

    def test_malformed_future_and_naive_clock_fail_safe(self):
        self.assertIsNone(life.claim_clock(issue(["status:claimed"]), [claim_event("2027-01-01T00:00:00Z")], [], NOW))
        with self.assertRaises(ValueError):
            life.claim_clock(issue(["status:claimed"]), [claim_event("bad")], [], NOW)
        with self.assertRaises(ValueError):
            life.stamp("2026-12-02T12:00:00")


class VerifiedFixTests(unittest.TestCase):
    """#3281: verified-fix মার্কার গ্রেস-পার হলে advisory লেবেল — লেবেল-কেবল, কখনো close নয়।"""

    def marker(self, number=1435, commit="abc1234", created="2026-12-02T12:00:00Z"):
        return {"body": f"<!-- verified-fix:issue={number},commit={commit} -->", "created_at": created}

    def test_note_added_after_grace_on_unclaimed_no_pr(self):
        result = life.plan(issue(["status:unclaimed", "no-pr"]), REPO, set(), None, NOW, verified=True)
        self.assertIn(life.VERIFIED_NOTE, result["labels"])

    def test_note_requires_no_open_pr(self):
        result = life.plan(issue(["status:unclaimed", "no-pr"]), REPO, {42}, None, NOW, verified=True)
        self.assertNotIn(life.VERIFIED_NOTE, result["labels"])

    def test_note_discarded_when_claimed(self):
        result = life.plan(issue(["status:claimed", "no-pr", life.VERIFIED_NOTE]), REPO, set(), None, NOW)
        self.assertNotIn(life.VERIFIED_NOTE, result["labels"])
        self.assertIn("status:claimed", result["labels"])

    def test_note_discarded_when_open_pr_exists(self):
        result = life.plan(issue(["status:unclaimed", "has-pr", life.VERIFIED_NOTE]), REPO, {42}, None, NOW)
        self.assertNotIn(life.VERIFIED_NOTE, result["labels"])

    def test_note_stripped_from_closed_and_settling_issues(self):
        closed = life.plan(issue(["status:unclaimed", life.VERIFIED_NOTE], state="closed"), REPO, set(), None, NOW)
        settling = life.plan(issue(["status:unclaimed", life.VERIFIED_NOTE]), REPO, set(), None, NOW, merged_refs={7})
        self.assertNotIn(life.VERIFIED_NOTE, closed["labels"])
        self.assertNotIn(life.VERIFIED_NOTE, settling["labels"])
        self.assertTrue(settling["close"])

    def test_plan_is_idempotent_with_note(self):
        first = life.plan(issue(["status:unclaimed", "no-pr"]), REPO, set(), None, NOW, verified=True)
        again = life.plan(issue(first["labels"]), REPO, set(), None, NOW, verified=True)
        self.assertEqual(again["labels"], first["labels"])

    def test_verified_age_uses_newest_server_clock_and_issue_number(self):
        old = self.marker(created=life.iso(NOW - life.VERIFIED_GRACE - life.timedelta(hours=2)))
        new = self.marker(created=life.iso(NOW - life.timedelta(hours=1)))
        age = life.verified_age([old, new, self.marker(number=999)], 1435, NOW)
        self.assertEqual(age, life.timedelta(hours=1))

    def test_verified_age_ignores_other_issue_future_and_missing(self):
        self.assertIsNone(life.verified_age([self.marker(number=999)], 1435, NOW))
        future = self.marker(created=life.iso(NOW + life.timedelta(hours=1)))
        self.assertIsNone(life.verified_age([future], 1435, NOW))
        self.assertIsNone(life.verified_age([], 1435, NOW))

    def test_marker_regex_shape(self):
        self.assertIsNotNone(life.VERIFIED.search("x <!-- verified-fix:issue=3279,commit=fc0b3acb123 --> y"))
        self.assertIsNone(life.VERIFIED.search("<!-- verified-fix:issue=3279,commit=NOTHEX -->"))
        self.assertIsNone(life.VERIFIED.search("<!-- verified-fix:issue=3279 -->"))

    def test_reconcile_applies_note_only_after_grace(self):
        api = FakeAPI(value=issue(["status:unclaimed", "no-pr"]))
        api.comments = [self.marker(created=life.iso(NOW - life.VERIFIED_GRACE - life.timedelta(minutes=1)))]
        life.reconcile(api, REPO, NOW, True)
        patched = [w for w in api.writes if w[0] == "PATCH"]
        self.assertTrue(patched and life.VERIFIED_NOTE in patched[0][2]["labels"])
        # বাংলা মন্তব্য: গ্রেস-ভেতরে কোনো পরিবর্তন নেই — কোনো PATCH নয় (zero-noise)।
        api2 = FakeAPI(value=issue(["status:unclaimed", "no-pr"]))
        api2.comments = [self.marker(created=life.iso(NOW - life.timedelta(hours=1)))]
        life.reconcile(api2, REPO, NOW, True)
        self.assertFalse([w for w in api2.writes if w[0] == "PATCH"])

    def test_reconcile_does_not_fetch_comments_for_claimed_or_settling(self):
        api = FakeAPI()  # claimed default — comment পাঠই হবে না
        life.reconcile(api, REPO, NOW, True)
        patched = [w for w in api.writes if w[0] == "PATCH"]
        self.assertTrue(patched and life.VERIFIED_NOTE not in patched[0][2]["labels"])
        settling = FakeAPI(value=issue(["status:unclaimed", "no-pr"]), merged={1435: {7}})
        life.reconcile(settling, REPO, NOW, True)
        self.assertTrue(all(w[0] != "PATCH" or life.VERIFIED_NOTE not in w[2]["labels"] for w in settling.writes))


class ApplyTests(unittest.TestCase):
    def test_dry_run_never_writes(self):
        api = FakeAPI()
        life.reconcile(api, REPO, NOW)
        self.assertEqual(api.writes, [])

    def test_expiry_labels_then_one_audit_note_and_no_repeat(self):
        api = FakeAPI()
        result = life.reconcile(api, REPO, NOW, True)
        self.assertTrue(result[0]["applied"])
        self.assertEqual([x[0] for x in api.writes], ["PATCH", "POST", "DELETE"])
        self.assertEqual(set(api.writes[0][2]["labels"]), {"status:unclaimed", "no-pr", "P1-high", "hold:needs-fix", life.PENDING_NOTE})
        self.assertIn("atomic-claim-expiry:issue=1435", api.writes[1][2]["body"])
        life.reconcile(api, REPO, NOW, True)
        self.assertEqual(len(api.writes), 3)

    def test_assignee_lock_removed_in_same_patch(self):
        api = FakeAPI(issue(["status:claimed"], assignees=[{"login": "agent"}]))
        life.reconcile(api, REPO, NOW, True)
        self.assertEqual(api.writes[0][2]["assignees"], [])

    def test_unknown_pr_inventory_or_label_write_aborts_without_false_note(self):
        for attr in ["fail_prs", "fail_write"]:
            api = FakeAPI()
            setattr(api, attr, True)
            with self.assertRaises(RuntimeError):
                life.reconcile(api, REPO, NOW, True)
            self.assertEqual(api.writes, [])

    def test_note_failure_is_an_error_not_a_fake_success(self):
        api = FakeAPI()
        api.fail_comment = True
        with self.assertRaises(RuntimeError):
            life.reconcile(api, REPO, NOW, True)
        self.assertEqual(len(api.writes), 1)
        self.assertIn(life.PENDING_NOTE, api.value["labels"])
        api.fail_comment = False
        life.reconcile(api, REPO, NOW, True)
        self.assertNotIn(life.PENDING_NOTE, api.value["labels"])
        self.assertEqual([x[0] for x in api.writes], ["PATCH", "POST", "DELETE"])

    def test_new_claim_before_audit_retry_is_preserved(self):
        api = FakeAPI()
        api.fail_comment = True
        with self.assertRaises(RuntimeError):
            life.reconcile(api, REPO, NOW, True)
        api.fail_comment = False
        api.value["labels"] = ["status:claimed", "no-pr", life.PENDING_NOTE]
        api.events.append(claim_event(life.iso(NOW + life.timedelta(minutes=1))))
        life.reconcile(api, REPO, NOW + life.timedelta(minutes=2), True)
        self.assertIn("status:claimed", api.value["labels"])
        self.assertIn("through=2026-12-02T12:00:00Z", api.comments[-1]["body"])

    def test_new_pr_or_renewal_during_expiry_aborts_release(self):
        for attr in ["race_pr", "race_claim"]:
            api = FakeAPI()
            setattr(api, attr, True)
            result = life.reconcile(api, REPO, NOW, True)
            self.assertEqual(api.writes, [])
            self.assertEqual(result[0]["reason"], "concurrent-change-retry")

    def test_missing_labels_do_not_erase_an_active_foreign_marker(self):
        api = FakeAPI(issue())
        api.comments = [{"body": "<!-- atomic-claim:issue=1435,agent=foreign,ts=2026-12-02T12:25:00Z,ttl=30m -->",
                         "created_at": "2026-12-02T12:25:00Z"}]
        life.reconcile(api, REPO, NOW, True)
        self.assertIn("status:claimed", api.value["labels"])
        self.assertNotIn("status:unclaimed", api.value["labels"])

    def test_pr_close_or_removed_reference_restores_no_pr(self):
        api = FakeAPI(issue(["has-pr", "status:unclaimed"]))
        life.reconcile(api, REPO, NOW, True)
        self.assertEqual(set(api.writes[0][2]["labels"]), {"no-pr", "status:unclaimed"})


class MergedSettlementTests(unittest.TestCase):
    """বাংলা মন্তব্য (#2847): merged-PR closing-ref → খোলা ইস্যু সেটল; খোলা PR থাকলে কখনো নয়।"""

    def test_merged_closing_ref_plans_close_and_clears_state_labels(self):
        result = life.plan(issue(["status:claimed", "has-pr", "P1-high"]), REPO, set(), None, NOW, merged_refs={42})
        self.assertTrue(result["close"])
        self.assertEqual(result["reason"], "merged-pr-closing-ref")
        self.assertEqual(set(result["labels"]), {"P1-high"})
        self.assertEqual(result["merged_prs"], [42])

    def test_open_pr_blocks_settlement_even_with_merged_ref(self):
        result = life.plan(issue(["status:claimed", "has-pr"]), REPO, {77}, None, NOW, merged_refs={42})
        self.assertNotIn("close", result)
        self.assertEqual(set(result["labels"]), {"status:claimed", "has-pr"})

    def test_merged_settlement_closes_with_note_then_idempotent(self):
        api = FakeAPI(issue(["status:claimed", "has-pr"]), merged={1435: {42}})
        result = life.reconcile(api, REPO, NOW, True)
        self.assertTrue(result[0]["applied"])
        self.assertEqual(result[0]["reason"], "merged-pr-closing-ref")
        # বাংলা মন্তব্য: চুক্তি — কমেন্ট-মার্কার আগে, তারপর PATCH state=closed।
        self.assertEqual([x[0] for x in api.writes], ["POST", "PATCH"])
        self.assertEqual(api.writes[1][2]["state"], "closed")
        self.assertIn("lifecycle-completed:issue=1435,pr=42", api.writes[0][2]["body"])
        self.assertEqual(api.value["state"], "closed")
        before = len(api.writes)
        life.reconcile(api, REPO, NOW, True)
        self.assertEqual(len(api.writes), before)

    def test_merged_settlement_race_rechecks_evidence(self):
        api = FakeAPI(issue(["status:claimed", "has-pr"]), merged={1435: {42}})
        api.race_merged = True
        result = life.reconcile(api, REPO, NOW, True)
        self.assertEqual(api.writes, [])
        self.assertEqual(result[0]["reason"], "concurrent-change-retry")

    def test_failed_note_leaves_no_false_close(self):
        api = FakeAPI(issue(["status:claimed", "has-pr"]), merged={1435: {42}})
        api.fail_comment = True
        with self.assertRaises(RuntimeError):
            life.reconcile(api, REPO, NOW, True)
        # বাংলা মন্তব্য: কমেন্ট-ব্যর্থতায় PATCH state=closed আর যায় না — ইস্যু খোলাই থাকে।
        self.assertEqual(api.value.get("state", "open"), "open")
        self.assertEqual(len(api.writes), 0)


class MergedCommitSettleTests(unittest.TestCase):
    """বাংলা মন্তব্য (#3025): মার্জড PR-এর commit-message-এ standalone closing-keyword —
    GitHub-এর default-branch auto-close সিমান্টিকসের সমতুল্য settlement প্রমাণ (same-repo কেবল);
    Refs/bare mention আগের মতোই নয়, commit-page ট্রাঙ্কেশনে fail-closed।"""

    def _api(self, private_merged=None):
        class API(life.GitHub):
            def __init__(self):
                pass
            def _open_prs(self, repo):
                return []
            def _merged_prs(self, repo):
                return [] if repo == PUBLIC else (private_merged or [])
            def issue(self, repo, number):
                return issue()
        return API()

    def test_commit_message_standalone_closes_settles(self):
        nodes = [{"number": 42, "body": "Refs #1435", "closingIssuesReferences": {"nodes": []},
                  "commits": {"pageInfo": {"hasNextPage": False}, "nodes": [
                      {"commit": {"message": "fix(sidecar): tier writer (Refs #1435)\n\nCloses #1435"}}]}}]
        self.assertEqual(self._api(nodes).merged_prs(REPO), {1435: {42}})

    def test_refs_mention_and_prose_never_settle(self):
        nodes = [{"number": 42, "body": "", "closingIssuesReferences": {"nodes": []},
                  "commits": {"pageInfo": {"hasNextPage": False}, "nodes": [
                      {"commit": {"message": "fix(sidecar): work (Refs #1435)\n\nrelated, closes later in prose"}}]}}]
        self.assertEqual(self._api(nodes).merged_prs(REPO), {})

    def test_truncated_commit_page_is_fail_closed(self):
        nodes = [{"number": 42, "body": "", "closingIssuesReferences": {"nodes": []},
                  "commits": {"pageInfo": {"hasNextPage": True}, "nodes": [
                      {"commit": {"message": "Closes #1435"}}]}}]
        self.assertEqual(self._api(nodes).merged_prs(REPO), {})

    def test_cross_repo_commit_keyword_is_not_settlement(self):
        # বাংলা: GitHub commit-message auto-close same-repo কেবল — cross-repo উল্লেখ প্রমাণ নয়।
        nodes = [{"number": 42, "body": "", "closingIssuesReferences": {"nodes": []},
                  "commits": {"pageInfo": {"hasNextPage": False}, "nodes": [
                      {"commit": {"message": f"fix: relay\n\nCloses {PUBLIC}#518"}}]}}]
        self.assertEqual(self._api(nodes).merged_prs(REPO), {})

    def test_https_same_repo_commit_closes_settle(self):
        nodes = [{"number": 42, "body": "", "closingIssuesReferences": {"nodes": []},
                  "commits": {"pageInfo": {"hasNextPage": False}, "nodes": [
                      {"commit": {"message": f"fix: relay\n\nFixes https://github.com/{REPO}/issues/1435"}}]}}]
        self.assertEqual(self._api(nodes).merged_prs(REPO), {1435: {42}})

    def test_missing_commits_field_keeps_existing_settlement_only(self):
        # বাংলা: commits ক্ষেত্র নেই এমন নোডে আগের closing-ref পথই একমাত্র প্রমাণ — আচরণ অপরিবর্তিত।
        nodes = [{"number": 42, "body": "", "closingIssuesReferences": {"nodes": []}}]
        self.assertEqual(self._api(nodes).merged_prs(REPO), {})

    def test_open_pr_path_never_reads_commit_signal(self):
        # বাংলা: has-pr লেবেলের জন্য commit-message সংকেত নয় — খোলা PR-পথ আগের চুক্তিতেই থাকে।
        class API(life.GitHub):
            def _open_prs(self, repo):
                return [] if repo == PUBLIC else [{"number": 42, "body": "",
                    "closingIssuesReferences": {"nodes": []},
                    "commits": {"pageInfo": {"hasNextPage": False}, "nodes": [
                        {"commit": {"message": "Closes #1435"}}]}}]
            def _merged_prs(self, repo):
                return []
            def issue(self, repo, number):
                return issue()
        self.assertEqual(API().prs(REPO), {})


class ReferenceAndTransportTests(unittest.TestCase):
    def test_only_intentional_work_links_count(self):
        body = ("Closes #1435\nRefs #892\nDepends on #99\nSee #88\n"
                "```\nCloses #77\n```\n<!-- Closes #66 -->\n"
                f"Fixes https://github.com/{REPO}/issues/1051\n"
                f"Refs {PUBLIC}#518\n")
        self.assertEqual(life.work_refs(body, REPO), {1435, 892, 1051})
        self.assertEqual(life.work_refs(body, PUBLIC, REPO), {518})

    def test_api_never_turns_unknown_into_empty(self):
        class Response:
            headers = {}
            def __init__(self, body):
                self.body = body
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
            def read(self):
                return self.body
        for body in [b'{}', b'not json']:
            # বাংলা মন্তব্য: B023 — default-arg binding; opener একই iteration-এ synchronously ডাকা হয়, তাই behavior অপরিবর্তিত।
            api = life.GitHub(token="offline-test-token", opener=lambda *a, _body=body, **k: Response(_body))
            with self.assertRaises(ValueError):
                api.call("test", pages=True)

    def test_native_http_pages_without_gh_and_credentials_never_enter_url(self):
        urls = []
        class Response:
            def __init__(self, body, link=""):
                self.body, self.headers = body, {"Link": link}
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
            def read(self):
                return self.body
        def opener(request, **kwargs):
            urls.append(request.full_url)
            self.assertEqual(request.get_header("Authorization"), "Bearer offline-test-token")
            if len(urls) == 1:
                return Response(b'[{"number":1}]', '<https://api.github.com/test?page=2>; rel="next"')
            return Response(b'[{"number":2}]')
        api = life.GitHub(token="offline-test-token", opener=opener)
        self.assertEqual(api.call("test", pages=True), [{"number": 1}, {"number": 2}])
        self.assertTrue(all("offline-test-token" not in url for url in urls))
        api.opener = lambda *a, **k: Response(b'[]', '<https://untrusted.invalid/next>; rel="next"')
        with self.assertRaises(ValueError):
            api.call("test", pages=True)

    def test_graphql_failure_is_not_zero_prs(self):
        class Response:
            headers = {}
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
            def read(self):
                return b'{"errors":[{"message":"denied"}]}'
        api = life.GitHub(token="offline-test-token", opener=lambda *a, **k: Response())
        with self.assertRaises(RuntimeError):
            api.prs(REPO)

    def test_open_pr_cursor_pages_and_child_truncation(self):
        class API(life.GitHub):
            def __init__(self):
                self.calls = 0
                self.truncated = False
            def call(self, *args, **kwargs):
                self.calls += 1
                return {"data": {"repository": {"pullRequests": {
                    "nodes": [{"number": self.calls, "body": "Closes #1435", "closingIssuesReferences": {
                        "nodes": [], "pageInfo": {"hasNextPage": self.truncated}}}],
                    "pageInfo": {"hasNextPage": self.calls == 1, "endCursor": "next"}}}}}
        api = API()
        self.assertEqual(len(api._open_prs(REPO)), 2)
        api.truncated = True
        with self.assertRaises(ValueError):
            api._open_prs(REPO)

    def test_public_pr_on_mirror_protects_canonical_private_issue(self):
        class API(life.GitHub):
            def __init__(self):
                pass
            def _open_prs(self, repo):
                return [] if repo == REPO else [{"number": 540, "body": "Closes #518", "closingIssuesReferences": {"nodes": []}}]
            def issue(self, repo, number):
                return issue(number=518, body=f"<!-- cross-repo-sync:pair=x,src={REPO}#1435,peer={PUBLIC}#518 -->")
        self.assertEqual(API().prs(REPO), {1435: {540}})

    def test_native_closing_links_without_text_and_same_repo_historical_marker(self):
        class API(life.GitHub):
            def __init__(self):
                pass
            def _open_prs(self, repo):
                return [] if repo == PUBLIC else [{"number": 1473, "body": "", "closingIssuesReferences": {
                    "nodes": [{"repository": {"nameWithOwner": REPO}, "number": 1435}]}}]
            def issue(self, repo, number):
                return issue(body=f"<!-- cross-repo-sync:pair=x,src={REPO}#99 -->")
        self.assertEqual(API().prs(REPO), {1435: {1473}})

    def test_fixed_machine_labels_are_bootstrapped_without_rewriting_existing(self):
        calls = []
        class API(life.GitHub):
            def __init__(self):
                pass
            def call(self, endpoint, **kwargs):
                calls.append((endpoint, kwargs))
                return [{"name": name} for name in life.MANAGED] if kwargs.get("pages") else {}
        API().ensure_labels(REPO)
        # বাংলা মন্তব্য (#3281): মেশিন-শব্দভাণ্ডার এখন PENDING_NOTE সহ verified-fix প্রস্তাব-লেবেলও
        # বুটস্ট্র্যাপ করে — কেবল অনুপস্থিত নাম তৈরি হয়, বিদ্যমান রঙ/বর্ণনা কখনো রিরাইট নয়।
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[1][1]["payload"]["name"], life.PENDING_NOTE)
        self.assertEqual(calls[2][1]["payload"]["name"], life.VERIFIED_NOTE)

    def test_repository_allowlist_is_enforced_before_any_api_call(self):
        with self.assertRaises(ValueError):
            life.reconcile(FakeAPI(), "attacker/repo", NOW, True)


class WiringTests(unittest.TestCase):
    def test_workflow_replaces_24h_script_and_uses_trusted_checkout(self):
        text = nightly_text()
        arm = text.split("  stale-mutex:\n", 1)[1].split("  live-smoke:\n", 1)[0]
        self.assertIn("sidecars/issue_lifecycle.py --apply", arm)
        self.assertIn("ref: refs/heads/main", arm)
        self.assertNotIn("STALE_HOURS", arm)
        self.assertNotIn("head.sha", arm)
        self.assertIn("test_issue_lifecycle.py", arm)
        self.assertNotIn("7-57/5 * * * *", text)
        self.assertNotIn("pull_request_target:", text)


class LoaderStdlibContractTests(unittest.TestCase):
    """নাইটলি hygiene-এর bare unittest স্টেপ এই ফাইলটাই চালায় — চুক্তি: loader yaml ছাড়াও লোড হবে।

    বাংলা: workflow_split_support loader-refactor-এ module-topে hard `import yaml` এসেছিল; bare
    stdlib পরিবেশে (কোনো pip ইনস্টল নেই) nightly_text-পথ ModuleNotFoundError-এ ব্যর্থ হয়েছিল
    (nightly run #224, জব "Reconcile issue claims and PR state")। এই টেস্ট yaml-ব্লকিং subprocess-এ
    সেই bare পরিবেশ হুবহু অনুকরণ করে চুক্তিটা স্থায়ীভাবে পাহারা দেয়।
    """

    def _run_yaml_blocked(self, body: str) -> subprocess.CompletedProcess:
        code = "\n".join([
            "import builtins, sys",
            "real = builtins.__import__",
            "def blocked(name, *a, **k):",
            "    if name == 'yaml' or name.startswith('yaml.'):",
            "        raise ModuleNotFoundError(f'blocked for stdlib-contract test: {name}')",
            "    return real(name, *a, **k)",
            "builtins.__import__ = blocked",
            "sys.path.insert(0, 'tests/ci')",
            body,
        ])
        return subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120)

    def test_nightly_text_imports_and_works_without_yaml(self):
        proc = self._run_yaml_blocked(
            "from nightly_ops_support import nightly_text\n"
            "text = nightly_text()\n"
            "assert 'stale-mutex' in text, 'nightly_text must include the reconcile job'\n"
        )
        self.assertEqual(proc.returncode, 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}")

    def test_yaml_parse_path_fails_with_clear_message_without_yaml(self):
        proc = self._run_yaml_blocked(
            "from nightly_ops_support import nightly_workflow\n"
            "try:\n"
            "    nightly_workflow()\n"
            "except RuntimeError as exc:\n"
            "    assert 'PyYAML' in str(exc), f'unexpected message: {exc}'\n"
            "else:\n"
            "    raise AssertionError('expected RuntimeError without yaml')\n"
        )
        self.assertEqual(proc.returncode, 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}")


class GraphQLSchemaContractTests(unittest.TestCase):
    """#3217-রেগ্রেশন: GitHub GraphQL এনাম-রিনেম (PRState → PullRequestState) চুক্তি।"""

    def _fake_opener(self, captured: dict):
        import io as _io
        import json as _json

        class _Resp:
            def __init__(self, body: bytes):
                self._buf = _io.BytesIO(body)
                self.headers = {}

            def read(self):
                return self._buf.read()

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def opener(req, timeout=30):
            captured["query"] = req.data.decode()
            page = {"nodes": [{"number": 7, "body": "",
                               "closingIssuesReferences": {"nodes": [], "pageInfo": {"hasNextPage": False}}}],
                    "pageInfo": {"hasNextPage": False}}
            body = {"data": {"repository": {"pullRequests": page}}}
            return _Resp(_json.dumps(body).encode())

        return opener

    def test_merged_pr_evidence_query_uses_current_pullrequeststate_enum(self):
        # বাংলা মন্তব্য (#3217): GitHub-এর GraphQL স্কিমায় পুরনো `PRState` ইনপুট-টাইপ
        # আর নেই (`PRState isn't a defined input type` → প্রতি রাতে reconcile লাল)।
        # চুক্তি: কোয়েরি বর্তমান `[PullRequestState!]!` টাইপ ব্যবহার করবে।
        captured: dict = {}
        api = life.GitHub(token="t", opener=self._fake_opener(captured))
        prs = api._merged_prs("Supremeai-bd/supremeai")
        self.assertEqual(prs[0]["number"], 7)
        self.assertIn("$states:[PullRequestState!]!", captured["query"])
        self.assertNotIn("[PRState!]", captured["query"])


if __name__ == "__main__":
    unittest.main()


def test_github_client_retries_transient_failures(monkeypatch):
    """বাংলা (#3314 A.6): ক্ষণস্থায়ী GET ব্যর্থতায় 3-attempt retry — একটি 5xx-এই
    নাইটলি reconcile জব লাল হওয়া বন্ধ (ops-maintenance #300 রসিদ)।"""
    GitHub = life.GitHub

    calls: list[int] = []

    class FlakyResp:
        def __init__(self, body):
            self._body = json.dumps(body).encode()
            self.headers = {"Link": ""}

        def read(self):
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    class FlakyOpener:
        def __init__(self, fail_first):
            self.fail_first = fail_first

        def __call__(self, request, timeout=30):
            calls.append(1)
            if len(calls) <= self.fail_first:
                raise urllib.error.HTTPError(request.full_url, 502, "bad gateway", {}, None)
            return FlakyResp([{"name": "has-pr"}])

    gh = GitHub(token="t", opener=FlakyOpener(fail_first=2))
    labels = gh.call("repos/r/labels?per_page=100", pages=True)
    assert len(calls) == 3, "must retry exactly twice before success"
    assert labels == [{"name": "has-pr"}]

    hard = GitHub(token="t", opener=FlakyOpener(fail_first=99))
    with pytest.raises(RuntimeError, match="request failed"):
        hard.call("repos/r/labels?per_page=100", pages=True)
    assert len(calls) == 3 + 3, "non-transient path also retries up to 3 then fails"
