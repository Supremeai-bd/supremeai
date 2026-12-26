"""Owner-scoped live browser sessions backed by a lazy Chromium process."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import importlib.util
import logging
import os
import re
import shutil
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

logger = logging.getLogger("supremeai.browser.live_sessions")

OWNER_HEADER = "X-SupremeAI-Browser-Owner"
PROOF_HEADER = "X-SupremeAI-Browser-Owner-Proof"
_OWNER_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_PROOF_TTL = 60


def _proof_secret() -> str:
    return (
        os.getenv("BROWSER_SERVICE_TOKEN")
        or os.getenv("STEALTH_WEBHOOK_SECRET")
        or os.getenv("SUPREMEAI_MASTER_KEY")
        or os.getenv("API_KEY_SIGNING_SECRET")
        or ""
    ).strip()


def owner_from_headers(headers: Any, *, now: int | None = None) -> str | None:
    owner = str(headers.get(OWNER_HEADER) or "").strip()
    proof = str(headers.get(PROOF_HEADER) or "").strip()
    if not _OWNER_RE.fullmatch(owner) or not re.fullmatch(r"[0-9]{1,12}\.[a-f0-9]{64}", proof):
        return None
    timestamp, signature = proof.split(".", 1)
    current = int(time.time()) if now is None else now
    if abs(current - int(timestamp)) > _PROOF_TTL:
        return None
    secret = _proof_secret()
    if not secret:
        return None
    expected = hmac.new(
        secret.encode(), f"browser-owner-v1.{owner}.{timestamp}".encode(), hashlib.sha256
    ).hexdigest()
    return owner if hmac.compare_digest(signature, expected) else None


def runtime_available() -> bool:
    """Cheap readiness probe: no browser process is started by /health."""
    if not (importlib.util.find_spec("patchright") or importlib.util.find_spec("playwright")):
        return False
    configured = (os.getenv("BROWSER_CHROMIUM_EXECUTABLE") or "").strip()
    if configured:
        return Path(configured).is_file() and os.access(configured, os.X_OK)
    if shutil.which("chromium") or shutil.which("google-chrome"):
        return True
    cache = os.getenv("PLAYWRIGHT_BROWSERS_PATH") or str(Path.home() / ".cache" / "ms-playwright")
    if cache == "0":
        return False
    root = Path(cache)
    if not root.is_dir():
        return False
    for pattern in (
        "chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell",
        "chromium-*/chrome-linux64/chrome",
    ):
        if any(path.is_file() and os.access(path, os.X_OK) for path in root.glob(pattern)):
            return True
    return False


async def _launch_browser() -> tuple[Any, Any]:
    try:
        from patchright.async_api import async_playwright
    except ImportError:
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise RuntimeError("Live browser runtime is not installed") from exc
    driver = await async_playwright().start()
    try:
        executable = (os.getenv("BROWSER_CHROMIUM_EXECUTABLE") or "").strip() or None
        browser = await driver.chromium.launch(
            headless=True,
            executable_path=executable,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu", "--disable-background-networking"],
        )
        return driver, browser
    except Exception:
        await driver.stop()
        raise


async def _safe_url(raw: str) -> str:
    import importlib
    try:
        mod = importlib.import_module("apps.browser.security")
    except ImportError:
        mod = importlib.import_module("security")
    return await mod.safe_url(raw)


@dataclass
class LiveSession:
    session_id: str
    owner: str
    label: str
    context: Any
    page: Any
    created_at: float
    last_used_at: float

    def public(self, paused: bool) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "label": self.label,
            "url": str(getattr(self.page, "url", "about:blank") or "about:blank")[:2048],
            "status": "active",
            "paused": paused,
            "created_at": datetime.fromtimestamp(self.created_at, UTC).isoformat(),
            "last_used_at": self.last_used_at,
        }


class LiveSessionStore:
    def __init__(self, *, launch: Callable[[], Any] = _launch_browser, max_sessions: int = 2, idle_seconds: int = 900):
        self._launch = launch
        self._max_sessions = max_sessions
        self._idle_seconds = idle_seconds
        self._sessions: dict[str, LiveSession] = {}
        self._paused: set[str] = set()
        self._lock = asyncio.Lock()
        self._driver: Any = None
        self._browser: Any = None

    async def _browser_runtime(self) -> Any:
        if self._browser is None or not getattr(self._browser, "is_connected", lambda: True)():
            if self._driver is not None:
                try:
                    await self._driver.stop()
                except Exception:
                    logger.debug("live browser driver cleanup failed", exc_info=True)
            self._driver, self._browser = await self._launch()
        return self._browser

    async def _guard(self, route: Any) -> None:
        url = str(route.request.url)
        scheme = urlsplit(url).scheme.lower()
        if scheme not in {"http", "https"}:
            await route.continue_()
            return
        try:
            await _safe_url(url)
        except ValueError:
            await route.abort("blockedbyclient")
            return
        await route.continue_()

    async def _cleanup_expired(self) -> None:
        now = time.time()
        for session_id, session in list(self._sessions.items()):
            if now - session.last_used_at > self._idle_seconds:
                await self._close(session_id)

    async def _close(self, session_id: str) -> bool:
        session = self._sessions.pop(session_id, None)
        if session is None:
            return False
        try:
            from live_cast import unregister_live_session
        except ImportError:
            from browser.live_cast import unregister_live_session  # type: ignore[no-redef]
        unregister_live_session(session_id)
        try:
            await session.context.close()
        except Exception:
            logger.warning("live browser context cleanup failed", exc_info=True)
        if not self._sessions and self._browser is not None:
            try:
                await self._browser.close()
            except Exception:
                logger.warning("live browser shutdown failed", exc_info=True)
            finally:
                self._browser = None
            if self._driver is not None:
                try:
                    await self._driver.stop()
                except Exception:
                    logger.warning("live browser driver shutdown failed", exc_info=True)
                finally:
                    self._driver = None
        return True

    async def list(self, owner: str) -> list[dict[str, Any]]:
        async with self._lock:
            await self._cleanup_expired()
            return [session.public(owner in self._paused) for session in self._sessions.values() if session.owner == owner]

    async def create(self, owner: str, label: str, saved_url: str | None = None) -> dict[str, Any]:
        if saved_url:
            saved_url = await _safe_url(saved_url)
        async with self._lock:
            await self._cleanup_expired()
            if owner in self._paused:
                raise PermissionError("Browser automation is paused for this owner")
            if len(self._sessions) >= self._max_sessions:
                raise RuntimeError("Live browser session limit reached")
            browser = await self._browser_runtime()
            context = await browser.new_context(viewport={"width": 1280, "height": 720})
            try:
                await context.route("**/*", self._guard)
                page = await context.new_page()
                if saved_url:
                    try:
                        await page.goto(saved_url, wait_until="commit", timeout=10_000)
                    except Exception:
                        # বাংলা মন্তব্য: ধীর সাইটে প্রথম goto টাইমআউট হলেও সেশন নষ্ট না করে খুলে রাখি যাতে লাইভ ভিউ কাজ করে।
                        logger.warning("live browser initial goto failed for %s", saved_url, exc_info=True)
                now = time.time()
                session = LiveSession(
                    f"bs-{uuid.uuid4().hex[:16]}", owner, label[:120] or "Live Browser", context, page, now, now
                )
                try:
                    from live_cast import register_live_session
                except ImportError:
                    from browser.live_cast import register_live_session  # type: ignore[no-redef]
                register_live_session(session.session_id, page)
                self._sessions[session.session_id] = session
                return session.public(False)
            except Exception:
                try:
                    await context.close()
                except Exception:
                    logger.warning("live browser context cleanup failed", exc_info=True)
                raise

    async def close(self, owner: str, session_id: str) -> bool:
        async with self._lock:
            session = self._sessions.get(session_id)
            if session is None or session.owner != owner:
                return False
            return await self._close(session_id)

    async def control(self, owner: str, paused: bool, session_id: str | None = None) -> dict[str, Any]:
        async with self._lock:
            if session_id:
                session = self._sessions.get(session_id)
                if session is None or session.owner != owner:
                    raise KeyError("Browser session not found")
                session.last_used_at = time.time()
            if paused:
                self._paused.add(owner)
            else:
                self._paused.discard(owner)
            return {"status": "paused" if paused else "active", "paused": paused, "session_id": session_id or ""}

    async def action(self, owner: str, session_id: str, action: str, data: dict[str, Any]) -> dict[str, Any]:
        async with self._lock:
            session = self._sessions.get(session_id)
            if session is None or session.owner != owner:
                raise KeyError("Browser session not found")
            if owner in self._paused:
                raise PermissionError("Browser automation is paused for this owner")
            session.last_used_at = time.time()
            page = session.page
            if action == "navigate":
                url = await _safe_url(str(data.get("url") or ""))
                await page.goto(url, wait_until="domcontentloaded", timeout=10_000)
            elif action == "click":
                await page.locator(str(data.get("selector") or "")).click(timeout=10_000)
            elif action in {"fill", "type"}:
                await page.locator(str(data.get("selector") or "")).fill(str(data.get("value") or ""), timeout=10_000)
            elif action == "back":
                await page.go_back(timeout=10_000)
            elif action == "forward":
                await page.go_forward(timeout=10_000)
            elif action == "reload":
                await page.reload(wait_until="domcontentloaded", timeout=10_000)
            elif action == "screenshot":
                image = await page.screenshot(type="png", full_page=bool(data.get("full_page")))
                return {"success": True, "action": action, "url": page.url, "screenshot": base64.b64encode(image).decode("ascii")}
            elif action in {"content", "extract"}:
                return {"success": True, "action": action, "url": page.url, "content": await page.locator("body").inner_text(timeout=10_000)}
            else:
                raise ValueError("Unsupported browser action")
            return {"success": True, "action": action, "url": page.url}

    async def shutdown(self) -> None:
        async with self._lock:
            for session_id in list(self._sessions):
                await self._close(session_id)


live_sessions = LiveSessionStore(
    max_sessions=max(1, int(os.getenv("BROWSER_LIVE_MAX_SESSIONS", "2"))),
    idle_seconds=max(60, int(os.getenv("BROWSER_LIVE_IDLE_SECONDS", "900"))),
)
