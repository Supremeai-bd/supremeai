"""Server-side render proxy for the in-app browser (SSRF-hardened).

Split out of the former single-module api/routes/browser.py verbatim.
Uses stdlib urllib only (no third-party http client) so the route cannot be
dropped because of a missing optional dependency at import time.
"""

import html
import os
import secrets
import threading
import time

from fastapi import APIRouter, HTTPException, Response

from core.configuration.config_parsers import parse_origin_list
from core.monitoring.logging_config import logger
from core.security.protection.safe_http import (
    BlockedDestinationError,
    ResponseTooLargeError,
    fetch_public,
    host_is_public,
)
from core.url_policy import BLOCKED_V4_NETWORKS, BLOCKED_V6_NETWORKS

from . import router  # বাংলা মন্তব্য (#1580): relative — যে প্যাকেজ-কপি লোড হয় তার router-এই রুট বসে

_PROXY_BODY_LIMIT = 5 * 1024 * 1024

# বাংলা মন্তব্য: ইন-অ্যাপ ব্রাউজার proxy (public) — বাহিরের সাইট X-Frame-Options/frame-ancestors দিয়ে
# iframe ব্লক করে, তাই সার্ভার-সাইড ফেচ করে iframe-এ রেন্ডার করা হয়। SSRF প্রতিরোধ জরুরি।


def _host_is_blocked(hostname: str) -> bool:
    """Fail-closed host screen (DNS error ⇒ blocked).

    বাংলা মন্তব্য (#1580): আগে এখানে নিজস্ব (দুর্বলতর — CGNAT/IPv4-mapped নেই) network
    তালিকা ছিল; এখন একমাত্র policy SSOT `core.url_policy` (safe_http মারফত)।
    """
    return not host_is_public(hostname)


# বাংলা: পুরনো নাম (package `__init__` re-export parity) — এখন SSOT-এর পূর্ণ তালিকা।
_BLOCKED_NETS = [*BLOCKED_V4_NETWORKS, *BLOCKED_V6_NETWORKS]


def _frame_ancestors_sources() -> str:
    """Build the CSP ``frame-ancestors`` source list for the render proxy.

    SEC-HARDEN P6: the proxy previously sent ``frame-ancestors *`` (plus a
    non-standard ``X-Frame-Options: ALLOWALL``). That let ANY third-party site
    embed the proxy — a clickjacking / UI-redressing surface. Now only the
    app's own surface (``'self'``) plus every operator-configured frontend
    origin (``ALLOWED_ORIGINS``) may frame it. Never ``*``.
    """
    sources = ["'self'"]
    # Roadmap 1.4 (issue #1173): canonical parser — comma ছাড়াও JSON-array
    # ফরম্যাটে সেট করা ALLOWED_ORIGINS-ও সঠিকভাবে পার্স হয়।
    for origin in parse_origin_list(os.getenv("ALLOWED_ORIGINS", "")):
        sources.append(origin)
    return " ".join(sources)


# ─── Issue #1669 (CRITICAL): ticket-based auth for the render proxy ──────────
# JWT কখনো URL query-তে যাবে না (logs/history/Referer leak)। এখন flow:
#   1) ফ্রন্টএন্ড header-auth দিয়ে POST /api/browser/render-ticket কল করে
#   2) সার্ভার এক-ব্যবহারযোগ্য, 60s-TTL টিকেট জেনারেট করে (crypto-random)
#   3) iframe src = /api/browser/render?url=…&ticket=… — টিকেট consume হয়
# Query-token সরাসরি যাচাই-ই হত না (router guard header চায়) — ফাঁস ছাড়া
# কোনো কাজ ছিল না; এখন URL-এ শুধু অননুকলনযোগ্য (unguessable) এককালীন ticket থাকে।
_TICKET_TTL_SECONDS = 60
_TICKETS: dict[str, float] = {}
_TICKETS_LOCK = threading.Lock()


def _purge_expired_tickets(now: float) -> None:
    stale = [t for t, exp in _TICKETS.items() if exp <= now]
    for t in stale:
        _TICKETS.pop(t, None)


def _issue_ticket() -> str:
    ticket = secrets.token_urlsafe(32)
    with _TICKETS_LOCK:
        _purge_expired_tickets(time.time())
        _TICKETS[ticket] = time.time() + _TICKET_TTL_SECONDS
    return ticket


def _consume_ticket(ticket: str | None) -> bool:
    """One-time consume: valid, unexpired ticket হলে তা মুছে True ফেরত।"""
    if not ticket:
        return False
    now = time.time()
    with _TICKETS_LOCK:
        exp = _TICKETS.pop(ticket, None)
    return exp is not None and exp > now


@router.post("/render-ticket")
def issue_render_ticket():
    """Issue a short-lived ONE-TIME ticket for the iframe render proxy.

    Lives on the header-authenticated router — the browser attaches the JWT
    as an Authorization header (never in a URL).
    """
    return {"ticket": _issue_ticket(), "expires_in": _TICKET_TTL_SECONDS}


# The render GET is mounted WITHOUT the header-auth guard: iframe requests
# cannot attach Authorization headers. Auth = the single-use ticket above.
render_public_router = APIRouter(prefix="/api/browser", tags=["browser"])


@render_public_router.get("/render")
def render_proxy(url: str, ticket: str = ""):
    """Server-side web proxy so the in-app browser can render sites that block iframes.

    Uses stdlib urllib only (no third-party http client) so the route cannot be dropped
    because of a missing optional dependency at import time.
    """
    # Issue #1669: fail-closed ticket auth — no/invalid/reused ticket → 401.
    if not _consume_ticket(ticket):
        raise HTTPException(
            status_code=401,
            detail="Valid one-time render ticket required (obtain via POST /api/browser/render-ticket).",
        )
    # বাংলা মন্তব্য (#1580): আগে hostname-চেকের পর urllib নিজে resolve + redirect অনুসরণ করত —
    # DNS-rebind বা `302 → internal` দিয়ে চেক পার হওয়া যেত (CodeQL py/full-ssrf)। এখন
    # `fetch_public` প্রতিটি hop-এ সব address যাচাই করে যাচাইকৃত IP-তেই connect করে।
    try:
        upstream = fetch_public(
            url,
            headers={"User-Agent": "SupremeAI-Browser/1.0"},
            timeout=20.0,
            body_limit=_PROXY_BODY_LIMIT,
        )
    except BlockedDestinationError as e:
        raise HTTPException(status_code=400, detail="Blocked or unresolvable host.") from e
    except ResponseTooLargeError as e:
        # বাংলা মন্তব্য (#2718): chunk-ভিত্তিক পড়া — 5MB ছাড়ালেই সাথে সাথে abort (502)।
        raise HTTPException(status_code=502, detail="Response too large to proxy.") from e
    except Exception as e:
        logger.error(f"Render proxy error: {e!s}")
        raise HTTPException(status_code=502, detail="Failed to fetch the requested URL.") from e
    if upstream.status >= 400:
        logger.error(f"Render proxy upstream error: {upstream.status}")
        raise HTTPException(status_code=502, detail=f"Upstream returned {upstream.status}.")
    ctype = upstream.header("Content-Type")
    data = upstream.body
    proxy_headers = {
        "Cache-Control": "no-store",
        # SEC-HARDEN P6: never ALLOWALL / frame-ancestors * — only the app's
        # own surfaces may embed the proxy response (prevents clickjacking).
        "X-Frame-Options": "SAMEORIGIN",
        "Content-Security-Policy": f"frame-ancestors {_frame_ancestors_sources()}",
    }
    if "text/html" in ctype:
        text = data.decode("utf-8", errors="replace")
        # বাংলা মন্তব্য (#1580): চূড়ান্ত (redirect-পরবর্তী) URL, HTML-escaped — আগে কাঁচা `url`
        # attribute-এ বসত; `"` থাকলে আমাদের origin-এ markup/script ঢোকানো যেত।
        base_tag = f'<base href="{html.escape(upstream.url, quote=True)}">'
        if "<head" in text:
            text = text.replace("<head", f"<head>{base_tag}", 1)
        elif "<HEAD" in text:
            text = text.replace("<HEAD", f"<HEAD>{base_tag}", 1)
        else:
            text = base_tag + text
        return Response(
            content=text,
            media_type="text/html; charset=utf-8",
            headers=proxy_headers,
        )
    return Response(
        content=data, media_type=ctype or "application/octet-stream", headers=proxy_headers
    )
