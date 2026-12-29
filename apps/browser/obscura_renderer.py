"""Obscura headless renderer for SupremeAI Preview Browser (JS + stealth fetch, zero Chromium).

# বাংলা মন্তব্য: সাধারণ fetch()-এ অনেক SPA ভেঙে যায় বা 403 Access Denied দেয়।
# এই মডিউলটি Obscura (--stealth) দিয়ে সার্ভার-সাইডে JS রেন্ডার করা HTML ফেরত দেয়,
# আগে `url_policy.is_safe_url` দিয়ে SSRF যাচাই করে (fail-closed)।
"""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
from typing import Any

from .security import is_safe_url

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_SECS = 20
MAX_HTML_BYTES = 2 * 1024 * 1024  # 2 MB cap


def resolve_obscura_bin() -> str | None:
    configured = (os.environ.get("OBSCURA_BIN") or "").strip()
    if configured and os.path.isfile(configured):
        return configured
    return shutil.which("obscura")


async def render_html_with_obscura(
    url: str,
    *,
    timeout_secs: int = DEFAULT_TIMEOUT_SECS,
    stealth: bool = True,
) -> dict[str, Any]:
    """Render a URL with Obscura and return {ok, url, html, engine} or structured error."""
    if not is_safe_url(url):
        return {"ok": False, "url": url, "error": "ssrf_blocked", "engine": "obscura"}

    binary = resolve_obscura_bin()
    if not binary:
        return {"ok": False, "url": url, "error": "obscura_binary_unavailable", "engine": "obscura"}

    cmd = [binary, "fetch", url, "--dump", "html", "--quiet"]
    if stealth:
        cmd.append("--stealth")

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_secs)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except ProcessLookupError as exc:
            logger.debug("obscura process already exited before kill: %s", exc)
        return {"ok": False, "url": url, "error": f"obscura_timeout_{timeout_secs}s", "engine": "obscura"}
    except Exception as exc:
        return {"ok": False, "url": url, "error": f"obscura_spawn_error: {exc}", "engine": "obscura"}

    if proc.returncode != 0:
        err_msg = stderr.decode("utf-8", errors="replace").strip()[:300]
        return {"ok": False, "url": url, "error": err_msg or f"exit_{proc.returncode}", "engine": "obscura"}

    html = stdout[:MAX_HTML_BYTES].decode("utf-8", errors="replace")
    return {
        "ok": True,
        "url": url,
        "html": html,
        "truncated": len(stdout) > MAX_HTML_BYTES,
        "engine": "obscura",
    }
