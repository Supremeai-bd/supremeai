"""#2455/#2451 F2: Worker ও বিচ্ছিন্ন Tiny Brain-এর header regression guard।"""

import pytest
from fastapi.testclient import TestClient
from worker import app as worker_app

from core.middleware.security import SECURITY_HEADERS as CORE_SECURITY_HEADERS
from core.services.brain import main as brain_main
from gateway.middleware.security_headers import (
    SECURITY_HEADERS as GATEWAY_SECURITY_HEADERS,
)


def _assert_headers(response, expected: dict[str, str]) -> None:
    for name, value in expected.items():
        assert response.headers.get(name) == value, (
            f"missing or changed response header: {name}"
        )


@pytest.mark.unit
def test_brain_header_policy_matches_isolated_gateway_baseline():
    # বাংলা: Brain image-এ Gateway package নেই; এই parity guard local fallback-কে SSOT-তে বাঁধে।
    assert brain_main.BRAIN_SECURITY_HEADERS == GATEWAY_SECURITY_HEADERS


@pytest.mark.unit
def test_brain_security_headers_cover_health_and_not_found_responses():
    client = TestClient(brain_main.app)

    health = client.get("/health")
    assert health.status_code == 200
    _assert_headers(health, GATEWAY_SECURITY_HEADERS)

    missing = client.get("/not-a-brain-route")
    assert missing.status_code == 404
    _assert_headers(missing, GATEWAY_SECURITY_HEADERS)


@pytest.mark.unit
def test_brain_cors_preflight_keeps_cors_and_security_headers():
    origin = "https://supremeai-studio.pages.dev"
    response = TestClient(brain_main.app).options(
        "/health",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "GET",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
    _assert_headers(response, GATEWAY_SECURITY_HEADERS)


@pytest.mark.unit
def test_deployed_worker_entrypoint_adds_security_headers_on_health_and_errors():
    # বাংলা: service_registry-এর `worker:app` shim = core/worker.py → core.worker_service:app।
    client = TestClient(worker_app)

    health = client.get("/health")
    assert health.status_code == 200
    assert health.headers["x-supreme-version"] == "worker"
    _assert_headers(health, CORE_SECURITY_HEADERS)

    missing = client.get("/not-a-worker-route")
    assert missing.status_code == 404
    _assert_headers(missing, CORE_SECURITY_HEADERS)
