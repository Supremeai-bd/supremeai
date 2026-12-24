"""Duck.ai pure-HTTP relay engine — model aliases, vqd token, tier-1 relay and ``ask``.

Split verbatim out of ``server.py`` (was a 1584-line monolith); behaviour unchanged.
Streaming and the hedged tier race live in ``duck_relay_tiers.DuckTiersMixin``.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Dict, Optional

import httpx
from fastapi import HTTPException

try:
    from browser.duck_relay_tiers import DuckTiersMixin
except ImportError:  # flat layout (Docker image copies browser/*.py to /app)
    from duck_relay_tiers import DuckTiersMixin  # type: ignore[no-redef]

# Same logger as server.py so relay logs stay in one stream.
logger = logging.getLogger("supremeai-cookie-relay")


class DuckAiEngine(DuckTiersMixin):
    """Lightweight Pure-HTTP $0 Web AI Relay (Duck.ai + Zero-Auth Pollinations OpenAI fallback).

    Designed strictly for Render 512MB Free Tier (~25MB total RAM):
    - NEVER spawns Playwright or headless Chromium on the chat path.
    - Tier 1 ($0): Duck.ai HTTP SSE stream with fast 6s timeout.
    - Tier 2 ($0): Zero-auth OpenAI-compatible HTTP relay (text.pollinations.ai/openai)
      when datacenter IPs are rate-limited by Duck.ai (~1.5-3s response).
    """

    MODEL_ALIASES: Dict[str, str] = {
        "duck": "gpt-4o-mini",
        "duck-ai": "gpt-4o-mini",
        "duck-gpt": "gpt-4o-mini",
        "duck-gpt-4o-mini": "gpt-4o-mini",
        "duck-claude": "claude-3-haiku-20240307",
        "duck-claude-haiku": "claude-3-haiku-20240307",
        "duck-llama": "meta-llama/Llama-3.3-70B-Instruct-Turbo",
        "duck-llama-70b": "meta-llama/Llama-3.3-70B-Instruct-Turbo",
        "duck-mixtral": "mistralai/Mixtral-8x7B-Instruct-v0.1",
    }

    def __init__(self) -> None:
        self._vqd_token: Optional[str] = None
        self._vqd_expiry: float = 0.0

    def resolve_model(self, model_name: Optional[str]) -> str:
        if not model_name:
            return "gpt-4o-mini"
        cleaned = model_name.strip().lower()
        return self.MODEL_ALIASES.get(
            cleaned,
            cleaned
            if "gpt-" in cleaned or "claude-" in cleaned or "llama" in cleaned or "mixtral" in cleaned
            else "gpt-4o-mini",
        )

    async def _fetch_vqd_token(self, client: httpx.AsyncClient) -> Optional[str]:
        """Fetch fresh vqd session token from duckduckgo status endpoint (fast 4s timeout)."""
        now = time.time()
        if self._vqd_token and now < self._vqd_expiry:
            return self._vqd_token

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            ),
            "x-vqd-accept": "1",
            "Referer": "https://duck.ai/",
            "Origin": "https://duck.ai",
        }
        try:
            resp = await client.get("https://duckduckgo.com/duckchat/v1/status", headers=headers, timeout=4.0)
            token = resp.headers.get("x-vqd-4")
            if token:
                self._vqd_token = token
                self._vqd_expiry = now + 600.0  # 10 min cache
                return token
        except Exception as exc:
            logger.warning(f"[DuckAI] Failed to fetch vqd token via HTTP: {exc}")

        return None

    async def _ask_zero_auth_http_relay(self, client: httpx.AsyncClient, prompt: str) -> Optional[str]:
        """Zero-credential, pure-HTTP OpenAI-compatible $0 relay fallback (~1-2s latency, 0 extra RAM)."""
        relay_url = os.getenv("FREE_HTTP_AI_RELAY_URL", "https://text.pollinations.ai/openai").strip()
        if not relay_url:
            return None
        stealth_headers = {
            "Content-Type": "application/json",
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json, text/event-stream, */*",
            "Accept-Language": "en-US,en;q=0.9,bn;q=0.8",
            "sec-ch-ua": '"Chromium";v="124", "Google Chrome";v="124", "Not-A.Brand";v="99"',
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": '"Windows"',
            "sec-fetch-dest": "empty",
            "sec-fetch-mode": "cors",
            "sec-fetch-site": "cross-site",
        }
        try:
            resp = await client.post(
                relay_url,
                json={
                    "model": "openai",
                    "messages": [{"role": "user", "content": prompt}],
                },
                headers=stealth_headers,
                timeout=6.0,
            )
            if resp.status_code == 200:
                try:
                    data = resp.json()
                    choices = data.get("choices") or []
                    if choices and isinstance(choices[0], dict):
                        msg = choices[0].get("message") or {}
                        content = str(msg.get("content") or "").strip()
                        if content:
                            return content
                except Exception as exc:
                    logger.debug("duck_relay: response text read failed")
                    text = resp.text.strip()
                    if text:
                        return text
        except Exception as exc:
            logger.warning(f"[FreeHTTPRelay] Zero-auth HTTP relay failed: {exc}")
        return None

    def _duck_headers(self, token: str) -> Dict[str, str]:
        return {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            ),
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "Referer": "https://duck.ai/",
            "Origin": "https://duck.ai",
            "sec-ch-ua": '"Chromium";v="124", "Google Chrome";v="124", "Not-A.Brand";v="99"',
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": '"Windows"',
            "sec-fetch-dest": "empty",
            "sec-fetch-mode": "cors",
            "sec-fetch-site": "same-site",
            "x-vqd-4": token,
        }

    async def ask(self, prompt: str, model: Optional[str] = None) -> str:
        """Whole answer (the non-streaming contract)."""
        parts = [delta async for delta in self.ask_stream(prompt, model=model)]
        if not parts:
            raise HTTPException(
                status_code=502, detail="Stealth HTTP relay encountered upstream challenge or timeout"
            )
        return "".join(parts)
