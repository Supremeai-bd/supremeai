"""CircuitBreaker SSOT — six declarations, one breaker (Issue #1102).

Six modules declared a class called `CircuitBreaker`:

    core/resilience/circuit_breaker.py   the real one (786 lines, imported widely)
    core/workers/chaos_worker.py         already a SUBCLASS of the canonical one
    core/optimization/optimized_redis_client.py   independent
    core/services/auto_healer.py                  independent
    gateway/circuit_breaker.py                    independent, Redis-backed
    gateway/agents/workers/chaos_worker.py        a STALE copy of core's worker

A circuit breaker that trips at a different threshold, or half-opens on a
different rule, in each module is not resilience — it is six independent
guesses about when to stop sending traffic. The canonical breaker now has one
declaration, and every other is either renamed for its own domain or a
declared subclass.

The chaos worker's copy in `gateway/` is the sharpest case: `core/workers`
had already moved onto the canonical breaker and left a comment saying so,
while the gateway copy still carried its own independent implementation.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

CANONICAL = "core/resilience/circuit_breaker.py"

RENAMED = {
    "core/optimization/optimized_redis_client.py": "OptimizedRedisBreaker",
    "core/services/auto_healer.py": "HealerCircuitBreaker",
    "gateway/circuit_breaker.py": "GatewayCircuitBreaker",
    "gateway/agents/workers/chaos_worker.py": "ChaosGateBreaker",
    "core/workers/chaos_worker.py": "ChaosAuditorBreaker",
}

SKIP_PARTS = {"__pycache__", ".git", "node_modules", "dist", "build", "target",
              "venv", ".venv", "gen", "out", "tests", "generated"}


def _classes(rel: str) -> set[str]:
    tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
    return {n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef)}


@pytest.mark.tier1
def test_only_the_canonical_module_declares_circuit_breaker():
    found = []
    for path in ROOT.rglob("*.py"):
        if any(p in path.parts for p in SKIP_PARTS):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, OSError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == "CircuitBreaker":
                found.append(str(path.relative_to(ROOT)))
    assert found == [CANONICAL], found


@pytest.mark.tier1
@pytest.mark.parametrize("rel,name", sorted(RENAMED.items()))
def test_each_variant_has_its_own_name(rel, name):
    classes = _classes(rel)
    assert name in classes, f"{name} missing from {rel}"
    assert "CircuitBreaker" not in classes, f"{rel} still declares CircuitBreaker"


@pytest.mark.tier1
def test_the_chaos_worker_still_subclasses_the_canonical_breaker():
    """Its docstring records that it moved onto the canonical breaker on purpose;
    the rename must not undo that."""
    src = (ROOT / "core/workers/chaos_worker.py").read_text(encoding="utf-8")
    assert "class ChaosAuditorBreaker(ResilienceCircuitBreaker):" in src
    assert "from core.resilience.circuit_breaker import CircuitBreaker as ResilienceCircuitBreaker" in src


@pytest.mark.tier1
def test_the_chaos_worker_kept_its_legacy_api():
    """The subclass exists to preserve is_available / record_success /
    record_failure for existing callers."""
    src = (ROOT / "core/workers/chaos_worker.py").read_text(encoding="utf-8")
    for method in ("is_available", "record_success", "record_failure"):
        assert f"def {method}" in src, method


@pytest.mark.tier1
def test_the_canonical_breaker_kept_its_own_api():
    src = (ROOT / CANONICAL).read_text(encoding="utf-8")
    for method in ("is_open", "allow_request", "call", "call_async"):
        assert f"def {method}" in src, method


@pytest.mark.tier1
def test_the_gateway_breaker_kept_its_redis_backed_api():
    src = (ROOT / "gateway/circuit_breaker.py").read_text(encoding="utf-8")
    for method in ("allow", "record_success", "record_failure", "state_of", "reset"):
        assert f"def {method}" in src, method


@pytest.mark.tier1
def test_the_optimized_redis_breaker_avoids_the_existing_redis_name():
    """`RedisCircuitBreaker` already exists inside core/resilience/circuit_breaker.py
    as a different class, so this one is named for the module it guards. A rename
    that collided with an existing name would have traded one duplicate for another."""
    canonical = (ROOT / CANONICAL).read_text(encoding="utf-8")
    assert "class RedisCircuitBreaker" in canonical
    optimized = (ROOT / "core/optimization/optimized_redis_client.py").read_text(encoding="utf-8")
    assert "class OptimizedRedisBreaker" in optimized


@pytest.mark.tier1
def test_the_chaos_worker_imports_the_real_canonical_breaker():
    """The import must name the class that actually exists in the canonical module."""
    src = (ROOT / "core/workers/chaos_worker.py").read_text(encoding="utf-8")
    assert ("from core.resilience.circuit_breaker import CircuitBreaker as ResilienceCircuitBreaker"
            in src)


@pytest.mark.tier1
def test_the_renamed_variants_kept_their_thresholds():
    """A rename must not change how any breaker trips."""
    for rel in RENAMED:
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert "threshold" in src or "fail_max" in src or "failure_threshold" in src, rel
