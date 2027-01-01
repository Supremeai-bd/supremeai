"""Dual-app core-contract guard (Supremeai-bd/supremeai#3215, public mirror #1450).

Root cause class (Maintainability Audit 2026-12-31): ``apps/gateway`` carries
two independently maintained FastAPI apps:

* ``gateway.main.create_app()`` — the CI/app-factory app (issue #336 lineage)
  that ``apps/gateway/tests/`` and ``gateway/__init__.py`` exercise, and
* ``gateway.service.app.app`` — the PRODUCTION app the Dockerfile actually
  runs (``CMD uvicorn gateway.service.app:app``).

Nothing failed loudly while the two surfaces drifted: production behaviour was
only exercised by the top-level ``tests/`` suite, while the satellite suite kept
validating the other app. This guard pins the shared core contract so drift on
either side fails CI here instead of surfacing as a silent production
502/500 (the #1471/#1473 false-healthy failure class).

What this guard deliberately does NOT decide: which app should survive the
eventual unification. That is an admin-scale refactor and stays out of scope
here (Rule 15 right-sized slice; see the claim comment on #3215).

বাংলা সারসংক্ষেপ: দুই অ্যাপের core route surface একসাথে পিন করে ভবিষ্যৎ drift
CI-তে ধরা — production অ্যাপ এখন থেকে satellite-স্তরের টেস্টেও কভারড।

fastapi import only; offline; house dual-mode style.
"""
from __future__ import annotations

import importlib
from functools import lru_cache

import pytest

fastapi = pytest.importorskip("fastapi")

CORE_CONTRACT_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/health"),
        ("GET", "/healthz"),
        ("GET", "/v1/models"),
        ("POST", "/v1/chat/completions"),
    }
)

PRODUCTION_PROBE_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/readyz"),
        ("GET", "/release"),
    }
)

PUBLIC_INIT_EXPORTS = (
    "create_app",
    "GATEWAY_VERSION",
    "error_response",
    "load_config",
    "parse_routing_policy",
)


def _route_map(app: object) -> set[tuple[str, str]]:
    """Flatten an ASGI/FastAPI app into a {(method, path)} set.

    Mounts and WebSocket routes carry no HTTP method set and are skipped —
    the core contract is plain HTTP.
    """
    routes: set[tuple[str, str]] = set()
    for r in getattr(app, "routes", []):
        methods = getattr(r, "methods", None)
        path = getattr(r, "path", None)
        if not methods or not path:
            continue
        for m in methods:
            routes.add((m.upper(), path))
    return routes


@lru_cache(maxsize=1)
def _ci_app() -> object:
    """The CI/app-factory app (gateway.main), offline-configured.

    Same wiring the neighbouring satellite tests use (e.g.
    test_unified_submodules.py): create_app(config=base_config()).
    """
    from gateway.main import create_app
    from gateway.tests.test_streaming_gateway import base_config

    return create_app(config=base_config())


@lru_cache(maxsize=1)
def _production_app() -> object:
    """The production app module (gateway.service.app) — what the image runs.

    The top-level suite (tests/test_chat_completion_extraction.py and peers)
    already imports this module unconditionally, so a plain import here is
    CI-proven safe.
    """
    return importlib.import_module("gateway.service.app").app


def test_core_contract_routes_present_in_both_apps() -> None:
    """Both apps must serve the credential-free probe + OpenAI core surface."""
    ci_routes = _route_map(_ci_app())
    prod_routes = _route_map(_production_app())

    missing_ci = sorted(CORE_CONTRACT_ROUTES - ci_routes)
    missing_prod = sorted(CORE_CONTRACT_ROUTES - prod_routes)

    assert not missing_ci, (
        "gateway.main (CI app) lost core-contract routes: "
        f"{missing_ci}; currently serves {sorted(ci_routes)}"
    )
    assert not missing_prod, (
        "gateway.service.app (PRODUCTION app) lost core-contract routes: "
        f"{missing_prod}; currently serves {sorted(prod_routes)}"
    )


def test_production_probe_surface_intact() -> None:
    """Production app keeps its documented probe surface (/readyz, /release)."""
    prod_routes = _route_map(_production_app())
    missing = sorted(PRODUCTION_PROBE_ROUTES - prod_routes)
    assert not missing, (
        "gateway.service.app probe surface drifted (README documents "
        f"/readyz and /release): missing {missing}"
    )


def test_ci_app_satellite_health_inventory_intact() -> None:
    """CI app keeps the satellite health inventory the suite relies on.

    test_unified_submodules.py (and the ops runbooks) drive
    /command/health, /agents/health, /skills/health, /mcp/health — if one of
    these disappears from gateway.main, that suite breaks silently.
    """
    ci_routes = _route_map(_ci_app())
    for path in ("/command/health", "/agents/health", "/skills/health", "/mcp/health"):
        assert ("GET", path) in ci_routes, f"gateway.main lost GET {path}"


def test_gateway_init_public_surface_imports() -> None:
    """Package re-export surface stays importable while the dual-app topology exists.

    gateway/__init__.py re-exports from ``.main``; until the unification lands
    that surface is a public contract (issue #3215 flags the contradiction —
    pin it so any change here is conscious, never accidental).
    """
    pkg = importlib.import_module("gateway")
    missing = [name for name in PUBLIC_INIT_EXPORTS if not hasattr(pkg, name)]
    assert not missing, f"gateway package lost public exports: {missing}"
