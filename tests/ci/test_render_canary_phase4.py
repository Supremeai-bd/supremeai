# বাংলা মন্তব্য: render_canary.py Phase 4 (issue #1872) — প্রসারিত প্রোব
# (captcha-config / guest-sse / mcp-tower), cold-start retry উইন্ডো, ও
# Telegram alert (env-ঐচ্ছিক)। নতুন auto-rollback নেই (#1468 opt-in অক্ষত)।
# সব hermetic — urllib monkeypatch, কোনো লাইভ নেটওয়ার্ক নেই।

from __future__ import annotations

import importlib.util
import io
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "ci" / "render_canary.py"


def _load():
    name = "render_canary_under_test"
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


canary = _load()


class _Resp:
    def __init__(self, status=200, url=""):
        self.status = status
        self._url = url

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _http_error(url, code):
    return urllib.error.HTTPError(url, code, "err", {}, io.BytesIO(b"{}"))


# ---------------------------------------------------------------------------
# extra probes
# ---------------------------------------------------------------------------


def test_extra_probe_urls_builds_known_and_rejects_unknown():
    """Given পরিচিত প্রোব-নাম
    When extra_probe_urls চলে
    Then (name, method, url) জোড়া তৈরি হয়; অজ্ঞাত নাম ValueError (fail-closed)।"""
    out = canary.extra_probe_urls(
        "https://svc.example/", ["captcha-config", "guest-sse", "mcp-tower"]
    )
    assert out[0] == ("captcha-config", "GET", "https://svc.example/api/auth/captcha-config")
    assert out[1][1] == "POST" and out[1][2].endswith("/api/v1/stream/chat")
    assert out[2][2].endswith("/api/mcp-tower/health")
    with pytest.raises(ValueError):
        canary.extra_probe_urls("https://svc.example", ["nope"])


def test_check_targets_runs_extra_probes_and_passes(monkeypatch):
    """Given একটি target যাতে probes তালিকা আছে
    When সব প্রোব 200/4xx দেয় (401 = গেটেড কিন্তু জীবিত)
    Then rc=0 এবং প্রতিটি প্রোব কল হয়েছে।"""
    seen: list[str] = []

    def fake_urlopen(req, timeout=0):
        seen.append(req.full_url)
        return _Resp(200, url=req.full_url)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(canary.time, "sleep", lambda s: None)
    rc = canary.check_targets(
        [
            {
                "name": "edge",
                "url": "https://edge.example/api/health",
                "probes": ["captcha-config", "guest-sse"],
            }
        ],
        strict=True,
    )
    assert rc == 0
    assert any("captcha-config" in u for u in seen)
    assert any("stream/chat" in u for u in seen)


def test_probe_401_counts_alive_but_500_fails(monkeypatch):
    """Given guest-sse প্রোবে 401 (auth-gate) ও অন্য প্রোবে 500
    When check_targets চলে
    Then 401 = জীবিত, 500 = ব্যর্থ (rc=1)।"""
    monkeypatch.setattr(canary.time, "sleep", lambda s: None)

    def fake(req, timeout=0):
        if "stream/chat" in req.full_url:
            raise _http_error(req.full_url, 401)
        return _Resp(200, url=req.full_url)

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    rc = canary.check_targets(
        [{"name": "edge", "url": "https://e.example/h", "probes": ["guest-sse"]}], strict=True
    )
    assert rc == 0  # 401 = alive

    def fake500(req, timeout=0):
        raise _http_error(req.full_url, 500)

    monkeypatch.setattr(urllib.request, "urlopen", fake500)
    rc = canary.check_targets(
        [{"name": "edge", "url": "https://e.example/h", "probes": ["guest-sse"]}], strict=True
    )
    assert rc == 1


# ---------------------------------------------------------------------------
# cold-start retry উইন্ডো
# ---------------------------------------------------------------------------


def test_cold_start_retries_until_service_wakes(monkeypatch):
    """Given free-tier cold start — প্রথম দুই প্রোবে 502, তারপর 200
    When cold-start উইন্ডো চলে
    Then rc=0 (ধৈর্য্যশীল রি-ট্রাই ~১ মিনিট), রি-ট্রাই সংখ্যা দৃশ্যমান।"""
    calls = {"n": 0}

    def fake(req, timeout=0):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise _http_error(req.full_url, 502)
        return _Resp(200, url=req.full_url)

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    sleeps: list[int] = []
    monkeypatch.setattr(canary.time, "sleep", lambda s: sleeps.append(s))
    rc = canary.check_targets([{"name": "api", "url": "https://api.example/health"}], strict=True)
    assert rc == 0
    assert calls["n"] == 3
    assert sleeps == [canary.COLD_START_SLEEP_S, canary.COLD_START_SLEEP_S]
    assert canary.COLD_START_ATTEMPTS * canary.COLD_START_SLEEP_S >= 60  # ~1 min উইন্ডো


# ---------------------------------------------------------------------------
# Telegram alert
# ---------------------------------------------------------------------------


def test_telegram_alert_fired_on_final_failure_and_skips_without_env(monkeypatch):
    """Given চূড়ান্ত ব্যর্থতা এবং Telegram env
    When ক্যানারি ফেল করে
    Then Telegram endpoint কল হয়; env না থাকলে কল হয় না (log-only)।"""
    tg_calls: list[str] = []

    def fake(req, timeout=0):
        url = req.full_url
        if "api.telegram.org" in url:
            tg_calls.append(url)
            return _Resp(200, url=req.full_url)
        raise _http_error(url, 503)

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    monkeypatch.setattr(canary.time, "sleep", lambda s: None)

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tok-test")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    rc = canary.check_targets([{"name": "api", "url": "https://api.example/health"}], strict=True)
    assert rc == 1
    assert len(tg_calls) == 1

    tg_calls.clear()
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    rc = canary.check_targets([{"name": "api", "url": "https://api.example/health"}], strict=True)
    assert rc == 1
    assert tg_calls == []


def test_alert_message_carries_error_class_not_body(monkeypatch):
    """Given একটি ব্যর্থতা
    When Telegram alert যায়
    Then বার্তায় ত্রুটি-শ্রেণি (HTTP 503) থাকে, response body/exception text নয় (CWE-209)।"""
    captured: dict = {}

    def fake(req, timeout=0):
        url = req.full_url
        if "api.telegram.org" in url:
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return _Resp(200, url=req.full_url)
        raise _http_error(url, 503)

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    monkeypatch.setattr(canary.time, "sleep", lambda s: None)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tok-test")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    canary.check_targets([{"name": "api", "url": "https://api.example/health"}], strict=True)
    text = captured["body"]["text"]
    assert "HTTP 503" in text
    assert "Traceback" not in text
