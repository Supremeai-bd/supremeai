"""Regression tests for strict CORS credentials emission (#1036).

বাংলা মন্তব্য: ইস্যু #1036 যাচাই করে যে অনুমোদিত allowlist-এর বাইরের কোনো Origin-এ
(যেমন https://evil-attacker.example) বা Origin-বিহীন রিকোয়েস্টে কখনোই
`Access-Control-Allow-Credentials: true` হেডার পাঠানো হবে না, অথচ বৈধ Origin-এ
`Access-Control-Allow-Origin` ও `Access-Control-Allow-Credentials: true` উভয়ই অক্ষুণ্ণ থাকবে।
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient

from core.api.cors_guard import CoreStrictCorsMiddleware
from gateway.service.cors_guard import GatewayStrictCorsMiddleware


def _build_app(wrapper_cls) -> FastAPI:
    app = FastAPI()

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["https://supremeai-studio.pages.dev", "http://localhost:3000"],
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )
    app.add_middleware(wrapper_cls)
    return app


def test_disallowed_origin_never_receives_allow_credentials_on_get_or_options() -> None:
    for cls in (GatewayStrictCorsMiddleware, CoreStrictCorsMiddleware):
        client = TestClient(_build_app(cls))

        res_get = client.get("/health", headers={"Origin": "https://evil-attacker.example"})
        assert res_get.status_code == 200
        assert "access-control-allow-origin" not in res_get.headers
        assert "access-control-allow-credentials" not in res_get.headers
        assert "origin" in res_get.headers.get("vary", "").lower()

        res_opt = client.options(
            "/health",
            headers={
                "Origin": "https://evil-attacker.example",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert res_opt.status_code == 400
        assert "access-control-allow-origin" not in res_opt.headers
        assert "access-control-allow-credentials" not in res_opt.headers
        assert "origin" in res_opt.headers.get("vary", "").lower()

        res_no_origin = client.get("/health")
        assert "access-control-allow-credentials" not in res_no_origin.headers


def test_allowed_origin_preserves_acao_and_allow_credentials() -> None:
    for cls in (GatewayStrictCorsMiddleware, CoreStrictCorsMiddleware):
        client = TestClient(_build_app(cls))
        origin = "https://supremeai-studio.pages.dev"

        res_get = client.get("/health", headers={"Origin": origin})
        assert res_get.headers.get("access-control-allow-origin") == origin
        assert res_get.headers.get("access-control-allow-credentials") == "true"

        res_opt = client.options(
            "/health",
            headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
        )
        assert res_opt.status_code == 200
        assert res_opt.headers.get("access-control-allow-origin") == origin
        assert res_opt.headers.get("access-control-allow-credentials") == "true"


def test_gateway_live_app_mounts_cors_and_strips_evil_origin_credentials() -> None:
    from gateway.service.app import app as gateway_app

    client = TestClient(gateway_app)
    evil = client.get("/healthz", headers={"Origin": "https://evil-attacker.example"})
    assert "access-control-allow-origin" not in evil.headers
    assert "access-control-allow-credentials" not in evil.headers
