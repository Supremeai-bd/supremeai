"""Unit tests for apps/browser/obscura_renderer.py."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

BROWSER_DIR = str(Path(__file__).resolve().parents[1])
if BROWSER_DIR not in sys.path:
    sys.path.insert(0, BROWSER_DIR)

import obscura_renderer  # noqa: E402


def test_render_blocks_ssrf_targets():
    res = asyncio.run(obscura_renderer.render_html_with_obscura("http://169.254.169.254/latest/meta-data"))
    assert res["ok"] is False
    assert "ssrf_blocked" in res["error"]


def test_render_graceful_when_binary_missing(monkeypatch):
    monkeypatch.setattr(obscura_renderer, "resolve_obscura_bin", lambda: None)
    res = asyncio.run(obscura_renderer.render_html_with_obscura("https://example.com"))
    assert res["ok"] is False
    assert res["error"] == "obscura_binary_unavailable"
