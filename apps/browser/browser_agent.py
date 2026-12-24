"""
Browser automation agent for the scraper microservice.
Extracted from backend/tools/ai_agents/browser_agent.py and backend/tools/browser/playwright_browser_agent.py.
Uses a per-request Playwright sandbox (no global singleton) to avoid
blocking the main backend worker.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import os
from typing import Any

try:
    from bs4 import BeautifulSoup
except ImportError:
    BeautifulSoup = None  # type: ignore[misc, assignment]

from pydantic import BaseModel

# বাংলা মন্তব্য (#2226 D2): canonical body এখানেই — monorepo-তে core
# HumanBehaviorSimulators (আগে core copy-তে ছিল, drift ছিল), standalone-এ
# runtime প্যাকেজ, তাও না হলে no-op stub (আগের মতোই fail-open)।
try:
    from core.human_behavior import HumanBehaviorSimulators  # monorepo layout
except ImportError:
    try:
        from runtime.human_behavior import HumanBehaviorSimulators  # standalone scraper
    except ImportError:
        class HumanBehaviorSimulators:  # type: ignore[no-redef]
            @staticmethod
            async def apply_stealth_fingerprint(page: Any) -> None:
                pass

# বাংলা মন্তব্য (#2226 D2): monorepo-তে core structured logger, standalone-এ local।
try:
    from core.monitoring.logging_config import logger  # monorepo layout
except ImportError:
    logger = logging.getLogger("supremeai.browser")

# বাংলা মন্তব্য (#2226 D2): এটি canonical browser_agent — `core/services/scraper/browser_agent.py`
# এখন শুধু এখান থেকে re-export করে (shim); দুই import path অক্ষুণ্ণ।
# বাংলা মন্তব্য: Dual-path import — standalone scraper-এ top-level `security`/\n# `web_scraper`, backend-এ embedded হলে `services.scraper.*`। Scraper-এর নিজস্ব\n# self-contained security.py ব্যবহার হয় (core.security টানে না — SSRF-minimal)।
try:
    from security import (  # standalone scraper microservice
        is_safe_url_resolved,
    )
except ImportError:  # embedded in main backend
    try:
        from services.scraper.security import (  # type: ignore[no-redef]
            is_safe_url_resolved,
        )
    except ImportError:
        from browser.security import (  # type: ignore[no-redef]
            is_safe_url_resolved,
        )

# Issue #1665: prompt-injection screening seam for the Playwright content
# path. Optional import — the agent keeps running (unscreened) if the module
# is unavailable, exactly like the security imports above.
try:
    from browser.runtime.content_screen import screen_page  # monorepo layout
except ImportError:  # satellite layouts
    try:
        from runtime.content_screen import screen_page  # type: ignore[no-redef]
    except ImportError:  # screening unavailable — content path continues unscreened
        screen_page = None  # type: ignore[assignment]

# #1998: HITL pause/resume (reuse of the resume_token frame) + encrypted
# per-user storage_state (login survives pause→resume recipe restarts).
try:
    from hitl_pause import PauseError, detect_pause_reason, suspend as _suspend_for_user
    from persistent_profile import hydrate_context, persist_context
except ImportError:  # monorepo layout
    from browser.hitl_pause import PauseError, detect_pause_reason, suspend as _suspend_for_user
    from browser.persistent_profile import hydrate_context, persist_context

try:
    from web_scraper import WebScraper  # standalone scraper microservice
except ImportError:  # embedded in main backend
    try:
        from services.scraper.web_scraper import WebScraper  # type: ignore[no-redef]
    except ImportError:
        class WebScraper:  # type: ignore[no-redef]
            def fetch_page(self, url: str) -> dict[str, Any]:
                return {"success": False, "error": "WebScraper fallback unavailable", "url": url}

# 🔧 DYNAMIC BROWSER CONFIG: All values from environment variables
_BROWSER_VIEWPORT_W = int(os.getenv("BROWSER_VIEWPORT_WIDTH", "1280"))
_BROWSER_VIEWPORT_H = int(os.getenv("BROWSER_VIEWPORT_HEIGHT", "1080"))
_BROWSER_PAGE_TIMEOUT = int(os.getenv("BROWSER_PAGE_TIMEOUT_MS", "30000"))
_BROWSER_SELECTOR_TIMEOUT = int(os.getenv("BROWSER_SELECTOR_TIMEOUT_MS", "10000"))
_BROWSER_NETWORK_TIMEOUT = int(os.getenv("BROWSER_NETWORK_IDLE_TIMEOUT_MS", "10000"))
_BROWSER_USER_AGENT = os.getenv(
    "BROWSER_USER_AGENT",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
)

try:
    # #1997: patchright first (API-identical undetected drop-in — closes the
    # Runtime.enable fingerprint leak); plain playwright stays as a graceful
    # fallback for environments that have not switched yet.
    from patchright.async_api import async_playwright
except ImportError:
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        async_playwright = None  # type: ignore[assignment]


class BrowseRequest(BaseModel):
    url: str
    action: str | None = "fetch"
    selector: str | None = None
    text: str | None = None
    wait_for: str | None = None


class BrowserAgent:
    """Controls browser actions — Playwright with httpx fallback.

    Self-contained: does NOT import core.playwright_manager (which uses a
    global singleton that blocks the main backend worker).
    """

    def __init__(self, headless: bool = True):
        self._pw_browser = None
        self.headless = headless
        self.scraper = WebScraper()
        # Concurrency guard — prevent OOM on Render free tier (512MB RAM)
        _max = int(os.getenv("SCRAPER_MAX_CONCURRENCY", "3"))
        self._semaphore = asyncio.Semaphore(_max)
        logger.info(
            f"Initialized BrowserAgent (max_concurrency={_max}, "
            f"viewport={_BROWSER_VIEWPORT_W}x{_BROWSER_VIEWPORT_H}) for scraper microservice"
        )

    async def navigate_and_interact(
        self,
        url: str,
        action: str = "fetch",
        selector: str | None = None,
        text: str | None = None,
        wait_for: str | None = None,
    ) -> dict[str, Any]:
        # Issue #511 / P0 Fix: Enforce resolved IP verification to prevent DNS rebinding SSRF
        if not is_safe_url_resolved(url):
            logger.error(f"SSRF Attempt Blocked: {url}")
            return {
                "success": False,
                "error": "SSRF check failed: Unauthorized internal access or DNS resolution rejected",
                "url": url,
            }

        if not callable(async_playwright):
            logger.warning("Playwright not installed — falling back to httpx scraper")
            return self.scraper.fetch_page(url)

        # Per-request sandbox — no shared global state
        async with self._semaphore, async_playwright() as p:
            browser = await p.chromium.launch(
                headless=self.headless,
                args=[
                    "--no-sandbox",
                    "--disable-setuid-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-blink-features=AutomationControlled",
                ],
            )
            context = await browser.new_context(  # 🔧 DYNAMIC config
                viewport={"width": _BROWSER_VIEWPORT_W, "height": _BROWSER_VIEWPORT_H},
                user_agent=_BROWSER_USER_AGENT,
            )
            page = await context.new_page()
            # Feature 3: stealth fingerprint — canvas/WebGL noise,
            # webdriver trace removal, realistic viewport (never raises)
            await HumanBehaviorSimulators.apply_stealth_fingerprint(page)
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=_BROWSER_PAGE_TIMEOUT)

                if wait_for:
                    await page.wait_for_selector(wait_for, timeout=_BROWSER_SELECTOR_TIMEOUT)

                if action == "click" and selector:
                    await page.click(selector)
                    await page.wait_for_load_state("networkidle", timeout=_BROWSER_NETWORK_TIMEOUT)

                elif action == "type" and selector and text:
                    await page.fill(selector, text)

                elif action == "scroll":
                    await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                    await asyncio.sleep(1)

                elif action == "screenshot":
                    screenshot = await page.screenshot(type="png")
                    b64 = base64.b64encode(screenshot).decode()
                    title = await page.title()
                    return {
                        "success": True,
                        "url": url,
                        "title": title,
                        "screenshot_base64": b64,
                    }

                title = await page.title()
                content_html = await page.content()
                if BeautifulSoup is not None:
                    soup = BeautifulSoup(content_html, "html.parser")
                    for tag in soup(["script", "style"]):
                        tag.decompose()
                    text_content = " ".join(soup.get_text(separator=" ").split())[:3000]
                    links = [a.get("href", "") for a in soup.find_all("a", href=True)][:20]
                else:
                    text_content = await page.inner_text("body")
                    links = []

                current_url = page.url
                # Issue #1665: screen the page (raw HTML catches comment/meta/
                # alt/hidden-span payloads that get_text drops or keeps
                # invisibly). Additive only — never alters action success.
                screen = screen_page(content_html) if screen_page is not None else None
                if screen is not None and screen.is_injection:
                    logger.warning(
                        "Prompt-injection patterns matched on %s (matched=%s, sources=%s)",
                        current_url,
                        screen.matched,
                        screen.sources,
                    )
                result = {
                    "success": True,
                    "url": current_url,
                    "title": title,
                    "content": text_content,
                    "links": links,
                    "action": action,
                }
                if screen is not None:
                    result["injection_screen"] = {
                        "is_injection": screen.is_injection,
                        "score": screen.score,
                        "matched": screen.matched,
                        "sources": screen.sources,
                    }
                return result
            except (TimeoutError, Exception) as e:
                logger.error(f"Playwright action failed: {e}")
                return {"success": False, "error": str(e), "url": url}
            finally:
                await page.close()
                await context.close()
                await browser.close()

    @staticmethod
    async def _persist_recipe_state(context: Any, user_id: str | None) -> None:
        """Best-effort encrypted save of the context's login state (#1998)."""
        if not user_id:
            return
        try:
            await persist_context(context, user_id)
        except Exception as exc:  # noqa: BLE001 — persistence must not fail a run
            logger.warning("[recipe] storage_state persist failed: %s", exc)

    async def execute_recipe(
        self, steps: list, initial_url: str | None = None, user_id: str | None = None
    ) -> dict:
        """Execute a recipe of browser actions sequentially.

        #1998: ``user_id`` hydrates the fresh context from that user's
        ENCRYPTED storage_state (so a login performed earlier — including by
        a human during an HITL pause — is present here) and persists the
        context's state back on the way out (success or pause).
        """
        if not callable(async_playwright):
            return {"status": "failed", "error": "Playwright is not installed"}

        if not steps:
            return {"status": "success", "data": {}}

        logger.info(f"Initializing Recipe Interpreter with {len(steps)} steps.")
        extracted_data: dict[str, Any] = {}

        async with self._semaphore, async_playwright() as p:
            browser = await p.chromium.launch(
                headless=self.headless,
                args=[
                    "--no-sandbox",
                    "--disable-setuid-sandbox",
                    "--disable-blink-features=AutomationControlled",
                ],
            )
            context = await browser.new_context(
                viewport={
                    "width": _BROWSER_VIEWPORT_W,
                    "height": _BROWSER_VIEWPORT_H,
                },  # 🔧 DYNAMIC
                user_agent=_BROWSER_USER_AGENT,  # 🔧 DYNAMIC
            )
            page = await context.new_page()
            # Stealth fingerprint for recipe execution
            await HumanBehaviorSimulators.apply_stealth_fingerprint(page)
            index = -1  # Guard: prevents NameError in except if loop never runs

            if user_id:
                try:
                    restored = await hydrate_context(context, user_id)
                    logger.info(
                        "[recipe] storage_state hydrate for user: %s",
                        "restored" if restored else "none on disk (logged-out start)",
                    )
                except Exception as hydrate_exc:  # noqa: BLE001 — never block the run
                    logger.warning("[recipe] storage_state hydrate failed: %s", hydrate_exc)

            try:
                if initial_url:
                    # Issue #511 / P0 Fix: Enforce resolved IP verification before navigating initial_url
                    if not is_safe_url_resolved(initial_url):
                        logger.error(f"SSRF Attempt Blocked on initial_url: {initial_url}")
                        return {"status": "failed", "error": "SSRF check failed: initial_url rejected"}
                    logger.info(f"Navigating to initial target: {initial_url}")
                    await page.goto(initial_url, wait_until="networkidle", timeout=30000)

                for index, step in enumerate(steps):
                    action = step.get("action", "").lower()
                    selector = step.get("selector")
                    value = step.get("value")

                    if action == "navigate":
                        nav_url = step.get("url", "")
                        # Issue #511 / P0 Fix: Enforce resolved IP verification on every recipe navigation step
                        if not is_safe_url_resolved(nav_url):
                            logger.error(f"SSRF Attempt Blocked at step {index + 1}: {nav_url}")
                            return {
                                "status": "failed",
                                "error": f"SSRF check failed at step {index + 1}: URL rejected",
                                "step": index + 1,
                            }
                        await page.goto(nav_url, wait_until="networkidle", timeout=30000)
                    elif action == "click" and selector:
                        await page.click(selector)
                        await page.wait_for_load_state("networkidle", timeout=10000)
                    elif action == "type" and selector and value:
                        await page.fill(selector, str(value))
                    elif action == "wait":
                        if str(value).isdigit():
                            await asyncio.sleep(float(value))
                        else:
                            await page.wait_for_selector(str(value), state="visible", timeout=15000)
                    elif action == "extract" and selector:
                        await page.wait_for_selector(selector, state="visible", timeout=10000)
                        if step.get("type") == "list":
                            elements = await page.query_selector_all(selector)
                            extracted_data[selector] = [await el.inner_text() for el in elements]
                        else:
                            extracted_data[selector] = await page.inner_text(selector)
                        logger.info(f"Extracted data from: {selector}")
                    elif action == "pause_for_user":
                        # #1998 HITL: explicit checkpoint — the human takes
                        # the canvas ("Take Control"), finishes 2FA/payment/
                        # captcha, then "Continue" consumes the one-time token
                        # and the recipe is re-invoked with remaining_steps.
                        try:
                            pause = _suspend_for_user(
                                reason=str(step.get("reason") or "user_interaction_required"),
                                actor_id=str(step.get("actor_id") or "user"),
                            )
                        except PauseError as pause_exc:
                            logger.debug("execute_recipe: pause surfaced at step: pause_exc")
                            return {"status": "failed", "error": str(pause_exc), "step": index + 1}
                        await self._persist_recipe_state(context, user_id)
                        return {
                            "status": "waiting_for_user",
                            "step": index + 1,
                            "remaining_steps": steps[index + 1 :],
                            **pause,
                        }

                    # #1998 auto-detect: a REAL challenge page (2FA / hard
                    # captcha / payment) suspends the same way. Conservative
                    # markers only — fail-open: no match means keep going.
                    try:
                        body_text = await page.inner_text("body")
                    except Exception as exc:  # noqa: BLE001 — page may be navigating
                        logger.debug("execute_recipe: body read failed, page may be navigating")
                        body_text = ""
                    auto_reason = detect_pause_reason(body_text)
                    if auto_reason:
                        try:
                            pause = _suspend_for_user(reason=auto_reason, actor_id="auto-detect")
                        except PauseError as pause_exc:
                            logger.debug("execute_recipe: pause surfaced (detailed): pause_exc")
                            return {
                                "status": "failed",
                                "error": str(pause_exc),
                                "step": index + 1,
                            }
                        await self._persist_recipe_state(context, user_id)
                        return {
                            "status": "waiting_for_user",
                            "auto_detected": True,
                            "step": index + 1,
                            "remaining_steps": steps[index + 1 :],
                            **pause,
                        }

                await self._persist_recipe_state(context, user_id)
                return {"status": "success", "data": extracted_data}
            except (TimeoutError, Exception) as e:
                logger.error(f"Recipe Interpreter crashed at step {index + 1}: {e!s}")
                return {"status": "failed", "error": str(e), "step": index + 1}
            finally:
                await page.close()
                await context.close()
                await browser.close()
                logger.info("Playwright sandbox context cleaned up.")
