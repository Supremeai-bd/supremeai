"""Tests for scripts/ci/verify_route_scope_coverage.py (#2369 / #1543 scope coverage).

Loads the guard via importlib ONLY — never imports core.agents — so this suite
stays hermetic and sandbox-runnable with the stdlib. The guard reuses the policy
logic from verify_route_scopes.py (single source of truth; audit #2496).
"""

from __future__ import annotations

import importlib.util
import json
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "ci" / "verify_route_scope_coverage.py"
SEED = ROOT / "config" / "ci" / "route-scopes.json"


def _load():
    spec = importlib.util.spec_from_file_location("verify_route_scope_coverage", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("verify_route_scope_coverage", mod)
    spec.loader.exec_module(mod)
    return mod


_mod = _load()


def _manifest_file(manifest: dict) -> pathlib.Path:
    fh = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
    fh.write(json.dumps(manifest))
    fh.close()
    return pathlib.Path(fh.name)


def test_seed_ssot_is_honest_against_its_own_routes():
    """The seed SSOT must be well-formed and every sensitive scope must protect a
    real route — feeding its own prefixes as the real-route universe proves honesty."""
    manifest = json.loads(SEED.read_text(encoding="utf-8"))
    universe = [e["prefix"] for e in manifest["routes"] if isinstance(e, dict)]
    problems = _mod.verify_coverage(SEED, real_routes=universe)
    assert problems == [], problems


def test_phantom_sensitive_scope_is_flagged():
    """A sensitive scope that matches no real route is a phantom and must fail."""
    manifest = {"routes": [{"prefix": "/admin-api/ghost", "scope": "admin"}]}
    problems = _mod.coverage_problems(["/health", "/v1/chat/completions"], manifest)
    assert any("phantom" in p for p in problems), problems


def test_sensitive_scope_declared_public_is_caught_by_reused_validator():
    """Reused validate_manifest must still reject a sensitive prefix declared public
    (defence-in-depth; the coverage guard builds on it)."""
    manifest = {"routes": [{"prefix": "/admin-api/x", "scope": "public"}]}
    # The real route exists so it is not phantom; the public-sensitive rule still fires.
    problems = _mod.verify_coverage(
        _manifest_file(manifest), real_routes=["/admin-api/x"]
    )
    assert any("must not be declared public" in p for p in problems), problems


def test_forward_unguarded_real_route_is_not_a_violation():
    """Bounded scope: a real sensitive route absent from the (partial) manifest is NOT
    a violation — forward coverage is enforced incrementally as entries are added."""
    manifest = {"routes": [{"prefix": "/health", "scope": "public"}]}
    problems = _mod.coverage_problems(["/api/admin/secret-unguarded"], manifest)
    assert problems == [], problems


def test_extract_openapi_routes_reads_path_keys():
    spec = {"paths": {"/health": {}, "/v1/chat/completions": {}, "x-meta": {}}}
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
        fh.write(json.dumps(spec))
        path = pathlib.Path(fh.name)
    try:
        routes = _mod.extract_openapi_routes(path)
    finally:
        path.unlink()
    assert routes == ["/health", "/v1/chat/completions"]


def test_cli_exit_codes():
    clean = {"routes": [{"prefix": "/admin-api/real", "scope": "admin"}]}
    phantom = {"routes": [{"prefix": "/admin-api/ghost", "scope": "admin"}]}

    def run(manifest: dict) -> int:
        with tempfile.TemporaryDirectory() as d:
            mp = pathlib.Path(d) / "m.json"
            rp = pathlib.Path(d) / "r.json"
            mp.write_text(json.dumps(manifest))
            rp.write_text(json.dumps(["/admin-api/real"]))
            return _mod.main(
                ["--manifest", str(mp), "--routes", str(rp), "--quiet"]
            )

    assert run(clean) == 0
    assert run(phantom) == 1
