"""Gemini cookie expiry is detected by the redirect *host*, not a URL substring.

বাংলা মন্তব্য: CodeQL (py/incomplete-url-substring-sanitization) — আগে
`"accounts.google.com" in str(resp.url)` ছিল; query/path-এ ওই লেখা থাকলেও
"cookie মেয়াদোত্তীর্ণ" ধরা হত, আর `accounts.google.com.evil.example`-ও মিলত।
এখন শুধু parsed hostname মেলে — এই টেস্ট সেই চুক্তি পিন করে।
"""

from __future__ import annotations

import sys
from pathlib import Path

import httpx
import pytest

# browser/ is a flat-layout service: server.py imports as a top-level module.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import server as relay_server  # noqa: E402

_engine_module = sys.modules[relay_server.GeminiCookieEngine.__module__]
is_login = _engine_module._is_google_login_redirect


@pytest.mark.parametrize(
    "url",
    [
        "https://accounts.google.com/v3/signin/identifier?continue=https://gemini.google.com/app",
        "https://ACCOUNTS.google.com/ServiceLogin",
        httpx.URL("https://accounts.google.com/signin"),
    ],
)
def test_real_login_redirect_is_detected(url):
    assert is_login(url) is True


@pytest.mark.parametrize(
    "url",
    [
        "https://gemini.google.com/app?next=https://accounts.google.com/x",
        "https://gemini.google.com/accounts.google.com",
        "https://accounts.google.com.evil.example/signin",
        "https://evil.example/?u=accounts.google.com",
        "",
    ],
)
def test_substring_lookalikes_are_not_treated_as_login(url):
    assert is_login(url) is False
