"""`WebScraper` × 4 — a legitimate name-sharing pattern that still drifted (#1102).

Unlike the other clusters in the duplicate-class-name audit, this one is not a
naming collision hiding unrelated concepts. Three of the four `WebScraper`
classes are deliberate parallel implementations of the *same* `fetch_page(url)
-> dict` contract, for deployment surfaces that cannot share a Python import at
runtime:

  browser/web_scraper.py                the standalone scraper microservice
                                         (also importable in the monorepo)
  core/services/scraper/web_scraper.py  the embedded-backend equivalent,
                                         reached via a try/except import
                                         fallback chain together with the one
                                         above (see browser/main.py,
                                         browser/browser_agent.py)
  core/tools/browser/web_scraper.py     a third, independently-maintained
                                         implementation for a different import
                                         surface (core.agents.live.browser_agent,
                                         core.tools.browser.ai_web_extractor);
                                         its own docstring names
                                         browser/web_scraper.py as canonical
                                         and says this one "mirrors its
                                         discipline"

The fourth is `browser/browser_agent.py`'s inline fallback stub, bound to the
same name `WebScraper` *on purpose*: it is the last link in a three-way
try/except import chain, and the name must match for the calling code below it
to work unchanged regardless of which branch succeeded. Renaming any of these
would either break the substitution pattern or lose the explicit
cross-referencing the docstrings already provide — so none of the four are
renamed.

What *was* a real bug: Issue #1665 added prompt-injection screening
(browser/runtime/content_screen.screen_page) to browser/web_scraper.py only.
The other two real implementations kept fetching and returning scraped HTML
completely unscreened — including core/services/scraper/web_scraper.py, used
by the public /scrape API route and core/tools/browser/web_scraper.py, used by
core/tools/browser/ai_web_extractor.py, which built an LLM prompt directly from
the unscreened content. That is the gap this fix closes, and this test is what
stops the next feature add from doing the same thing to only one copy again.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

REAL_IMPLEMENTATIONS = [
    "browser/web_scraper.py",
    "core/services/scraper/web_scraper.py",
    "core/tools/browser/web_scraper.py",
]


def _source(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


@pytest.mark.tier1
@pytest.mark.parametrize("rel", REAL_IMPLEMENTATIONS)
def test_every_real_implementation_imports_the_screener(rel):
    src = _source(rel)
    assert "content_screen import screen_page" in src, (
        f"{rel}: no longer imports screen_page — Issue #1665 coverage would silently regress"
    )
    assert "screen_page = None" in src, (
        f"{rel}: must fail open (screen_page = None) when the browser package "
        "is off this import surface, not raise and break the fetch path"
    )


@pytest.mark.tier1
@pytest.mark.parametrize("rel", REAL_IMPLEMENTATIONS)
def test_every_real_implementation_calls_the_screener_and_reports_it(rel):
    src = _source(rel)
    assert "screen_page(response.text)" in src, f"{rel}: fetch path no longer screens the response"
    assert '"injection_screen"' in src, f"{rel}: screening result is computed but never surfaced to the caller"
    assert "summarize_screen(screen," in src, (
        f"{rel}: injection_screen payload must come from the shared "
        "content_screen.summarize_screen helper so the three copies cannot drift"
    )


@pytest.mark.tier1
@pytest.mark.parametrize("rel", REAL_IMPLEMENTATIONS)
def test_every_real_implementation_still_parses(rel):
    ast.parse(_source(rel))


@pytest.mark.tier1
def test_the_one_consumer_that_builds_an_llm_prompt_checks_the_flag():
    """core/tools/browser/ai_web_extractor.py interpolates scraped content
    straight into an f-string LLM prompt. Screening the page is pointless if
    the one caller that feeds an LLM never reads the verdict — the module's
    own docstring says deciding what to do with a flagged page is the calling
    layer's job. This was true before this fix too; nothing checked it."""
    src = (ROOT / "core/tools/browser/ai_web_extractor.py").read_text(encoding="utf-8")
    assert "injection_screen" in src, "ai_web_extractor no longer inspects the screening verdict"
    assert "is_injection" in src
    # The guard must run before the prompt is built, not after.
    guard_pos = src.find("injection_screen")
    prompt_pos = src.find("Extract the following from this web page content")
    assert 0 <= guard_pos < prompt_pos, (
        "the injection check must happen before the extraction prompt is built, not after"
    )


@pytest.mark.tier1
def test_the_fallback_stub_name_is_required_not_accidental():
    """browser/browser_agent.py's inline WebScraper stub must keep that exact
    name — it is the last branch of a try/except import chain and the code
    below it calls `WebScraper()` unconditionally."""
    src = (ROOT / "browser/browser_agent.py").read_text(encoding="utf-8")
    assert "class WebScraper:" in src
    assert "WebScraper fallback unavailable" in src
    # The chain it terminates:
    assert "from web_scraper import WebScraper" in src
    assert "from services.scraper.web_scraper import WebScraper" in src


@pytest.mark.tier1
def test_the_two_fallback_chain_members_keep_the_same_fetch_page_contract():
    """browser/web_scraper.py and core/services/scraper/web_scraper.py are
    substituted for each other by import fallback — browser/main.py and
    browser/browser_agent.py try one, then the other, then the stub above,
    and call `.fetch_page(url)` on whichever import succeeded. Their class
    bodies must therefore stay behaviourally identical, not just same-named.
    """
    def class_body(rel: str) -> str:
        src = _source(rel)
        i = src.index("class WebScraper:")
        return src[i:]

    a = class_body("browser/web_scraper.py")
    b = class_body("core/services/scraper/web_scraper.py")
    assert a == b, (
        "browser/web_scraper.py and core/services/scraper/web_scraper.py are "
        "swapped for each other by import fallback and must have byte-identical "
        "WebScraper class bodies — they just diverged again"
    )


@pytest.mark.tier1
def test_shared_summary_reports_every_field_and_logs_only_on_injection():
    """The single source of the `injection_screen` payload (Issue #1665 / #1102)."""
    from browser.runtime.content_screen import ScreenResult, summarize_screen

    class _Log:
        def __init__(self) -> None:
            self.calls: list[tuple] = []

        def warning(self, *args: object) -> None:
            self.calls.append(args)

    log = _Log()
    clean = summarize_screen(ScreenResult(is_injection=False), "https://a.example", log)
    assert clean == {"is_injection": False, "score": 0.0, "matched": [], "sources": []}
    assert log.calls == []

    hit = ScreenResult(is_injection=True, score=0.9, matched=["ignore_previous"], sources=["html_comment"])
    summary = summarize_screen(hit, "https://b.example", log)
    assert summary == {
        "is_injection": True,
        "score": 0.9,
        "matched": ["ignore_previous"],
        "sources": ["html_comment"],
    }
    assert len(log.calls) == 1 and log.calls[0][1] == "https://b.example"
