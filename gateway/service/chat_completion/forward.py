"""forward slice of gateway.service.chat_completion — moved verbatim (E1 split, #2081)."""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Optional

from fastapi import HTTPException, Request

from . import _seam

logger = logging.getLogger("supremeai.gateway")

def _core_api_base() -> Optional[str]:
    """Core API base URL. Fail-closed: unset ⇒ None in production (no fake success)."""
    raw = os.getenv("CORE_API_URL", "").strip().rstrip("/")
    if raw:
        return raw
    env = os.getenv("ENVIRONMENT", os.getenv("ENV", "")).strip().lower()
    if env in ("production", "prod"):
        logger.error(
            "CORE_API_URL is not configured — the agent tool surface cannot reach "
            "core in production."
        )
        return None
    # Local development only (same policy as core/services/worker/main.py).
    return "http://localhost:8000"

async def _forward_agent_request(
    method: str,
    path: str,
    request: Request,
    body: Optional[dict] = None,
    timeout: float = 30.0,
) -> dict:
    """Forward one agent-tool request to core; never invent a result."""
    base = _seam('_core_api_base')()
    if base is None:
        raise HTTPException(
            status_code=503,
            detail="agent tool surface unavailable: CORE_API_URL is not configured",
        )
    import httpx

    headers = {"Accept": "application/json"}
    bearer = request.headers.get("authorization")
    if bearer:
        headers["Authorization"] = bearer
    core_key = request.headers.get("x-supremeai-key")
    if core_key:
        headers["X-SupremeAI-Key"] = core_key

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.request(method, f"{base}{path}", headers=headers, json=body)
    except httpx.HTTPError as exc:
        logger.error(f"agent tool proxy: core unreachable at {base}{path}: {type(exc).__name__}")
        raise HTTPException(
            status_code=503,
            detail=f"core API unreachable for agent tools ({type(exc).__name__})",
        )

    try:
        payload = resp.json()
    except ValueError:
        raise HTTPException(status_code=502, detail="core API returned a non-JSON agent response")

    if resp.status_code >= 500:
        raise HTTPException(
            status_code=502,
            detail="core API failed while handling the agent tool request",
        )
    if resp.status_code >= 400:
        detail = payload.get("detail") if isinstance(payload, dict) else payload
        raise HTTPException(status_code=resp.status_code, detail=detail)
    if not isinstance(payload, dict):
        raise HTTPException(status_code=502, detail="core API returned an unexpected agent payload")
    return payload

async def _fetch_untrusted_web_contexts(
    messages: Any,
    fetch_web_context: Any,
    fetch_url_context: Any,
) -> tuple[Any, Any]:
    """Run the web-grounding and URL-open context fetches concurrently.

    Both fetchers are independent ``to_thread`` jobs feeding untrusted
    context blocks, so a slow page scrape must never delay a fresh-info
    search (or vice versa). Each task fails open on its own: any problem
    means "no block", never a failed chat request.
    """
    web_task = asyncio.to_thread(fetch_web_context, messages) if fetch_web_context else None
    url_task = asyncio.to_thread(fetch_url_context, messages) if fetch_url_context else None
    if web_task is None and url_task is None:
        return None, None
    results = await asyncio.gather(
        *[t for t in (web_task, url_task) if t is not None], return_exceptions=True
    )
    # Positional map back: results cover only the submitted tasks, in order.
    if web_task is not None and url_task is not None:
        web_res, url_res = results[0], results[1]
    elif web_task is not None:
        web_res, url_res = results[0], None
    else:
        web_res, url_res = None, results[0]
    web_context = None if isinstance(web_res, BaseException) else web_res
    url_context = None if isinstance(url_res, BaseException) else url_res
    if isinstance(web_res, BaseException):
        logger.warning("Web grounding skipped (%s)", type(web_res).__name__)
    if isinstance(url_res, BaseException):
        logger.warning("URL open skipped (%s)", type(url_res).__name__)
    return web_context, url_context
