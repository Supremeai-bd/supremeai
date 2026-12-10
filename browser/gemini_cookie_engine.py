"""Gemini web cookie engine — token bootstrap, the ask path and the API fallback.

Split verbatim out of ``server.py`` (was a 1584-line monolith); behaviour unchanged.
Cookie/proxy loading lives in ``gemini_cookie_vault.GeminiCookieVaultMixin``.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from contextlib import asynccontextmanager
from typing import Dict, List, Optional
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException

try:
    from browser.gemini_cookie_vault import GeminiCookieVaultMixin
except ImportError:  # flat layout (Docker image copies browser/*.py to /app)
    from gemini_cookie_vault import GeminiCookieVaultMixin  # type: ignore[no-redef]

# Same logger as server.py so relay logs stay in one stream.
logger = logging.getLogger("supremeai-cookie-relay")


_GOOGLE_LOGIN_HOST = "accounts.google.com"


def _is_google_login_redirect(url: object) -> bool:
    """True only when the final URL's *host* is Google's login host.

    বাংলা মন্তব্য: আগে পুরো URL-এ substring খোঁজা হত — query/path-এ "accounts.google.com"
    থাকলেও (যেমন ?continue=...) ভুল সিদ্ধান্ত হত (CodeQL: incomplete URL substring
    sanitization)। এখন শুধু parsed hostname মেলানো হয়।
    """
    return (urlsplit(str(url)).hostname or "").lower() == _GOOGLE_LOGIN_HOST


# বাংলা (#teach): প্রতি ask-এ নতুন httpx.AsyncClient = প্রতিবার DNS+TCP+TLS
# হ্যান্ডশেক; পুলড ক্লায়েন্ট সেই খরচ বাঁচায় (ফ্রি — দ্রুত রেসপন্স)।
# প্রক্সি-কী ধরে আলাদা ক্লায়েন্ট (httpx ক্লায়েন্ট প্রক্সিতে বাঁধানো থাকে);
# ছোট LRU — ওভারফ্লো হলে পুরনোটি বন্ধ হয়।
_POOLED_CLIENTS: Dict[Optional[str], httpx.AsyncClient] = {}
_POOLED_MAX = 8


@asynccontextmanager
async def _pooled_client(proxy: Optional[str]):
    client = _POOLED_CLIENTS.get(proxy)
    if client is None or client.is_closed:
        kwargs: Dict[str, object] = {"timeout": 10.0}
        if proxy:
            kwargs["proxy"] = proxy
        client = httpx.AsyncClient(**kwargs)
        _POOLED_CLIENTS[proxy] = client
        while len(_POOLED_CLIENTS) > _POOLED_MAX:
            old_key = next(iter(_POOLED_CLIENTS))
            if old_key == proxy:
                break
            old = _POOLED_CLIENTS.pop(old_key)
            try:
                await old.aclose()
            except Exception:  # noqa: BLE001 — বন্ধ করার ত্রুটি পুল-ব্যবস্থাপনাকে থামায় না
                logger.debug("pooled client close failed", exc_info=True)
    yield client


class GeminiCookieEngine(GeminiCookieVaultMixin):
    def __init__(self) -> None:
        self._snl: Optional[str] = None
        self._bl: str = "boq_gemini-web-uiserver_20261022.00_p0"
        self._token_expiry: float = 0
        self._cookies: Dict[str, str] = {}
        self._infisical_cookies: Dict[str, str] = {}
        self._infisical_expiry: float = 0
        self._infisical_ttl: float = 3600.0
        self._proxy_list: List[str] = []
        self._proxy_idx: int = 0
        self._proxy_expiry: float = 0

    async def _ensure_tokens(self, client: httpx.AsyncClient) -> tuple[str, str]:
        now = time.time()
        if self._snl and now < self._token_expiry:
            return self._snl, self._bl

        if os.getenv("INFISICAL_CLIENT_ID") and os.getenv("INFISICAL_CLIENT_SECRET"):
            cookies = await self.fetch_cookies_from_infisical()
        else:
            cookies = self.get_cookies()
        if not cookies:
            raise ValueError("No Gemini cookies configured (missing env vars and local vault)")

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9",
        }
        resp = await client.get(
            "https://gemini.google.com/app", headers=headers, cookies=cookies, follow_redirects=True
        )
        if _is_google_login_redirect(resp.url):
            raise PermissionError("Gemini cookies expired or redirected to Google Login")

        snl_match = re.search(r'"SNlM0e":"([^"]+)"', resp.text)
        if not snl_match:
            raise RuntimeError("Could not find SNlM0e session token on gemini.google.com/app")

        self._snl = snl_match.group(1)
        bl_match = re.search(r'"cfb2h":"([^"]+)"', resp.text)
        if bl_match:
            self._bl = bl_match.group(1)
        self._token_expiry = now + 3600  # Cache token for 1 hour
        # বাংলা (#2063): `bl` (cfb2h) আর `SNlM0e` দুটোই সেশন-লাইভ credential —
        # লগে হুবহু মান গেলে clear text-এ credential পড়ে (CodeQL
        # py/clear-text-logging)। শুধু কী-টা রিফ্রেশ হলো সেটাই জানাই।
        logger.info("Refreshed Gemini session token (SNlM0e + cfb2h)")
        return self._snl, self._bl

    def _extract_reply_text(self, raw_text: str) -> str:
        best_text = ""
        lines = raw_text.splitlines()
        for line in lines:
            line_s = line.strip()
            if not line_s or line_s == ")]}'" or line_s.isdigit():
                continue
            try:
                data = json.loads(line_s)
                for item in data:
                    if isinstance(item, list) and len(item) > 2 and item[0] == "wrb.fr":
                        payload = json.loads(item[2])
                        if len(payload) > 4 and payload[4]:
                            cand0 = payload[4][0]
                            if len(cand0) > 1 and cand0[1]:
                                part0 = cand0[1][0]
                                if isinstance(part0, str) and len(part0) > len(best_text):
                                    best_text = part0
            except Exception:  # noqa: BLE001 - one malformed stream line must not abort the parse
                logger.debug("gemini: skipping malformed stream line")
                continue
        return best_text.strip()

    async def ask(self, prompt: str) -> str:
        if os.getenv("INFISICAL_CLIENT_ID") and os.getenv("INFISICAL_CLIENT_SECRET"):
            cookies = await self.fetch_cookies_from_infisical()
        else:
            cookies = self.get_cookies()
        if not cookies:
            raise HTTPException(status_code=503, detail="No Gemini cookies configured")

        proxy = await self.get_proxy()
        async with _pooled_client(proxy) as client:
            try:
                snl, bl = await self._ensure_tokens(client)
            except PermissionError as exc:
                self._infisical_cookies = {}
                self._infisical_expiry = 0
                self._cookies = {}
                fallback_reply = await self._try_api_fallback(prompt)
                if fallback_reply:
                    return fallback_reply
                raise HTTPException(status_code=502, detail=str(exc))
            except Exception as exc:
                fallback_reply = await self._try_api_fallback(prompt)
                if fallback_reply:
                    return fallback_reply
                raise HTTPException(status_code=502, detail=f"Token initialization error: {exc}")

            reqid = int(time.time() * 1000) % 1000000
            post_url = (
                f"https://gemini.google.com/_/BardChatUi/data/assistant.lamda.BardFrontendService/StreamGenerate"
                f"?bl={bl}&_reqid={reqid}&rt=c"
            )

            message_struct = [
                [prompt, 0, None, None, None, None, 0],
                ["en"],
                ["", "", ""],
                None,
                None,
                None,
                [1],
                0,
                [],
                [],
                1,
                0,
            ]
            req_payload = [None, json.dumps(message_struct)]
            post_headers = {
                "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
                "Origin": "https://gemini.google.com",
                "Referer": "https://gemini.google.com/app",
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
                ),
            }
            post_data = {
                "f.req": json.dumps(req_payload),
                "at": snl,
            }

            try:
                resp = await client.post(post_url, headers=post_headers, cookies=cookies, data=post_data)
            except httpx.HTTPError as exc:
                fallback_reply = await self._try_api_fallback(prompt)
                if fallback_reply:
                    return fallback_reply
                raise HTTPException(status_code=502, detail=f"Gemini upstream error: {exc}")

            if resp.status_code != 200:
                fallback_reply = await self._try_api_fallback(prompt)
                if fallback_reply:
                    return fallback_reply
                raise HTTPException(status_code=502, detail=f"Gemini returned HTTP {resp.status_code}")

            reply = self._extract_reply_text(resp.text)
            if not reply:
                fallback_reply = await self._try_api_fallback(prompt)
                if fallback_reply:
                    return fallback_reply
                raise HTTPException(status_code=502, detail="Failed to extract chat text from Gemini stream")
            return reply

    async def _try_api_fallback(self, prompt: str) -> Optional[str]:
        if os.getenv("ALLOW_EXTERNAL_FALLBACK", "").strip().lower() in ("0", "false", "no"):
            return None
        api_key = os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("GOOGLE_API_KEY", "").strip()
        if not api_key:
            return None
        logger.info("Attempting Gemini API Key fallback response...")
        try:
            async with _pooled_client(None) as client:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
                payload = {"contents": [{"parts": [{"text": prompt}]}]}
                r = await client.post(url, json=payload)
                if r.status_code == 200:
                    data = r.json()
                    cands = data.get("candidates", [])
                    if cands and "content" in cands[0]:
                        parts = cands[0]["content"].get("parts", [])
                        if parts and "text" in parts[0]:
                            text = parts[0]["text"].strip()
                            logger.info(f"Gemini API fallback succeeded ({len(text)} chars)")
                            return text
        except Exception as exc:
            logger.warning(f"Gemini API fallback error: {exc}")
        return None
