"""`/admin-api/test-service` must only probe registered service URLs (CodeQL py/full-ssrf).

বাংলা: আগে admin যেকোনো URL (যেমন cloud metadata 169.254.169.254) fetch করাতে পারত।
এখন অ-নিবন্ধিত URL-এ কোনো আউটবাউন্ড অনুরোধই হয় না; নিবন্ধিত URL রেজিস্ট্রির স্ট্রিং দিয়েই fetch হয়।
"""

from __future__ import annotations

import asyncio

import httpx
from core.api.routes import health_aggregation as ha


def _mock_client(seen: list[str]) -> httpx.AsyncClient:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, text="ok")

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_unregistered_url_is_refused_without_outbound_request(monkeypatch):
    seen: list[str] = []
    monkeypatch.setattr(ha, "get_shared_async_client", lambda: _mock_client(seen))
    out = asyncio.run(ha.test_specific_service("http://169.254.169.254/latest/meta-data/"))
    assert out["success"] is False
    assert "not a registered service" in out["error"]
    assert seen == []


def test_registered_url_is_probed_with_registry_string(monkeypatch):
    seen: list[str] = []
    monkeypatch.setattr(ha, "get_shared_async_client", lambda: _mock_client(seen))
    registered = ha.LLM_PROVIDERS["openai"]["url"]
    out = asyncio.run(ha.test_specific_service(registered + "/"))  # trailing slash normalized
    assert out["success"] is True
    assert out["status_code"] == 200
    assert seen == [registered]
