"""Strict CORS credentials header guard for the Gateway ASGI stack (#1036).

বাংলা মন্তব্য: Starlette-এর CORSMiddleware(allow_credentials=True) প্রতিটি সাধারণ ও
preflight রেসপন্সে শর্তহীনভাবে `Access-Control-Allow-Credentials: true` যোগ করে,
এমনকি যখন `Origin` অনুমোদিত তালিকায় মেলে না (যেমন 400 Disallowed CORS origin বা
অনুমোদনহীন Origin থেকে GET /health)। এই পিওর-ASGI মিডলওয়্যারটি নিশ্চিত করে যে কেবল
যখন বৈধ নন-ওয়াইল্ডকার্ড `Access-Control-Allow-Origin` সেট হয়েছে তখনই credentials
হেডার পাঠানো হবে।
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


class GatewayStrictCorsMiddleware:
    """Strip Access-Control-Allow-Credentials unless an explicit ACAO header matched."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Callable[..., Any], send: Callable[..., Any]) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        req_headers = scope.get("headers") or ()
        has_origin = any(k.lower() == b"origin" for k, _ in req_headers)

        async def _guarded_send(message: dict[str, Any]) -> None:
            if message.get("type") == "http.response.start":
                raw = list(message.get("headers") or ())
                acao_values = [
                    v.strip()
                    for k, v in raw
                    if k.lower() == b"access-control-allow-origin"
                ]
                explicit_origin_matched = bool(acao_values) and all(v and v != b"*" for v in acao_values)
                if not explicit_origin_matched:
                    raw = [(k, v) for k, v in raw if k.lower() != b"access-control-allow-credentials"]
                    if has_origin and not any(k.lower() == b"vary" and b"origin" in v.lower() for k, v in raw):
                        vary_idx = next((i for i, (k, _) in enumerate(raw) if k.lower() == b"vary"), None)
                        if vary_idx is None:
                            raw.append((b"vary", b"Origin"))
                        else:
                            prev_k, prev_v = raw[vary_idx]
                            raw[vary_idx] = (prev_k, prev_v + b", Origin")
                    message = {**message, "headers": raw}
            await send(message)

        await self.app(scope, receive, _guarded_send)
