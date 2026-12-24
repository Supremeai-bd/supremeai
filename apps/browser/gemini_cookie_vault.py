"""Gemini cookie relay — proxy rotation and cookie loading (env, encrypted vault, Infisical).

Split verbatim out of ``server.py`` (was a 1584-line monolith); behaviour unchanged.
``GeminiCookieEngine`` inherits this mixin; state (``_cookies``, ``_infisical_*``,
``_proxy_*``) is initialised in its ``__init__``.
"""

from __future__ import annotations

import base64
import gzip
import json
import logging
import os
import pathlib
import sys
import time
from typing import Dict, Optional

import httpx

# Same logger as server.py so relay logs stay in one stream.
logger = logging.getLogger("supremeai-cookie-relay")


class GeminiCookieVaultMixin:
    async def get_proxy(self) -> Optional[str]:
        direct_proxy = os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY") or os.getenv("ROTATING_PROXY_URL")
        if direct_proxy:
            return direct_proxy

        webshare_key = os.getenv("WEBSHARE_API_KEY")
        if not webshare_key:
            return None

        now = time.time()
        if not self._proxy_list or now > self._proxy_expiry:
            try:
                async with httpx.AsyncClient(timeout=10.0) as pc:
                    res = await pc.get(
                        "https://proxy.webshare.io/api/v2/proxy/list/?mode=direct&page=1&page_size=25",
                        headers={"Authorization": f"Token {webshare_key}"},
                    )
                    if res.status_code == 200:
                        data = res.json()
                        results = data.get("results", [])
                        proxies = []
                        for p in results:
                            u, pw, ip, port = p.get("username"), p.get("password"), p.get("proxy_address"), p.get("port")
                            if u and pw and ip and port:
                                proxies.append(f"http://{u}:{pw}@{ip}:{port}")
                        if proxies:
                            self._proxy_list = proxies
                            self._proxy_expiry = now + 3600.0
                            logger.info(f"Loaded {len(proxies)} Webshare rotating proxies")
            except Exception as e:
                logger.warning(f"Failed to fetch Webshare proxy list: {e}")

        if not self._proxy_list:
            return None

        proxy = self._proxy_list[self._proxy_idx % len(self._proxy_list)]
        self._proxy_idx += 1
        return proxy

    def get_cookies(self) -> Dict[str, str]:
        # Prefer Infisical cached cookies if fresh (TTL 1h)
        if self._infisical_cookies and time.time() < self._infisical_expiry:
            self._cookies = self._infisical_cookies
            return self._cookies

        if self._cookies:
            return self._cookies

        # 1. Environment variables
        c: Dict[str, str] = {}
        for key in ("1PSID", "3PSID", "SID", "1PSIDTS", "3PSIDTS", "1PSIDCC", "3PSIDCC"):
            val = os.environ.get(f"SUPREMEAI_GEMINI_{key}", "")
            if val:
                c[f"__Secure-{key}" if "PSID" in key else key] = val
        if c:
            self._cookies = c
            return self._cookies

        # 2. Local encrypted vault fallback (~/.supremeai_vault)
        try:
            vault_path = pathlib.Path.home() / ".supremeai_vault" / "ai_fleet_cookies.enc.json"
            if vault_path.exists():
                ghost_tower_dir = str(pathlib.Path(__file__).resolve().parent / "ghost_tower")
                if ghost_tower_dir not in sys.path:
                    sys.path.insert(0, ghost_tower_dir)
                from credential_vault import CredentialVault

                vault = CredentialVault()
                cookie_list = json.loads(vault.decrypt(vault_path.read_text("utf-8")))
                for cookie in cookie_list:
                    if "google" in cookie.get("domain", ""):
                        name = cookie.get("name")
                        if name in (
                            "__Secure-1PSID",
                            "__Secure-3PSID",
                            "SID",
                            "__Secure-1PSIDTS",
                            "__Secure-3PSIDTS",
                            "__Secure-1PSIDCC",
                            "__Secure-3PSIDCC",
                        ):
                            c[name] = cookie.get("value")
                self._cookies = c
        except Exception as exc:
            logger.warning(f"Could not read cookies from local vault: {exc}")

        return self._cookies

    async def fetch_cookies_from_infisical(self) -> Dict[str, str]:
        """Dynamically fetch Gemini cookies from Infisical Vault (in-memory, TTL 1h)."""
        now = time.time()
        if self._infisical_cookies and now < self._infisical_expiry:
            self._cookies = self._infisical_cookies
            return self._infisical_cookies

        client_id = os.getenv("INFISICAL_CLIENT_ID")
        client_secret = os.getenv("INFISICAL_CLIENT_SECRET")
        workspace_id = os.getenv("INFISICAL_WORKSPACE_ID") or os.getenv("INFISICAL_PROJECT_ID")
        if not client_id or not client_secret or not workspace_id:
            return self.get_cookies()

        environment = os.getenv("INFISICAL_ENV", "prod").strip() or "prod"
        base_url = os.getenv("INFISICAL_API_URL", "https://app.infisical.com").rstrip("/")
        secret_name = os.getenv("INFISICAL_GEMINI_COOKIES_SECRET", "SUPREMEAI_GEMINI_COOKIES").strip() or "SUPREMEAI_GEMINI_COOKIES"

        old_cookies = dict(self._infisical_cookies)
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                token = await self._infisical_access_token(client, base_url, client_id, client_secret)
                url = f"{base_url}/api/v3/secrets/raw/{secret_name}"
                params = {"workspaceId": workspace_id, "environment": environment, "secretPath": "/"}
                resp = await client.get(url, params=params, headers={"Authorization": f"Bearer {token}"})
                resp.raise_for_status()
                data = resp.json()

                raw_value = None
                if isinstance(data, dict):
                    if isinstance(data.get("secret"), dict):
                        raw_value = data["secret"].get("secretValue")
                    elif isinstance(data.get("secrets"), list) and data["secrets"]:
                        raw_value = data["secrets"][0].get("secretValue")
                    else:
                        raw_value = data.get("secretValue")
                if not raw_value:
                    raise ValueError("Infisical secret value is empty")

                cookies = self._parse_infisical_cookie_value(str(raw_value))
                if not cookies:
                    raise ValueError("No Gemini cookies parsed from Infisical secret")

                # Reset token cache if cookies changed
                if cookies != old_cookies:
                    self._snl = None
                    self._token_expiry = 0

                self._infisical_cookies = cookies
                self._infisical_expiry = time.time() + self._infisical_ttl
                self._cookies = cookies
                logger.info(f"Fetched {len(cookies)} Gemini cookies from Infisical (TTL {int(self._infisical_ttl)}s)")
                return cookies
        except Exception as exc:
            logger.warning(f"Could not fetch cookies from Infisical: {exc}")
            return self.get_cookies()

    @staticmethod
    async def _infisical_access_token(client, base_url: str, client_id: str, client_secret: str) -> str:
        """Universal-auth login -> access token; raises on HTTP error or a missing token.

        বাংলা মন্তব্য: fetch_cookies_from_infisical-এর inline login ধাপটা হুবহু এখানে সরানো —
        token না এলে আগের মতোই ValueError, যা caller-এর একই except ধরে (fallback = local cookies)।
        """
        credentials = {"clientId": client_id, "clientSecret": client_secret}
        login_resp = await client.post(f"{base_url}/api/v1/auth/universal-auth/login", json=credentials)
        login_resp.raise_for_status()
        token = login_resp.json().get("accessToken")
        if not token:
            raise ValueError("Infisical auth did not return accessToken")
        return token

    def _parse_infisical_cookie_value(self, raw: str) -> Dict[str, str]:
        text = raw.strip()
        # Try gzip/base64 compressed payload
        try:
            decoded = base64.b64decode(text, validate=True)
            try:
                text = gzip.decompress(decoded).decode("utf-8")
            except Exception:
                try:
                    text = decoded.decode("utf-8")
                except Exception as dec_exc:
                    import logging
                    logging.getLogger(__name__).debug("UTF-8 decode failed (%s)", type(dec_exc).__name__)
        except Exception as b64_exc:
            import logging
            logging.getLogger(__name__).debug("Base64/gzip decode skipped (%s)", type(b64_exc).__name__)

        # Try JSON
        try:
            data = json.loads(text)
        except Exception as exc:
            logger.debug("gemini_cookie_vault: infisical cookie parse failed, partial jar")
            cookies: Dict[str, str] = {}
            for part in text.split(";"):
                if "=" in part:
                    k, v = part.strip().split("=", 1)
                    cookies[k.strip()] = v.strip()
            known = {"__Secure-1PSID", "__Secure-3PSID", "SID", "__Secure-1PSIDTS", "__Secure-3PSIDTS", "__Secure-1PSIDCC", "__Secure-3PSIDCC"}
            filtered = {k: v for k, v in cookies.items() if k in known}
            return filtered if filtered else cookies

        cookies = {}
        if isinstance(data, dict):
            if isinstance(data.get("cookies"), list):
                data = data["cookies"]
            else:
                mapping: Dict[str, str] = {}
                for k, v in data.items():
                    if isinstance(v, str):
                        mapping[k] = v
                if mapping:
                    normalized: Dict[str, str] = {}
                    for k, v in mapping.items():
                        name = k
                        if k in ("1PSID", "3PSID", "SID", "1PSIDTS", "3PSIDTS", "1PSIDCC", "3PSIDCC"):
                            name = f"__Secure-{k}" if "PSID" in k else k
                        normalized[name] = v
                    return normalized
        if isinstance(data, list):
            for cookie in data:
                if not isinstance(cookie, dict):
                    continue
                name = cookie.get("name")
                value = cookie.get("value")
                domain = str(cookie.get("domain", ""))
                if name and value and ("google" in domain.lower() or str(name).startswith("__Secure-") or name == "SID"):
                    cookies[str(name)] = str(value)

        known = {"__Secure-1PSID", "__Secure-3PSID", "SID", "__Secure-1PSIDTS", "__Secure-3PSIDTS", "__Secure-1PSIDCC", "__Secure-3PSIDCC"}
        filtered = {k: v for k, v in cookies.items() if k in known}
        return filtered if filtered else cookies
