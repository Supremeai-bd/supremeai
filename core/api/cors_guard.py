"""Core API response header sanitizer for credentialed CORS (#1036).

বাংলা মন্তব্য: অনুমোদিত allowlist-এ `Origin` না মিললে Starlette CORSMiddleware যেন
কখনোই `Access-Control-Allow-Credentials: true` ফাঁস না করে তা নিশ্চিত করে।
"""

from __future__ import annotations

from collections.abc import Iterable


def sanitize_cors_response_headers(
    headers: Iterable[tuple[bytes, bytes]],
    *,
    request_has_origin: bool,
) -> list[tuple[bytes, bytes]]:
    """Keep Access-Control-Allow-Credentials only when a concrete ACAO header exists."""
    items = list(headers)
    matched = False
    for key, val in items:
        if key.lower() == b"access-control-allow-origin":
            cleaned = val.strip()
            if cleaned and cleaned != b"*":
                matched = True
            else:
                matched = False
                break
    if matched:
        return items

    filtered = [pair for pair in items if pair[0].lower() != b"access-control-allow-credentials"]
    if request_has_origin:
        has_vary_origin = any(
            k.lower() == b"vary" and b"origin" in {p.strip().lower() for p in v.split(b",")}
            for k, v in filtered
        )
        if not has_vary_origin:
            for idx, (k, v) in enumerate(filtered):
                if k.lower() == b"vary":
                    filtered[idx] = (k, v + b", Origin")
                    break
            else:
                filtered.append((b"vary", b"Origin"))
    return filtered


class CoreStrictCorsMiddleware:
    """Pure-ASGI wrapper enforcing explicit-origin-only CORS credentials in Core apps."""

    def __init__(self, app):
        self._inner = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            return await self._inner(scope, receive, send)
        origin_present = any(name.lower() == b"origin" for name, _ in (scope.get("headers") or ()))

        async def _send_checked(event):
            if event.get("type") == "http.response.start":
                updated = sanitize_cors_response_headers(
                    event.get("headers") or (),
                    request_has_origin=origin_present,
                )
                event = {**event, "headers": updated}
            await send(event)

        return await self._inner(scope, receive, _send_checked)
