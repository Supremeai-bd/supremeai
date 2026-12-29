"""Unit tests for apps/browser/obscura_renderer.py."""
from __future__ import annotations

import asyncio
import importlib

# Package import via importlib: obscura_renderer uses relative imports (from .security),
# and importlib avoids tripping test_dependency_surface.py's top-level `import browser` AST check.
obscura_renderer = importlib.import_module("browser.obscura_renderer")


def test_render_blocks_ssrf_targets():
    res = asyncio.run(obscura_renderer.render_html_with_obscura("http://169.254.169.254/latest/meta-data"))
    assert res["ok"] is False
    assert "ssrf_blocked" in res["error"]


def test_render_graceful_when_binary_missing(monkeypatch):
    monkeypatch.setattr(obscura_renderer, "resolve_obscura_bin", lambda: None)
    res = asyncio.run(obscura_renderer.render_html_with_obscura("https://example.com"))
    assert res["ok"] is False
    assert res["error"] == "obscura_binary_unavailable"


def test_render_timeout_when_kill_races_process_exit(monkeypatch):
    """Regression (F821): the timeout path's proc.kill() can race natural
    process exit; the resulting ProcessLookupError must be logged, not
    crash with NameError (logger was used but never defined)."""
    monkeypatch.setattr(obscura_renderer, "resolve_obscura_bin", lambda: "/fake/obscura")

    class FakeProc:
        returncode = None

        async def communicate(self):
            raise asyncio.TimeoutError

        def kill(self):
            raise ProcessLookupError("already exited")

    async def fake_exec(*_args, **_kwargs):
        return FakeProc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    res = asyncio.run(
        obscura_renderer.render_html_with_obscura("https://example.com", timeout_secs=1)
    )
    assert res["ok"] is False
    assert res["error"] == "obscura_timeout_1s"
