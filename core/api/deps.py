# backend/api/deps.py
"""Canonical Dependency Re-export Module (Unified Auth DI - Audit B-006 Fix).

All authentication and infrastructure dependencies are canonically defined in
`api.dependencies`. This module re-exports them so existing callers keep working
with 100% architectural consistency and without duplicate authentication bypass logic.

Issue #685 (Domain 15) correlation contract: this module intentionally adds no
logging of its own — request correlation ids are established once per request by
the RequestContextMiddleware / SupremeContextMiddleware pair (X-Correlation-ID →
X-Request-ID → fresh UUID) and flow through loguru's contextualize scope into
every log line emitted by the resolved dependencies and their routes. The DI
layer in `api.dependencies` already threads `request.state.correlation_id` into
ErrorEvents (see verify_autonomous_agent_token).
"""

from __future__ import annotations

import sys as _sys

from core.api.dependencies import (  # noqa: F401 — canonical re-export module (__all__ below)
    get_ai_integrator,  # noqa: F401
    get_current_admin,  # noqa: F401
    get_current_tenant,  # noqa: F401
    get_current_user_token,  # noqa: F401
    get_fitness_engine,  # noqa: F401
    get_rate_limiter,  # noqa: F401
    get_tenant_db,  # noqa: F401
    verify_autonomous_agent_token,  # noqa: F401
)

# Dual-namespace self-alias: `core.<mod>` and `<mod>` must be one module object.
_sys.modules.setdefault("api.deps", _sys.modules[__name__])
_sys.modules.setdefault("core.api.deps", _sys.modules[__name__])
_parent_pkg = _sys.modules.get("api") or _sys.modules.get("core.api")
if _parent_pkg is not None:
    _sys.modules.setdefault("api", _parent_pkg)
    _sys.modules.setdefault("core.api", _parent_pkg)


__all__ = [
    "get_ai_integrator",
    "get_current_admin",
    "get_current_tenant",
    "get_current_user_token",
    "get_fitness_engine",
    "get_rate_limiter",
    "get_tenant_db",
    "verify_autonomous_agent_token",
]
