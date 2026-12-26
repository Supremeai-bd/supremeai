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

# বাংলা মন্তব্য (#2226 D3): `core/services/scraper/web_scraper.py` এখন re-export
# shim (canonical = browser/web_scraper.py) — তাই "real implementation" তালিকা থেকে
# সরানো হয়েছে; shim-এর জন্য নিচে identity টেস্ট আছে (একটাই body = drift অসম্ভব)।
REAL_IMPLEMENTATIONS = [
    "apps/browser/web_scraper.py",
    "apps/core/tools/browser/web_scraper.py",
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
    src = (ROOT / "apps/core/tools/browser/ai_web_extractor.py").read_text(encoding="utf-8")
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
    """apps/browser/browser_agent.py's inline WebScraper stub must keep that exact
    name — it is the last branch of a try/except import chain and the code
    below it calls `WebScraper()` unconditionally."""
    src = (ROOT / "apps/browser/browser_agent.py").read_text(encoding="utf-8")
    assert "class WebScraper:" in src
    assert "WebScraper fallback unavailable" in src
    # The chain it terminates:
    assert "from web_scraper import WebScraper" in src
    assert "from services.scraper.web_scraper import WebScraper" in src


@pytest.mark.tier1
def test_the_two_fallback_chain_members_keep_the_same_fetch_page_contract():
    """browser/main.py ও browser/browser_agent.py দুই path-ই একই নামের
    WebScraper পায় — #2226 D3 unify-এর পর core copy শুধু re-export shim, তাই
    byte-identical body নয়, **object identity** দিয়ে যাচাই হয় (আরও কড়া)।
    """
    import importlib

    canonical = importlib.import_module("browser.web_scraper")
    embedded = importlib.import_module("core.services.scraper.web_scraper")
    assert embedded.WebScraper is canonical.WebScraper, (
        "core/services/scraper/web_scraper.py must re-export the canonical "
        "browser/web_scraper.py class — a second body means drift can return"
    )
    assert embedded._is_safe_to_fetch is canonical._is_safe_to_fetch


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


# ── BrowserAgent pair (same drift class, closed 2026-12-06 dup-merge audit) ──────────
#
# browser/browser_agent.py and core/services/scraper/browser_agent.py are
# substituted for each other by the same import-fallback chains as the
# WebScraper pair (browser/main.py and the scraper microservice). They had
# drifted again: the embedded copy still used the parse-time-only
# ``is_safe_url`` (no resolved-IP check — issue #511 P0) on the fetch path and
# had NO SSRF check at all on the recipe navigation path, plus no #1665
# screening on the Playwright content path, and called ``logger.success``
# which core.monitoring's logger does not implement (AttributeError on every
# successful extraction). Synced to the standalone copy's behavior.

# বাংলা মন্তব্য (#2226 D2): core copy এখন re-export shim — source assertions
# শুধু canonical (browser/) ও নিচের shim identity টেস্টে।
BROWSER_AGENT_PAIR = [
    "apps/browser/browser_agent.py",
]


@pytest.mark.tier1
def test_embedded_browser_agent_is_a_reexport_shim():
    """#2226 D2: `core/services/scraper/browser_agent.py` দ্বিতীয় body নয় —
    canonical `browser/browser_agent.py` থেকে re-export। দ্বিতীয় body থাকলে
    উপরের source assertions দুটো পাশেই চলত হতো, drift আবার সম্ভব হতো।"""
    import importlib

    canonical = importlib.import_module("browser.browser_agent")
    embedded = importlib.import_module("core.services.scraper.browser_agent")
    assert embedded.BrowserAgent is canonical.BrowserAgent
    assert embedded.BrowseRequest is canonical.BrowseRequest
    src = _source("apps/core/services/scraper/browser_agent.py")
    assert "from browser.browser_agent import" in src


@pytest.mark.tier1
@pytest.mark.parametrize("rel", BROWSER_AGENT_PAIR)
def test_every_browser_agent_uses_resolved_ip_ssrf_check(rel):
    """Issue #511 P0: the fetch path must use the DNS-resolving gate, and the
    recipe path must validate the initial URL and EVERY navigation step —
    not just the parse-time hostname screen."""
    src = _source(rel)
    import re

    assert re.search(
        r"from (security|services\.scraper\.security|browser\.security) import\s*\(?[^)]*is_safe_url_resolved",
        src,
    ), f"{rel}: no longer imports is_safe_url_resolved"
    assert "if not is_safe_url_resolved(url):" in src, f"{rel}: fetch path lost the resolved-IP gate"
    assert "if not is_safe_url_resolved(initial_url):" in src, (
        f"{rel}: recipe path lost the initial-URL resolved-IP gate"
    )
    assert "if not is_safe_url_resolved(nav_url):" in src, (
        f"{rel}: recipe path lost the per-step resolved-IP gate"
    )
    # The parse-time-only name must not quietly return.
    assert "from security import is_safe_url\n" not in src, (
        f"{rel}: still imports the parse-time-only is_safe_url alongside the resolved gate"
    )


@pytest.mark.tier1
@pytest.mark.parametrize("rel", BROWSER_AGENT_PAIR)
def test_every_browser_agent_screens_the_playwright_content_path(rel):
    """Issue #1665 on the Playwright surface: the content path must import the
    screener (fail-open), call it on the raw HTML, and surface the verdict."""
    src = _source(rel)
    assert "from browser.runtime.content_screen import screen_page" in src, (
        f"{rel}: no longer imports screen_page"
    )
    assert "screen_page = None" in src, f"{rel}: must fail open when the screener is off this surface"
    assert "screen_page(content_html)" in src, f"{rel}: content path no longer screens the response"
    assert '"injection_screen"' in src, f"{rel}: screening verdict is computed but never surfaced"


@pytest.mark.tier1
def test_the_browser_agent_pair_keeps_the_same_class_contract():
    """#2226 D2 unify-এর পর: একটাই BrowserAgent body (browser/) — core copy
    re-export shim, তাই identity দিয়ে যাচাই (আগের byte-equality চেকের কড়া সংস্করণ)।"""
    import importlib

    canonical = importlib.import_module("browser.browser_agent")
    embedded = importlib.import_module("core.services.scraper.browser_agent")
    assert embedded.BrowserAgent is canonical.BrowserAgent

    src = _source(BROWSER_AGENT_PAIR[0])
    a = src[src.index("class BrowserAgent:"):]
    # No method may rely on a logger API the embedded surface's logger lacks
    # (the old logger.success AttributeError class).
    assert ".success(" not in a, "BrowserAgent calls an API core.monitoring's logger does not implement"


def _bound_names(tree: ast.AST) -> set[str]:
    """Every name bound anywhere in the module — imports (including inside
    ``try/except ImportError`` fallback chains), assignments, function args,
    loop/with/except targets. This is the module's real vocabulary."""
    bound: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            bound |= {alias.asname or alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            bound |= {alias.asname or alias.name for alias in node.names}
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(node.name)
            if not isinstance(node, ast.ClassDef):
                args = node.args
                for arg in [*args.posonlyargs, *args.args, *args.kwonlyargs]:
                    bound.add(arg.arg)
                for extra in (args.vararg, args.kwarg):
                    if extra is not None:
                        bound.add(extra.arg)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    bound.add(target.id)
                elif isinstance(target, ast.Tuple):
                    bound |= {n.id for n in target.elts if isinstance(n, ast.Name)}
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
            if isinstance(node.target, ast.Name):
                bound.add(node.target.id)
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            if isinstance(node.target, ast.Name):
                bound.add(node.target.id)
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if isinstance(item.optional_vars, ast.Name):
                    bound.add(item.optional_vars.id)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
        elif isinstance(node, ast.NamedExpr) and isinstance(node.target, ast.Name):
            bound.add(node.target.id)
    return bound


@pytest.mark.tier1
@pytest.mark.parametrize("rel", BROWSER_AGENT_PAIR)
def test_every_browser_agent_can_resolve_the_names_its_class_body_calls(rel):
    """Byte-identical bodies can still be broken: the names a method calls must be
    resolvable *in that module*.

    This is how the pair drifted into a real bug (#1998). The standalone copy got
    the HITL pause seam *and* its imports; the embedded copy — substituted for it
    by the import-fallback chain in ``browser/main.py`` — got neither, so the first
    ``pause_for_user`` step on the embedded surface raised ``NameError``. Text
    equality alone passes happily on a copy that never imported the seam.
    """
    import builtins

    tree = ast.parse(_source(rel))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "BrowserAgent")
    called = {
        node.func.id
        for node in ast.walk(cls)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    missing = sorted(called - _bound_names(tree) - set(dir(builtins)))
    assert not missing, f"{rel}: BrowserAgent calls names this module never defines: {missing}"
