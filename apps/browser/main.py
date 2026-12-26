"""SupremeAI Standalone Scraper & Gemini Cookie Relay Entrypoint.

Provides the FastAPI application entrypoint for Render (uvicorn main:app)
and local deployments. Seamlessly integrates the lightweight Gemini Cookie
Relay engine (server.py) with optional scraping routes.
"""

from __future__ import annotations

import logging
import os
import sys

logger = logging.getLogger("supremeai.scraper")

# Ensure local directory is in path
_CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
if _CURRENT_DIR not in sys.path:
    sys.path.insert(0, _CURRENT_DIR)

# Import primary application from server.py (Cookie Relay Engine) or create standalone app
try:
    from server import app, relay_engine, duck_engine, ChatRequest
except ImportError:
    try:
        from browser.server import app, relay_engine, duck_engine, ChatRequest  # type: ignore
    except ImportError:
        from fastapi import FastAPI
        app = FastAPI(title="SupremeAI Browser & Scraper Service", version="2.0.0")
        relay_engine = None
        duck_engine = None
        ChatRequest = None

# ---------------------------------------------------------------------------
# Live Remote Browser (#1997): CDP screencast WebSocket. Registered
# unconditionally once importable — same philosophy as the scraper routes
# below: a registration bug must surface loudly, never hide behind an
# optional-dependency guard. FastAPI is a hard dependency of server.py, so
# this import can only fail on a layout mistake (logged as ERROR, not masked).
# server.py itself is untouched: it sits at its 776-line budget.
# ---------------------------------------------------------------------------
try:
    from live_cast import router as _live_cast_router  # flat layout (Dockerfile)
except ImportError:
    try:
        from browser.live_cast import router as _live_cast_router  # monorepo
    except ImportError as _live_err:  # pragma: no cover — layout guard
        _live_cast_router = None
        logger.error("Live-cast WebSocket router unavailable: %s", _live_err)
if _live_cast_router is not None:
    app.include_router(_live_cast_router)
    logger.info("Live-cast WebSocket router registered (/ws/sessions/{session_id})")

# ---------------------------------------------------------------------------
# Root probe (#2451 F4): রুট-200 মনিটর `GET /`-এ 200 আশা করে, কিন্তু আগে এখানে
# 404 হতো (FastAPI-র কোনো default root নেই) → ফলস-অ্যালার্ট রিস্ক। সচেতনভাবে
# সবচেয়ে হালকা: কোনো ভল্ট/ইঞ্জিন/কুকি-পড়া নয়, কোনো auth নয় — সবসময় 200।
# সশর্ত স্ক্র্যাপার ব্লকের বাইরে রাখা হয়েছে (deps অনুপস্থিতেও মনিটর টিকে থাকবে)।
# ---------------------------------------------------------------------------
@app.get("/", tags=["scraper"])
async def root_probe() -> dict:
    return {
        "status": "ok",
        "service": "supremeai-scraper",
        "note": "root monitor probe (#2451 F4); see /health for service detail",
    }


# ---------------------------------------------------------------------------
# Live Browser Session REST API (/api/browser/automation/*)
# বাংলা মন্তব্য: Cloudflare Pages (/api/workspace/browser-live/sessions) → Core Gateway
# → supremeai-browser-live (/api/browser/automation/sessions) ফ্লো সম্পূর্ণ করতে
# owner-scoped session lifecycle uses a lazy Chromium process and registers its page for CDP.
# ---------------------------------------------------------------------------
from fastapi import HTTPException, Request as _Request

try:
    from live_sessions import live_sessions, owner_from_headers
except ImportError:
    from browser.live_sessions import live_sessions, owner_from_headers  # type: ignore[no-redef]


def _browser_owner(request: _Request) -> str:
    owner = owner_from_headers(request.headers)
    if not owner:
        raise HTTPException(status_code=401, detail="A verified browser owner is required.")
    return owner


async def _browser_body(request: _Request) -> dict:
    try:
        raw = await request.json() if await request.body() else {}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid browser request body.") from exc
    if not isinstance(raw, dict):
        raise HTTPException(status_code=400, detail="Invalid browser request body.")
    return raw


@app.get("/api/browser/automation/sessions", tags=["browser-live"])
async def list_browser_sessions(request: _Request) -> dict:
    return {"sessions": await live_sessions.list(_browser_owner(request))}


@app.post("/api/browser/automation/sessions", tags=["browser-live"], status_code=201)
async def create_browser_session(request: _Request) -> dict:
    owner = _browser_owner(request)
    body = await _browser_body(request)
    label = str(body.get("label") or "Live Browser")[:120]
    saved_url = str(body.get("saved_url") or body.get("url") or "").strip() or None
    try:
        return await live_sessions.create(owner, label, saved_url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Unsafe or invalid browser URL.") from exc
    except PermissionError as exc:
        raise HTTPException(status_code=423, detail=str(exc)) from exc
    except RuntimeError as exc:
        logger.error("Live browser session could not start (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Live browser runtime is unavailable or at capacity.") from exc
    except Exception as exc:
        logger.error("Live browser session could not start (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Live browser runtime is unavailable.") from exc


@app.delete("/api/browser/automation/sessions/{session_id}", tags=["browser-live"])
async def delete_browser_session(session_id: str, request: _Request) -> dict:
    if not await live_sessions.close(_browser_owner(request), session_id):
        raise HTTPException(status_code=404, detail="Browser session not found.")
    return {"deleted": True, "session_id": session_id}


@app.post("/api/browser/automation/actions", tags=["browser-live"])
async def browser_session_action(request: _Request) -> dict:
    owner = _browser_owner(request)
    body = await _browser_body(request)
    session_id = str(body.get("session_id") or "")
    action = str(body.get("action") or "")
    try:
        return await live_sessions.action(owner, session_id, action, body)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Browser session not found.") from exc
    except PermissionError as exc:
        raise HTTPException(status_code=423, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid or unsafe browser action.") from exc


@app.post("/api/browser/automation/pause", tags=["browser-live"])
async def pause_browser_session(request: _Request) -> dict:
    owner = _browser_owner(request)
    body = await _browser_body(request)
    try:
        return await live_sessions.control(owner, True, str(body.get("session_id") or "") or None)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Browser session not found.") from exc


@app.post("/api/browser/automation/resume", tags=["browser-live"])
async def resume_browser_session(request: _Request) -> dict:
    owner = _browser_owner(request)
    body = await _browser_body(request)
    try:
        return await live_sessions.control(owner, False, str(body.get("session_id") or "") or None)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Browser session not found.") from exc

# ---------------------------------------------------------------------------
# Optional scraper routes.
#
# 2026-11-17: dependency setup AND route registration used to share one
# `try/except Exception`. A single bug anywhere in the ~105 lines of route code
# therefore disabled /scrape, /browse and /recipe and reported it as
# "dependencies unavailable" at INFO level — the failure was invisible. Setup is
# now isolated: once the engine is constructed, the routes register
# unconditionally, so a registration error can never masquerade as a missing
# optional dependency.
# ---------------------------------------------------------------------------
_scraper = None
_agent = None
_scraper_unavailable_reason: str | None = None

try:
    try:
        # Monorepo layout first: these are the real modules (and the imports the
        # architecture graph can see, so browser.security / browser.url_policy
        # stay attributable). 2026-11-24.
        from browser.browser_agent import BrowserAgent, BrowseRequest
        from browser.security import is_safe_url
        from browser.web_scraper import WebScraper
    except ImportError:
        try:
            # Deployed image layout: browser/Dockerfile does `COPY *.py ./`, so
            # the modules are flat and there is no `browser` package.
            from browser_agent import BrowserAgent, BrowseRequest
            from security import is_safe_url
            from web_scraper import WebScraper
        except ImportError:
            from services.scraper.browser_agent import BrowserAgent, BrowseRequest
            from services.scraper.security import is_safe_url
            from services.scraper.web_scraper import WebScraper

    _scraper = WebScraper()
    _agent = BrowserAgent(headless=True)
except Exception as _scraper_err:  # noqa: BLE001 — optional engine, must not block boot
    _scraper_unavailable_reason = f"{type(_scraper_err).__name__}: {_scraper_err}"
    logger.exception(
        "Scraper engine could not be constructed (%s). /scrape, /browse and /recipe "
        "will NOT be registered; the service continues in Gemini Cookie Relay mode.",
        _scraper_unavailable_reason,
    )

if _scraper is not None and _agent is not None:
    from fastapi import HTTPException, Request

    # Audit item ③: request models live in the dependency-free leaf module
    # ``browser/request_models.py`` so they are importable/testable without
    # booting the relay app. NOTE the name: a module called ``schemas`` here would
    # shadow the top-level ``schemas`` package (``core/schemas``) for every
    # importer once this directory is on ``sys.path`` — that collision broke
    # ``core/agents/skill_gc.py`` in CI.
    try:
        from request_models import RecipeRequest, BrowserServiceScrapeRequest
    except ImportError:
        from browser.request_models import RecipeRequest, BrowserServiceScrapeRequest

    def _verify_scraper_secret(request: Request) -> None:
        """Audit P1-13 fix: scraper routes are unauthenticated by design today.

        Every scraper route now requires the shared webhook secret (same
        credential as the stealth relay) — failing closed on any production
        host and allowing a local dev/test bypass only. This prevents an
        anonymous caller from driving the headless browser once the
        Dockerfile copy step ships these modules publicly.
        """
        try:  # reuse the relay engine's shared check when available
            from server import _verify_stealth_secret  # type: ignore

            _verify_stealth_secret(request)
            return
        except ImportError as exc:
            logger.debug("browser.main: scraper secret module missing")
            pass
        expected = os.getenv("STEALTH_WEBHOOK_SECRET", "").strip()
        is_prod = bool(
            os.getenv("RENDER_SERVICE_NAME")
            or os.getenv("RENDER")
            or os.getenv("RENDER_ENV", "").strip().lower() in ("production", "prod")
            or os.getenv("ENV", "").strip().lower() in ("production", "prod")
        )
        if not expected:
            if is_prod:
                raise HTTPException(status_code=500, detail="STEALTH_WEBHOOK_SECRET is required in production")
            return
        import hmac as _hmac

        incoming = (
            request.headers.get("X-Stealth-Secret")
            or request.headers.get("X-Webhook-Secret")
            or request.headers.get("Authorization", "").replace("Bearer ", "").strip()
        )
        if not _hmac.compare_digest(incoming, expected):
            raise HTTPException(status_code=401, detail="Unauthorized: invalid or missing stealth secret")

    MAX_CONCURRENCY = int(os.getenv("SCRAPER_MAX_CONCURRENCY", "3"))
    TIMEOUT_SECONDS = int(os.getenv("SCRAPER_TIMEOUT_SECONDS", "45"))

    @app.post("/scrape", tags=["scraper"])
    async def scrape(request: BrowserServiceScrapeRequest, raw_request: Request):
        _verify_scraper_secret(raw_request)
        if not request.url:
            raise HTTPException(status_code=400, detail="URL is required")
        if not is_safe_url(request.url):
            raise HTTPException(
                status_code=400, detail="SSRF check failed: Unauthorized internal access"
            )
        import asyncio
        return await asyncio.to_thread(_scraper.fetch_page, request.url)

    @app.post("/browse", tags=["scraper"])
    async def browse(request: BrowseRequest, raw_request: Request):
        _verify_scraper_secret(raw_request)
        if not request.url:
            raise HTTPException(status_code=400, detail="URL is required")
        if not is_safe_url(request.url):
            raise HTTPException(
                status_code=400, detail="SSRF check failed: Unauthorized internal access"
            )
        return await _agent.navigate_and_interact(
            url=request.url,
            action=request.action or "fetch",
            selector=request.selector,
            text=request.text,
            wait_for=request.wait_for,
        )

    @app.post("/render", tags=["scraper"])
    async def render_preview(request: BrowseRequest, raw_request: Request):
        """Preview Browser stealth JS renderer powered by Obscura (zero Chromium)."""
        _verify_scraper_secret(raw_request)
        if not request.url:
            raise HTTPException(status_code=400, detail="URL is required")
        if not is_safe_url(request.url):
            raise HTTPException(
                status_code=400, detail="SSRF check failed: Unauthorized internal access"
            )
        from obscura_renderer import render_html_with_obscura  # noqa: PLC0415

        return await render_html_with_obscura(request.url, stealth=True)

    @app.post("/recipe", tags=["scraper"])
    async def recipe(request: RecipeRequest, raw_request: Request):
        _verify_scraper_secret(raw_request)
        if request.initial_url and not is_safe_url(request.initial_url):
            raise HTTPException(
                status_code=400, detail="SSRF check failed: Unauthorized internal access"
            )
        # Typed RecipeStep → plain dicts: the interpreter reads ``step.get(...)``
        # and would otherwise receive pydantic models.
        steps = [step.model_dump(exclude_none=True) for step in request.steps]
        return await _agent.execute_recipe(steps=steps, initial_url=request.initial_url)

    logger.info("Scraper browser routes registered successfully")

