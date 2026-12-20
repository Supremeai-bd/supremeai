# বাংলা (#1990): threat-feed advisory এর জন্ম-সহ ব্যাটারি — পরিচিত-খারাপ URL
# ব্লক (ফিক্সচার, নেটওয়ার্ক ছাড়া), ফিড-ডাউনে ফেল-ওপেন, ক্যাশ-TTL, আর
# তিনটি কল-সাইট (web_fetch / fetch_page / integration-discovery) wiring।
"""Threat-feed advisory battery (#1990): fixtures, fail-open, TTL, wiring."""

from __future__ import annotations

import pytest

import core.security.url_threat_feed as tf

URLHAUS_CSV = """# sample fixture (trimmed URLhaus shape)
id,date,url,url_status,threat,tags
1,2026-12-01,http://bad.example/mal.exe,online,malware,
2,2026-12-02,https://phish.example/login,online,phishing,
"""

OPENPHISH_TXT = """http://phish.example/login
"""


@pytest.fixture(autouse=True)
def _clean_state():
    tf.reset()
    yield
    tf.reset()


@pytest.fixture
def feeds_up(monkeypatch):
    """Both feeds answer from fixtures — zero network. Returns call log."""
    calls: list[str] = []

    def fake_fetch(url: str) -> str:
        calls.append(url)
        if "urlhaus" in url:
            return URLHAUS_CSV
        return OPENPHISH_TXT

    monkeypatch.setattr(tf, "_fetch_text", fake_fetch)
    return calls


@pytest.fixture
def feeds_down(monkeypatch):
    """Every feed fetch raises — the fail-open world."""

    def boom(_url: str) -> str:
        raise OSError("network down")

    monkeypatch.setattr(tf, "_fetch_text", boom)


def _expire_ttl() -> None:
    """Open the retry window (attempt older than TTL)."""
    with tf._state_lock:
        for source in tf._SOURCES:
            tf._state[source]["attempted_at"] = tf._now() - tf.CACHE_TTL_SECONDS - 1


# ── normalization (punycode / trailing-dot / no substring) ───────────────────
def test_normalize_is_symmetric_and_canonical():
    assert tf.normalize_url("HTTP://Evil.COM:80/a/b?x=1#frag") == "http://evil.com/a/b?x=1"
    assert tf.normalize_url("https://evil.com./path") == "https://evil.com/path"
    assert tf.normalize_url("http://münchen.de/x") == "http://xn--mnchen-3ya.de/x"
    assert tf.normalize_url("javascript:alert(1)") is None
    assert tf.normalize_url("") is None


def test_membership_is_exact_never_substring(feeds_up):
    assert tf.refresh() is True
    assert tf.is_known_threat("http://bad.example/mal.exe") is True
    # trailing dot + case must still match (normalized both sides)
    assert tf.is_known_threat("HTTP://BAD.example./mal.exe") is True
    # host-level: whole known-bad host refused
    assert tf.is_known_threat("http://bad.example/other.exe") is True
    # substring lookalikes must NOT match
    assert tf.is_known_threat("http://notbad.example/mal.exe") is False
    assert tf.is_known_threat("http://bad.example.evil.net/mal.exe") is False
    assert tf.is_known_threat("http://benign.example/") is False


# ── issue plan ৪: known-bad blocked / feed-down fail-open / TTL ─────────────
def test_known_bad_url_blocked_with_fixture(feeds_up):
    assert tf.refresh() is True
    assert tf.is_known_threat("http://phish.example/login") is True


def test_feed_down_is_fail_open_never_raises(feeds_down):
    assert tf.refresh() is False          # no raise, no entries
    assert tf.is_known_threat("http://bad.example/mal.exe") is False  # unknown → allow
    assert tf.snapshot()["urlhaus"]["error"] is not None              # error disclosed


def test_stale_snapshot_survives_feed_outage(feeds_up, monkeypatch):
    assert tf.refresh() is True           # warm
    _expire_ttl()                         # retry window opens

    def boom(_url: str) -> str:
        raise OSError("network down")

    monkeypatch.setattr(tf, "_fetch_text", boom)
    assert tf.refresh() is True           # fetch fails → stale-serving, still True
    assert tf.is_known_threat("http://bad.example/mal.exe") is True   # old data keeps protecting


def test_ttl_gates_refetch(feeds_up):
    assert tf.refresh() is True
    assert len(feeds_up) == 2             # one fetch per source
    assert tf.refresh() is True
    assert len(feeds_up) == 2             # inside TTL → no refetch
    _expire_ttl()
    assert tf.refresh() is True
    assert len(feeds_up) == 4             # after TTL → refetch both


def test_kill_switch_stops_fetching(feeds_up, monkeypatch):
    assert tf.refresh() is True           # warm with fixtures
    monkeypatch.setenv(tf.KILL_SWITCH, "0")
    _expire_ttl()
    before = len(feeds_up)
    assert tf.refresh() is True           # cache still served
    assert len(feeds_up) == before        # but NO fetch happened
    assert tf.is_known_threat("http://bad.example/mal.exe") is True


# ── call-site wiring (three surfaces from the issue) ────────────────────────
async def test_web_fetch_refuses_known_bad(feeds_up):
    from core.tools.agent_tools import web_fetch

    assert tf.refresh() is True
    out = await web_fetch("http://bad.example/mal.exe")
    assert "threat feed" in out
    assert "Refused" in out


def test_fetch_page_refuses_known_bad(feeds_up):
    from core.services.scraper.web_scraper import WebScraper

    assert tf.refresh() is True
    result = WebScraper().fetch_page("http://bad.example/mal.exe")
    assert result["success"] is False
    assert "Threat feed" in result["error"]
    assert result["url"] == "http://bad.example/mal.exe"


async def test_discovery_refuses_known_bad_before_dns(feeds_up):
    from core.services.integration_discovery import IntegrationDiscoveryService

    assert tf.refresh() is True
    out = await IntegrationDiscoveryService.discover("http://bad.example/malware")
    assert out["status"] == "failed"
    assert "ফিডে আছে" in out["error"]


def test_fetch_page_still_fetches_when_feed_down(feeds_down, monkeypatch):
    """Fail-open end-to-end: feed down + unknown URL → NOT threat-blocked.

    The SSRF layer is patched here (its DNS/transport has its own tests) so
    this asserts only the advisory gate's fail-open behaviour.
    """
    from core.services.scraper import web_scraper as ws

    monkeypatch.setattr("browser.web_scraper._is_safe_to_fetch", lambda _url: True)
    captured: dict = {}

    class _FakeResp:
        status_code = 200
        headers: dict = {}
        text = "hello"

        def raise_for_status(self):
            return None

    def fake_httpx_get(_url, **_kw):
        captured["url"] = _url
        return _FakeResp()

    monkeypatch.setattr(ws.httpx, "get", fake_httpx_get)
    result = ws.WebScraper().fetch_page("http://unknown-but-benign.example/page")
    assert "Threat feed" not in str(result.get("error", ""))
    assert captured.get("url") == "http://unknown-but-benign.example/page"
