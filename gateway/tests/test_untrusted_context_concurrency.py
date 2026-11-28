"""
gateway/tests/test_untrusted_context_concurrency.py — Offline tests for the
chat-path context fetch wiring:

1. `_fetch_untrusted_web_contexts` runs the web-grounding and URL-open
   fetches CONCURRENTLY (wall time ≈ one fetch, not the sum).
2. Per-task fail-open: one fetcher raising means "no block" for that task
   only; the other result still lands.
3. No fetchers configured → (None, None) with no thread work.
"""
from __future__ import annotations

import os
import sys
import time
import unittest

BASE = os.path.dirname(os.path.abspath(__file__))
SAT = os.path.abspath(os.path.join(BASE, ".."))
if SAT not in sys.path:
    sys.path.insert(0, SAT)

try:
    from service.app import _fetch_untrusted_web_contexts
except ImportError:
    from gateway.service.app import _fetch_untrusted_web_contexts


def _slow_web(messages):
    time.sleep(0.15)
    return {"kind": "web_results", "query": "x"}


def _slow_url(messages):
    time.sleep(0.15)
    return {"kind": "opened_web_page", "title": "t"}


def _boom_web(messages):
    raise RuntimeError("scraper down")


class ParallelUntrustedContexts(unittest.IsolatedAsyncioTestCase):
    async def test_both_fetches_run_concurrently(self):
        started = time.monotonic()
        web, url = await _fetch_untrusted_web_contexts([], _slow_web, _slow_url)
        elapsed = time.monotonic() - started
        self.assertEqual(web["kind"], "web_results")
        self.assertEqual(url["kind"], "opened_web_page")
        # Sequential would be ≈0.30s; concurrent must land near 0.15s.
        self.assertLess(elapsed, 0.26, f"fetches look sequential ({elapsed:.2f}s)")

    async def test_fail_open_is_per_task(self):
        web, url = await _fetch_untrusted_web_contexts([], _boom_web, _slow_url)
        self.assertIsNone(web)  # web grounding skipped, request unaffected
        self.assertEqual(url["kind"], "opened_web_page")

        web, url = await _fetch_untrusted_web_contexts([], _slow_web, _boom_web)
        self.assertEqual(web["kind"], "web_results")
        self.assertIsNone(url)

    async def test_no_fetchers_means_no_blocks(self):
        web, url = await _fetch_untrusted_web_contexts([], None, None)
        self.assertIsNone(web)
        self.assertIsNone(url)

    async def test_single_fetcher_still_works(self):
        web, url = await _fetch_untrusted_web_contexts([], _slow_web, None)
        self.assertEqual(web["kind"], "web_results")
        self.assertIsNone(url)


if __name__ == "__main__":
    unittest.main()
