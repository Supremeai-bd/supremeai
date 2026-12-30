#!/usr/bin/env python3
"""Offline contract tests for the unified queue listing (#474, S05).

Asserts the bridge.work_queue contract the TS handler + onboarding test
must satisfy: default = all open issues, optional label filter, PR and
closed exclusion, response shape, deterministic ordering.

The S05 reference implementation (queue query building, pagination,
normalization) is inlined below -- its former home
ops/tower/work_queue_query_reference.py had this suite as its only
consumer and was retired in shrink Batch 2b. Canonical contract:
docs/S05_UNIFIED_QUEUE_SPEC.md; TS mirror:
infra/mcp-control-plane/test_queue_fidelity.ts.

Pure stdlib. Run: python3 tests/test_s05_unified_queue.py
"""

from __future__ import annotations

import unittest
from urllib.parse import urlencode



# --- S05 reference implementation (inlined from retired
# ops/tower/work_queue_query_reference.py, shrink Batch 2b) ---
REPO = "Supremeai-bd/supremeai"
QUEUE_PAGE_SIZE = 100
QUEUE_MAX_PAGES = 5
QUEUE_LIMIT_MAX = 200


def build_queue_query(label: str | None = None, page: int = 1) -> dict:
    """Build the GitHub issues query exactly as the TS handler must.

    Returns {"url", "params", "applied_label", "page"} — applied_label is
    the effective filter or None (all open issues).
    """
    params = {
        "state": "open",
        "per_page": str(QUEUE_PAGE_SIZE),
        "sort": "created",
        "direction": "desc",
        "page": str(max(1, page)),
    }
    applied = None
    if label is not None and label.strip():
        applied = label.strip()
        params["labels"] = applied
    qs = urlencode(params)
    return {
        "url": f"https://api.github.com/repos/{REPO}/issues?{qs}",
        "params": params,
        "applied_label": applied,
        "page": max(1, page),
    }


def fetch_all_pages(fetch_page, max_pages: int = QUEUE_MAX_PAGES) -> list:
    """Page-termination contract: stop at the first short page or the cap.

    fetch_page(page:int) -> list of raw issues (network injected by the
    caller, so this stays pure-logic and offline-testable).
    """
    pages = []
    for page in range(1, max(1, max_pages) + 1):
        rows = fetch_page(page)
        rows = rows if isinstance(rows, list) else []
        pages.append(rows)
        if len(rows) < QUEUE_PAGE_SIZE:
            break
    return pages


def merge_pages(pages: list) -> list:
    """Flatten pages with number-dedupe (first occurrence wins)."""
    seen: set = set()
    out: list = []
    for page in pages or []:
        for item in page if isinstance(page, list) else []:
            if not isinstance(item, dict):
                continue
            num = item.get("number")
            if isinstance(num, int):
                if num in seen:
                    continue
                seen.add(num)
            out.append(item)
    return out


def is_queue_eligible(issue: dict) -> bool:
    """Normalization filter: open issues only, never PRs."""
    if issue.get("is_pull_request") or "pull_request" in issue:
        return False
    return (issue.get("state") or "").lower() == "open"


def normalize_queue(issues: list, applied_label: str | None = None) -> dict:
    """Tower response shape: newest-first open issues, no PRs/closed."""
    rows = [i for i in (issues or []) if is_queue_eligible(i)]
    rows.sort(key=lambda i: i["number"], reverse=True)
    return {
        "repo": REPO,
        "label": applied_label,
        "authenticatedRead": True,
        "count": len(rows),
        "workOrders": [
            {
                "number": i["number"],
                "title": i.get("title", ""),
                "state": i.get("state"),
                "labels": sorted(
                    l.get("name", str(l)) if isinstance(l, dict) else str(l)
                    for l in i.get("labels") or []
                ),
                "url": i.get("html_url"),
                "createdAt": i.get("created_at"),
                "updatedAt": i.get("updated_at"),
                "comments": i.get("comments", 0),
            }
            for i in rows
        ],
    }

def mk(num, state="open", labels=None, pr=False, title=None):
    row = {
        "number": num,
        "title": title or f"issue-{num}",
        "state": state,
        "labels": labels or [],
        "html_url": f"https://example.test/{num}",
        "created_at": "2026-10-17T00:00:00Z",
        "updated_at": "2026-10-17T00:00:00Z",
        "comments": 0,
    }
    if pr:
        row["pull_request"] = {"url": "https://example.test/pr"}
    return row


class QueryBuilding(unittest.TestCase):
    def test_01_default_queries_all_open_no_labels(self):
        q = build_queue_query()
        self.assertIsNone(q["applied_label"])
        self.assertNotIn("labels=", q["url"])
        self.assertIn("state=open", q["url"])

    def test_02_empty_string_label_is_default(self):
        self.assertIsNone(build_queue_query("")["applied_label"])

    def test_03_whitespace_label_is_default(self):
        self.assertIsNone(build_queue_query("   ")["applied_label"])

    def test_04_custom_label_urlencoded(self):
        q = build_queue_query("bridge:queued")
        self.assertEqual(q["applied_label"], "bridge:queued")
        self.assertIn("labels=bridge%3Aqueued", q["url"])

    def test_05_label_trimmed(self):
        self.assertEqual(build_queue_query("  ci  ")["applied_label"], "ci")


class Normalization(unittest.TestCase):
    def test_06_unlabeled_open_issue_included_by_default(self):
        norm = normalize_queue([mk(469)])
        self.assertEqual(norm["count"], 1)
        self.assertEqual(norm["workOrders"][0]["number"], 469)
        self.assertIsNone(norm["label"])

    def test_07_pull_requests_always_excluded(self):
        norm = normalize_queue([mk(1, pr=True), mk(2)])
        self.assertEqual([w["number"] for w in norm["workOrders"]], [2])

    def test_08_closed_issues_always_excluded(self):
        norm = normalize_queue([mk(1, state="closed"), mk(2)])
        self.assertEqual([w["number"] for w in norm["workOrders"]], [2])

    def test_09_deterministic_newest_first_ordering(self):
        norm = normalize_queue([mk(3), mk(11), mk(7)])
        self.assertEqual([w["number"] for w in norm["workOrders"]], [11, 7, 3])

    def test_10_response_shape_with_label_echo(self):
        norm = normalize_queue([mk(1)], applied_label="status:unclaimed")
        for key in ("repo", "label", "authenticatedRead", "count", "workOrders"):
            self.assertIn(key, norm)
        self.assertEqual(norm["label"], "status:unclaimed")
        self.assertTrue(norm["authenticatedRead"])

    def test_11_multi_label_issue_included_and_labels_sorted(self):
        row = mk(470, labels=[{"name": "P1-high"}, {"name": "status:unclaimed"}])
        norm = normalize_queue([row])
        self.assertEqual(
            norm["workOrders"][0]["labels"], ["P1-high", "status:unclaimed"]
        )

    def test_12_empty_queue_shape(self):
        norm = normalize_queue([])
        self.assertEqual(norm["count"], 0)
        self.assertEqual(norm["workOrders"], [])


class PaginationCompleteness(unittest.TestCase):
    """r2 contract (#2115/#2123): the queue enumerates, it never samples."""

    def test_13_query_carries_page_and_page_size(self):
        q1 = build_queue_query()
        self.assertIn("page=1", q1["url"])
        self.assertIn(f"per_page={QUEUE_PAGE_SIZE}", q1["url"])
        q3 = build_queue_query("status:unclaimed", page=3)
        self.assertIn("page=3", q3["url"])
        self.assertEqual(q3["page"], 3)

    def test_14_page_clamps_to_one(self):
        self.assertEqual(build_queue_query(page=0)["page"], 1)
        self.assertEqual(build_queue_query(page=-5)["page"], 1)

    def test_15_fetch_stops_at_first_short_page(self):
        full = [{"number": i} for i in range(200, 100, -1)]
        short = [{"number": i} for i in range(100, 95, -1)]
        pages = fetch_all_pages(lambda p: full if p == 1 else short)
        self.assertEqual(len(pages), 2)

    def test_16_fetch_caps_saturated_feed(self):
        full = [{"number": i} for i in range(1000, 0, -1)]
        pages = fetch_all_pages(lambda p: full, max_pages=QUEUE_MAX_PAGES)
        self.assertEqual(len(pages), QUEUE_MAX_PAGES)

    def test_17_merge_dedupes_by_number(self):
        merged = merge_pages(
            [[{"number": 7}, {"number": 8}], [{"number": 8}, {"number": 9}]]
        )
        self.assertEqual([r["number"] for r in merged], [7, 8, 9])
        self.assertEqual(merge_pages([]), [])

    def test_18_old_open_issue_survives_saturated_page(self):
        # Regression for the live #1912-class drop: one saturated page of
        # PRs + new issues must not evict an older open unclaimed issue.
        prs = [{"number": 3000 - i, "title": f"pr{i}", "state": "open",
                "pull_request": {"url": "x"}} for i in range(40)]
        newest = [{"number": 2126 - i, "title": f"i{i}", "state": "open",
                   "labels": []} for i in range(10)]
        old = {"number": 1912, "title": "old", "state": "open",
               "labels": [{"name": "status:unclaimed"}]}
        single = normalize_queue(merge_pages([prs + newest]))
        self.assertNotIn(1912, [w["number"] for w in single["workOrders"]])
        paged = normalize_queue(merge_pages([prs + newest, [old]]))
        self.assertIn(1912, [w["number"] for w in paged["workOrders"]])
        self.assertEqual(paged["count"], 11)

    def test_19_paging_constants_pinned(self):
        self.assertEqual(QUEUE_PAGE_SIZE, 100)
        self.assertEqual(QUEUE_MAX_PAGES, 5)
        self.assertEqual(QUEUE_LIMIT_MAX, 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
