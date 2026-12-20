"""Gateway-side `/release` identity — mirrors the ``core/release_info.py`` SSOT.

The gateway container (``gateway/Dockerfile``, the ``supremeai-api`` Render
service) ships only ``gateway/``; ``core`` is not importable there, so a
``from core.release_info import ...`` inside a route raised
``ModuleNotFoundError`` -> HTTP 500 in production. This module is the gateway's
copy of the same contract: identical commit-env order, identical honest
fallback (empty string, never a fabricated SHA) and identical leading key
order. ``tests/test_gateway_release_info_parity.py`` fails the moment the two
drift, so this is a mirror, not a second source of truth.

What stays gateway-specific: ``started_at`` / ``uptime_seconds`` come from the
caller (``app.py`` captures them once at process start; uptime is monotonic so
a wall-clock jump cannot move it) and the service default is ``supremeai-api``.
"""

from __future__ import annotations

import os
from typing import Any

# Must equal core.release_info.COMMIT_ENV_KEYS (parity-tested).
COMMIT_ENV_KEYS = (
    "RENDER_GIT_COMMIT",
    "GIT_COMMIT",
    "GITHUB_SHA",
    "COMMIT_SHA",
    "SUPREME_COMMIT_SHA",
    "APP_COMMIT",
)
SERVICE_ENV_KEYS = ("RENDER_SERVICE_NAME", "SUPREMEAI_SERVICE_NAME", "SERVICE_NAME")
ENVIRONMENT_ENV_KEYS = ("RENDER_ENV", "ENV", "SUPREMEAI_ENV")
BUILD_ENV_KEYS = ("RENDER_DEPLOY_ID", "RENDER_INSTANCE_ID", "BUILD_ID")
DEFAULT_SERVICE = "supremeai-api"


def _env_values(keys: tuple[str, ...]) -> list[str]:
    return [v for v in (os.getenv(k, "").strip() for k in keys) if v]


def resolve_commit() -> str:
    """Deployment commit SHA, or "" when unknown — never a placeholder SHA."""
    known = [v for v in _env_values(COMMIT_ENV_KEYS) if v.lower() != "unknown"]
    return known[0] if known else ""


def build_release_payload(
    *,
    started_at: str,
    service: str | None = None,
    environment: str | None = None,
) -> dict[str, Any]:
    """Leading keys in the SSOT order: service, environment, commit, build_id, started_at.

    Callers append their own trailing keys (uptime, capabilities) after these.
    """
    return {
        "service": service or next(iter(_env_values(SERVICE_ENV_KEYS)), DEFAULT_SERVICE),
        "environment": environment or next(iter(_env_values(ENVIRONMENT_ENV_KEYS)), "production"),
        "commit": resolve_commit(),
        "build_id": next(iter(_env_values(BUILD_ENV_KEYS)), ""),
        "started_at": started_at,
    }
