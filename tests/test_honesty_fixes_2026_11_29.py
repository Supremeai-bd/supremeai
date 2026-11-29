"""Regression tests for the 2026-11-29 honesty fixes (owner-reported):

1. Deep Researcher news queries must hit the web search SSOT and NEVER
   degrade into irrelevant arXiv papers (auto source detection); empty web
   results are returned honestly as [] — no fabricated fill.
2. browser_click must try a text fallback for free-text targets and report
   [CLICKED_NO_EFFECT] when the click produces no observable change — the
   model can no longer narrate an unverified success.
"""
from __future__ import annotations

import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, ".")
sys.path.insert(0, "core")

from core.agents.research_assistant import (
    ResearchAssistant,
    _auto_source,
)


class AutoSourceTests(unittest.TestCase):
    def test_bangladesh_news_query_is_web(self):
        self.assertEqual(_auto_source("latest news of bangladesh"), "web")
        self.assertEqual(_auto_source("আজকের সংবাদ"), "web")
        self.assertEqual(_auto_source("breaking headlines now"), "web")

    def test_research_query_is_arxiv(self):
        self.assertEqual(_auto_source("attention is all you need research paper"), "arxiv")
        self.assertEqual(_auto_source("গবেষণাপত্র খুঁজুন transformer"), "arxiv")

    def test_ambiguous_defaults_to_web(self):
        self.assertEqual(_auto_source("cricket score"), "web")


class SearchWebSourceTests(unittest.TestCase):
    def test_web_source_maps_ssot_results(self):
        with patch("core.search.web_search", return_value=[
            {"title": "BD news", "href": "https://example.com/a", "body": "b  d"},
            {"title": "no url"},
        ]):
            out = ResearchAssistant().search("latest news of bangladesh", source="auto", max_results=5)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["source"], "web")
        self.assertEqual(out[0]["url"], "https://example.com/a")

    def test_empty_web_result_is_honest_never_arxiv_fill(self):
        # বাংলা: নিউজ কোয়েরিতে web খালি হলে খালি-ই — arXiv ফিল নিষিদ্ধ।
        calls = []
        with patch("core.search.web_search", return_value=[]):
            out = ResearchAssistant().search("latest news of bangladesh", source="auto")
        self.assertEqual(out, [])
        self.assertEqual(calls, [])

    def test_explicit_web_source(self):
        with patch("core.search.web_search", return_value=[{"title": "t", "href": "https://x.y"}]):
            out = ResearchAssistant().search("anything", source="web")
        self.assertEqual(out[0]["source"], "web")

    def test_unknown_source_still_rejected(self):
        with self.assertRaises(ValueError):
            ResearchAssistant().search("q", source="sciencedirect")


class BrowserClickHonestyTests(unittest.TestCase):
    def _run_click(self, page):
        import asyncio

        from core.tools import agent_tools

        class _Session:
            def __init__(self, p):
                self.page = p

        async def _get():
            return _Session(page)

        with patch.object(agent_tools, "_get_or_create_browser_session", _get):
            return asyncio.run(agent_tools.browser_click("AI Mode button"))

    class _Locator:
        def __init__(self, page, ok):
            self._page = page
            self._ok = ok
            self.first = self  # বাংলা: playwright locator.first চুক্তির সৎ নকল।

        async def wait_for(self, state=None, timeout=None):
            if not self._ok:
                raise RuntimeError("not visible")

        async def click(self, timeout=None):
            self._page.clicked = True

    def _fake_page(self, css_ok=True, url_after=None):
        class _Page:
            def __init__(self):
                self.url = "https://www.google.com/"
                self.clicked = False
                self._css_ok = css_ok
                self._after = url_after
                self.text_queries = []
                self._dom_len = 100

            def locator(self, sel):
                return BrowserClickHonestyTests._Locator(self, self._css_ok)

            def get_by_text(self, text):
                self.text_queries.append(text)
                return BrowserClickHonestyTests._Locator(self, True)

            async def wait_for_load_state(self, state=None, timeout=None):
                if self._after is not None:
                    self.url = self._after

            async def evaluate(self, _script):
                # বাংলা: body.innerText.length চুক্তি — effect থাকলে বদলায়।
                return self._dom_len

            async def title(self):
                return "Google"

        return _Page()

    def test_free_text_falls_back_to_text_locator_and_reports_effect(self):
        page = self._fake_page(css_ok=False, url_after="https://www.google.com/aimode")
        out = self._run_click(page)
        self.assertIn("post-click URL: https://www.google.com/aimode", out)
        self.assertIn("navigation", out)
        self.assertNotIn("[CLICKED_NO_EFFECT]", out)
        self.assertEqual(page.text_queries, ["AI Mode button"])

    def test_click_without_effect_is_honest(self):
        page = self._fake_page(url_after=None)
        out = self._run_click(page)
        self.assertIn("[CLICKED_NO_EFFECT]", out)
        self.assertIn("Do NOT claim", out)

    def test_css_hit_reports_navigation(self):
        page = self._fake_page(css_ok=True, url_after="https://www.google.com/search?q=x")
        out = self._run_click(page)
        self.assertIn("Clicked element", out)
        self.assertIn("navigation", out)

    def test_same_page_dom_update_counts_as_effect(self):
        page = self._fake_page(css_ok=True, url_after=None)

        calls = {"n": 0}

        async def _eval(_script):
            # বাংলা: প্রথম signature = 100 (আগে), পরেরটা = 250 (click-এর পরে বদলালো)।
            calls["n"] += 1
            return 100 if calls["n"] == 1 else 250

        page.evaluate = _eval
        out = self._run_click(page)
        self.assertIn("dom_update", out)
        self.assertNotIn("[CLICKED_NO_EFFECT]", out)


if __name__ == "__main__":
    unittest.main()
