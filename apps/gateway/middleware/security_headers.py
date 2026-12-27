"""gateway/middleware/security_headers.py — baseline security headers on every response (#1728).

# বাংলা: পাবলিক গেটওয়ে সারফেস (service/app.py, uvicorn origin) এখন পর্যন্ত একটিও
# বেসলাইন সিকিউরিটি হেডার দেয় না (live probe 2026-10-27: HSTS/CSP/XFO/XCTO সব
# অনুপস্থিত, HEAD / 405) — এই মিডলওয়্যার প্রতিটি রেসপন্সে সেগুলো স্ট্যাম্প করে।

Contract (additive, P2-safe, #1728 AC1-AC4):
- Pure-ASGI header injection on ``http.response.start`` — never touches the
  body, never buffers, SSE-safe (no BaseHTTPMiddleware in the stream path).
- SET semantics (replace, not append): exactly one occurrence of each header
  per response — never duplicated (browsers resolve duplicate security headers
  inconsistently; CSP duplicates intersect and can break). The middleware value
  uniformly wins (defense-in-depth: no route can weaken XFO/XCTO by accident).
- CSP ENFORCED since the #1728 AC3 flip (2026-12-27 audit follow-up):
  ``Content-Security-Policy`` carries the JSON-API lockdown policy on every
  non-HTML response. The single interactive HTML surface (the model-bindings
  admin dashboard, inline script) keeps the report-only variant — enforcing
  'none' there would blank the page; everything else is a JSON API where
  'none' cannot break a document that never renders.
- HSTS ``includeSubDomains`` is safe here (anti-pattern checked): the service
  host is a Render leaf host (*.onrender.com); the platform terminates TLS for
  every path beneath it and no HTTP-only internal host exists under it.
- Stdlib + starlette only; no new dependencies.

Mount (must be added AFTER the CORS middleware so it is OUTERMOST — Starlette
``add_middleware`` prepends; outermost = stamped on every response, CORS
preflight included):
    from gateway.middleware.security_headers import SecurityHeadersMiddleware
    app.add_middleware(SecurityHeadersMiddleware)

Local test:
    pytest gateway/tests/test_security_headers.py
"""

from __future__ import annotations

from typing import Any

from starlette.datastructures import MutableHeaders
from starlette.types import Message

from gateway.middleware.http_header_middleware import HttpHeaderMiddleware

# #1728 proposal step 1: the four baseline headers + the two optional hardeners.
# Post-flip (#1728 AC3, 2026-12-27): CSP is ENFORCED via
# Content-Security-Policy; stamp() downgrades text/html responses (the
# single-file admin dashboard) back to the report-only variant.
CSP_POLICY = (
    "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)

SECURITY_HEADERS: dict[str, str] = {
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": CSP_POLICY,
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "interest-cohort=()",
}


class SecurityHeadersMiddleware(HttpHeaderMiddleware):
    """Stamp the baseline security headers onto every HTTP response."""

    def stamp(self, message: Message, state: Any = None) -> None:
        # SET semantics (replace, not append): the docstring contract requires
        # exactly one occurrence of each header per response.
        headers = MutableHeaders(scope=message)
        for name, value in SECURITY_HEADERS.items():
            headers[name] = value
        # CSP enforce flip (#1728 AC3): enforced everywhere except text/html —
        # the model-bindings admin dashboard is an interactive single-file
        # page (inline script) that 'none' would blank; it keeps the
        # report-only variant so violations stay visible without breakage.
        # Exactly one CSP variant per response (SET semantics preserved).
        if "text/html" in headers.get("content-type", ""):
            del headers["Content-Security-Policy"]
            headers["Content-Security-Policy-Report-Only"] = CSP_POLICY
