"""Compatibility facade for deployment release identity.

The legacy path remains available for external services and existing guards.
New code may import :mod:`core.deployment.release_identity` directly.
"""
from core.deployment.release_identity import (  # noqa: F401
    Any,
    COMMIT_ENV_KEYS,
    _first_env,
    _PROCESS_STARTED_AT,
    build_release_payload,
    os,
    resolve_commit,
    time,
)
