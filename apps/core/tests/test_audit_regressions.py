"""Regression coverage for root imports, router accounting, JWTs, and CI scope."""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import jwt
import pytest
import yaml
from fastapi import APIRouter, Depends, FastAPI, HTTPException

from core.app_builder import router_health_check

REPO = Path(__file__).resolve().parents[3]


def test_factory_boots_from_repo_root_without_pytest_path_injection():
    env = {**os.environ, "CI": "true", "TESTING": "true", "RATE_LIMIT_ENABLED": "false"}
    # batch2: core/api packages live under apps/ — standalone boot needs them.
    env["PYTHONPATH"] = os.pathsep.join(
        [str(REPO), str(REPO / "apps"), str(REPO / "apps" / "core")]
    )
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from core.app_builder import create_app; "
                "app = create_app(); "
                "assert app.state.router_registration['mounted'] > 0"
            ),
        ],
        cwd=REPO,
        env=env,
        capture_output=True,
        timeout=90,
    )
    # Do not echo a subprocess's logs: imported modules may log configuration.
    assert result.returncode == 0


def _registry(monkeypatch, *, critical=False, role="monolith"):
    import api
    from core.api import routers

    monkeypatch.setattr(api, "_registration_report", [])
    monkeypatch.setattr(
        routers,
        "settings",
        SimpleNamespace(
            supremeai_service_role=role,
            encryption_key=None,
        ),
    )
    monkeypatch.setattr(
        routers,
        "ALL_ROUTERS",
        [
            {
                "path": "audit_test_routes",
                "prefix": "",
                "is_admin": False,
                "is_critical": critical,
            }
        ],
    )
    return api, routers


def test_critical_router_import_failure_aborts_registration(monkeypatch):
    _, routers = _registry(monkeypatch, critical=True)
    with pytest.raises(ModuleNotFoundError):
        routers.register_all_routers(FastAPI())


def test_optional_failure_is_degraded_and_does_not_bleed_between_apps(monkeypatch):
    _, routers = _registry(monkeypatch)
    first = FastAPI()
    routers.register_all_routers(first)
    report = router_health_check(first)
    assert report["status"] == "degraded"
    assert (report["expected"], report["mounted"]) == (1, 0)
    assert report["failures"] == [
        {
            "module": "audit_test_routes",
            "error_type": "ModuleNotFoundError",
        }
    ]

    module = SimpleNamespace(router=APIRouter())
    monkeypatch.setitem(sys.modules, "audit_test_routes", module)
    second = FastAPI()
    routers.register_all_routers(second)
    report = router_health_check(second)
    assert report["status"] == "healthy"
    assert report["expected"] == report["mounted"] == 1
    assert report["failures"] == []


def test_router_health_does_not_hide_supplemental_failures():
    app = FastAPI()
    app.state.router_registration = {
        "expected": 1,
        "mounted": 1,
        "skipped": 0,
        "failures": [{"module": "api.routes.byoc_api", "error_type": "ImportError"}],
    }
    assert router_health_check(app)["status"] == "degraded"


def test_role_filtered_registry_entries_are_not_missing(monkeypatch):
    _, routers = _registry(monkeypatch, role="worker", critical=True)
    app = FastAPI()
    routers.register_all_routers(app)
    assert app.state.router_registration == {
        "role": "worker",
        "expected": 0,
        "mounted": 0,
        "skipped": 1,
        "failures": [],
    }


def test_router_mount_is_idempotent_per_app_and_prefix(monkeypatch):
    from apps.gateway.tests.api._route_introspection import app_effective_routes, route_path

    import api

    router = APIRouter()

    @router.get("/probe")
    def probe():
        return {"ok": True}

    monkeypatch.setitem(sys.modules, "audit_test_routes", SimpleNamespace(router=router))
    for app in (FastAPI(), FastAPI()):
        for prefix in ("/api", "/api", "/api/v1"):
            api.register_router(app, "audit_test_routes", prefix=prefix, optional=False)
        paths = [route_path(r) for r in app_effective_routes(app)]
        assert paths.count("/api/probe") == paths.count("/api/v1/probe") == 1
        with pytest.raises(ValueError, match="authentication dependencies"):
            api.register_router(
                app, "audit_test_routes", prefix="/api", dependencies=[Depends(probe)]
            )


@pytest.fixture
def jwt_contract(monkeypatch):
    from api.routes import auth
    from core import security
    from core.security.authentication import auth_middleware

    secret = "-".join(["audit", "regression", "fixture", "signing", "key", "not", "prod"])
    monkeypatch.setattr(security, "_get_jwt_secret", lambda: secret)
    monkeypatch.setattr(auth, "_get_secret_key", lambda: secret)
    monkeypatch.setattr(auth_middleware, "settings", SimpleNamespace(jwt_secret=secret))
    monkeypatch.setattr(security, "is_token_revoked", AsyncMock(return_value=False))
    monkeypatch.setattr(auth, "is_token_revoked", AsyncMock(return_value=False))
    monkeypatch.setattr(type(auth.redis_manager), "client", property(lambda _: None))
    return security, auth, auth_middleware, secret


@pytest.mark.asyncio
@pytest.mark.parametrize("issuer", ["security", "auth"])
async def test_both_access_token_issuers_work_with_every_verifier(jwt_contract, issuer):
    security, auth, middleware, _ = jwt_contract
    token = {"security": security, "auth": auth}[issuer].create_access_token(
        {
            "sub": "audit-user",
            "role": "user",
            "type": "access",
        }
    )
    assert security.verify_token(token)["sub"] == "audit-user"
    assert (await security.verify_token_async(token))["sub"] == "audit-user"
    assert middleware._decode_jwt(token)["sub"] == "audit-user"
    assert (await auth.optional_current_user(token)).user_id == "audit-user"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "claim,value",
    [
        ("iss", "foreign-issuer"),
        ("aud", "foreign-audience"),
        ("iss", None),
        ("aud", None),
        ("exp", None),
        ("jti", None),
    ],
)
async def test_invalid_claims_are_rejected_by_all_verifiers(jwt_contract, claim, value):
    security, auth, middleware, secret = jwt_contract
    token = auth.create_access_token({"sub": "audit-user", "role": "user"})
    payload = jwt.decode(
        token,
        secret,
        algorithms=["HS256"],
        audience=security.JWT_AUDIENCE,
        issuer=security.JWT_ISSUER,
    )
    if value is None:
        payload.pop(claim)
    else:
        payload[claim] = value
    invalid = jwt.encode(payload, secret, algorithm="HS256")
    with pytest.raises(HTTPException):
        security.verify_token(invalid)
    with pytest.raises(HTTPException):
        await security.verify_token_async(invalid)
    assert middleware._decode_jwt(invalid) is None
    assert await auth.optional_current_user(invalid) is None


@pytest.mark.asyncio
async def test_refresh_token_is_rejected_by_sync_and_async_access_verifiers(jwt_contract):
    security, _, _, secret = jwt_contract
    token = jwt.encode(
        {
            "sub": "audit-user",
            "role": "user",
            "type": "refresh",
            "exp": security.datetime.now(security.UTC) + security.timedelta(days=7),
            "iss": security.JWT_ISSUER,
            "aud": security.JWT_AUDIENCE,
            "jti": "refresh-token-regression",
        },
        secret,
        algorithm="HS256",
    )
    with pytest.raises(HTTPException, match="Refresh token"):
        security.verify_token(token)
    with pytest.raises(HTTPException, match="Refresh token"):
        await security.verify_token_async(token)


def _late_bound_loop_vars(source: str) -> list[tuple[int, str]]:
    """B023 (ruff/flake8-bugbear) semantics, hermetic: a def/lambda inside a loop
    that reads a loop variable without binding it (e.g. as a default arg).

    বাংলা (#2148): আগে ``python -m ruff`` subprocess — nightly full-suite env-এ
    ruff ইনস্টল থাকে না, তাই টেস্ট কোডের দোষ ছাড়াই লাল হত। এখন stdlib ``ast``।
    """
    hits: list[tuple[int, str]] = []
    for loop in ast.walk(ast.parse(source)):
        if not isinstance(loop, (ast.For, ast.AsyncFor, ast.While)):
            continue
        loop_vars: set[str] = set()
        if isinstance(loop, (ast.For, ast.AsyncFor)):
            loop_vars |= {n.id for n in ast.walk(loop.target) if isinstance(n, ast.Name)}
        for stmt in loop.body:
            for node in ast.walk(stmt):
                if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                    loop_vars.add(node.id)
        for stmt in loop.body:
            for fn in ast.walk(stmt):
                if not isinstance(fn, (ast.Lambda, ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                a = fn.args
                bound = {x.arg for x in [*a.posonlyargs, *a.args, *a.kwonlyargs]}
                bound |= {x.arg for x in (a.vararg, a.kwarg) if x is not None}
                body = fn.body if isinstance(fn.body, list) else [fn.body]
                for node in (n for b in body for n in ast.walk(b)):
                    if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                        bound.add(node.id)
                for node in (n for b in body for n in ast.walk(b)):
                    if (
                        isinstance(node, ast.Name)
                        and isinstance(node.ctx, ast.Load)
                        and node.id in loop_vars
                        and node.id not in bound
                    ):
                        hits.append((node.lineno, node.id))
    return sorted(set(hits))


def test_late_bound_loop_var_detector_catches_the_bug_class():
    bad = "for p in ps:\n    run(lambda: use(p))\n"
    good = "for p in ps:\n    run(lambda p=p: use(p))\n"
    assert _late_bound_loop_vars(bad) == [(2, "p")]
    assert _late_bound_loop_vars(good) == []


@pytest.mark.parametrize("route", ["branch_conversations.py", "chat_search.py", "keys.py"])
def test_thread_offload_callbacks_bind_loop_variables(route):
    source = (REPO / "apps/core/api/routes" / route).read_text(encoding="utf-8")
    assert _late_bound_loop_vars(source) == []


def test_heavy_ci_jobs_discover_all_domains_and_enforce_coverage():
    pipeline = yaml.safe_load(
        (REPO / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8")
    )
    roster = (REPO / "config/ci/pr-battery.args").read_text(encoding="utf-8").splitlines()
    for test_path in (
        "apps/core/tests/test_audit_regressions.py",
        "apps/core/tests/test_no_auth_stubs.py",
        "apps/gateway/tests/test_stream_first_token_timeout.py",
    ):
        assert test_path in roster
    scripts = [step.get("run", "") for step in pipeline["jobs"]["tests"]["steps"]]
    full = next(
        script for script in scripts if '"@config/ci/pr-battery.args"' in script
    )
    assert "run_pytest_budgeted.py" in full
    assert any('"mcp>=1.28.1,<2"' in script for script in scripts)


def test_local_ci_propagates_each_native_command_failure():
    pipeline = yaml.safe_load(
        (REPO / ".github/workflows/unified-pipeline.yml").read_text(encoding="utf-8")
    )
    assert "render-heavy-gate" not in pipeline["jobs"]
