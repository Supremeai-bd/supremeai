"""বাংলা মন্তব্য (#2226 D2/D3): browser/ ↔ core/services/scraper/ pair behaviour parity।

Unify-এর আগে দুই path-এর আচরণ সমান কি না যাচাই করে (behavioural equality);
unify-এর পর একই টেস্ট object identity-তেও পাস হবে (shim = canonical re-export)।
দুই import path (`browser.*` ও `core.services.scraper.*` / `services.scraper.*`)
অক্ষুণ্ণ থাকবে — কোনো importer ভাঙবে না।
"""

from __future__ import annotations

import importlib

import pytest

pytestmark = pytest.mark.tier1


def _import(dotted: str):
    return importlib.import_module(dotted)


PAIRS = [
    ("browser.web_scraper", "core.services.scraper.web_scraper"),
    ("browser.browser_agent", "core.services.scraper.browser_agent"),
]


@pytest.mark.parametrize("left,right", PAIRS)
def test_both_import_paths_expose_the_same_public_names(left, right):
    mod_l = _import(left)
    mod_r = _import(right)
    for name in ("WebScraper",) if "web_scraper" in left else ("BrowserAgent", "BrowseRequest"):
        assert hasattr(mod_l, name), f"{left} missing {name}"
        assert hasattr(mod_r, name), f"{right} missing {name}"
        assert type(getattr(mod_l, name)) is type(getattr(mod_r, name)), (
            f"{left}.{name} ও {right}.{name} একই অবজেক্ট/টাইপ নয় — pair drift"
        )


def test_web_scraper_contract_methods_match():
    left = _import("browser.web_scraper").WebScraper
    right = _import("core.services.scraper.web_scraper").WebScraper
    left_methods = {m for m in dir(left) if not m.startswith("__")}
    right_methods = {m for m in dir(right) if not m.startswith("__")}
    assert left_methods == right_methods
    assert "fetch_page" in left_methods


def test_web_scraper_ssrf_gate_behaviour_matches():
    """Restricted literal URL দুই path-এই একভাবে deny হয় (pure gate, DNS ছাড়া)।"""
    gate_l = _import("browser.web_scraper")._is_safe_to_fetch
    gate_r = _import("core.services.scraper.web_scraper")._is_safe_to_fetch
    for url in ("http://127.0.0.1/secret", "http://169.254.169.254/latest/meta-data/", "file:///etc/passwd"):
        assert gate_l(url) is gate_r(url), f"gate mismatch for {url}"
        assert gate_l(url) is False, f"{url} উভয় path-এ deny হওয়া উচিত"


def test_browse_request_fields_match():
    left = _import("browser.browser_agent").BrowseRequest
    right = _import("core.services.scraper.browser_agent").BrowseRequest
    assert set(left.model_fields) == set(right.model_fields)


def test_browser_agent_module_surface_matches():
    left = _import("browser.browser_agent")
    right = _import("core.services.scraper.browser_agent")
    # উভয় module-এ অন্তত একই প্রধান seams import থাকবে
    for name in ("BrowserAgent", "BrowseRequest", "WebScraper", "is_safe_url_resolved"):
        assert hasattr(left, name), f"browser.browser_agent missing {name}"
        assert hasattr(right, name), f"core copy missing {name}"
