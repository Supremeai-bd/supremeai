"""#2451 F3: Worker provenance-এ release identity SSOT-এর regression tests।"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.execution import worker_service
from core.deployment.release_identity import COMMIT_ENV_KEYS

LEGACY_COMMIT_ENV_KEYS = (
    "SUPREMEAI_DEPLOYED_COMMIT_SHA",
    "SUPREMEAI_COMMIT_SHA",
)
BUILD_METADATA_ENV_KEYS = (
    "SUPREMEAI_EXPECTED_COMMIT_SHA",
    "SUPREMEAI_DEPLOYED_BUILD_TIME",
    "SUPREMEAI_BUILD_TIME",
    "SUPREME_BUILD_TIME",
)


@pytest.fixture(autouse=True)
def _clear_build_metadata_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """বাংলা: প্রতিটি test-এ পরিচ্ছন্ন build env রাখি, যাতে host CI env ফল বদলাতে না পারে।"""
    for key in (*COMMIT_ENV_KEYS, *LEGACY_COMMIT_ENV_KEYS, *BUILD_METADATA_ENV_KEYS):
        monkeypatch.delenv(key, raising=False)


@pytest.mark.unit
def test_render_commit_populates_worker_build_payload_and_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    commit = "a" * 40
    monkeypatch.setenv("RENDER_GIT_COMMIT", commit)
    monkeypatch.setenv("SUPREMEAI_DEPLOYED_COMMIT_SHA", "b" * 40)
    monkeypatch.setenv("SUPREMEAI_EXPECTED_COMMIT_SHA", commit)

    async def queue_available() -> tuple[bool, str | None]:
        return True, None

    monkeypatch.setattr(worker_service, "_queue_available", queue_available)
    response = TestClient(worker_service.app).get("/health/ready")

    assert response.status_code == 200
    assert response.headers["x-supreme-commit-sha"] == commit
    build = response.json()["build"]
    assert build["deployed_commit"] == commit
    assert build["expected_commit"] == commit
    assert build["fresh"] is True
    assert build["reason"] == "match"


@pytest.mark.unit
def test_worker_provenance_keeps_stale_expected_sha_detection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deployed = "c" * 40
    expected = "d" * 40
    monkeypatch.setenv("RENDER_GIT_COMMIT", deployed)
    monkeypatch.setenv("SUPREMEAI_EXPECTED_COMMIT_SHA", expected)

    build = worker_service._build_freshness()

    assert build["deployed_commit"] == deployed
    assert build["expected_commit"] == expected
    assert build["fresh"] is False
    assert build["reason"] == "stale"


@pytest.mark.unit
def test_legacy_worker_commit_alias_is_used_when_release_ssot_is_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deployed = "e" * 40
    monkeypatch.setenv("SUPREMEAI_DEPLOYED_COMMIT_SHA", deployed)

    build = worker_service._build_freshness()

    assert build["deployed_commit"] == deployed
    assert build["expected_commit"] == "unknown"
    assert build["fresh"] is True
    assert build["reason"] == "no_expected_sha"


@pytest.mark.unit
def test_build_time_uses_the_worker_header_source_when_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    build_time = "2026-01-02T03:04:05Z"
    monkeypatch.setenv("RENDER_GIT_COMMIT", "f" * 40)
    monkeypatch.setenv("SUPREME_BUILD_TIME", build_time)

    assert worker_service._build_freshness()["build_time"] == build_time


@pytest.mark.unit
def test_missing_commit_stays_unknown_instead_of_inventing_provenance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SUPREMEAI_COMMIT_SHA", "unknown")

    build = worker_service._build_freshness()

    assert build["deployed_commit"] == "unknown"
    assert build["expected_commit"] == "unknown"
    assert build["fresh"] is True
    assert build["reason"] == "not_configured"
