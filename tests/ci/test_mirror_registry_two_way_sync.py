"""Regression tests for the mirror-registry two-way-sync guard (Issue #2371).

#2371 acceptance calls for "no two-way sync" between the public architecture and
the repo split. The mirror registry (``scripts/ci/mirror_registry.json``) declares
each cross-repo mirror with a single ``source_ssot`` (source of truth) and a
``consumer`` (the copy). A *bidirectional* 2-cycle — entry X mirrors A→B and entry
Y mirrors B→A for the same content — is split-brain: both repos claim to be the
source of truth. ``two_way_sync_violations`` detects exactly that, and
``lint_registry`` fails closed on it.

Loads ``scripts/ci/mirror_registry_guard.py`` via importlib only (it never imports
``core.agents``), so the suite stays hermetic and sandbox-runnable.
"""

from __future__ import annotations

import importlib.util
import json
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
GUARD = ROOT / "scripts" / "ci" / "mirror_registry_guard.py"
REAL_REGISTRY = ROOT / "scripts" / "ci" / "mirror_registry.json"


def _load():
    spec = importlib.util.spec_from_file_location("mirror_registry_guard_ut", GUARD)
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("mirror_registry_guard_ut", mod)
    spec.loader.exec_module(mod)
    return mod


_mod = _load()
two_way_sync_violations = _mod.two_way_sync_violations
lint_registry = _mod.lint_registry


def _real_entries():
    return json.loads(REAL_REGISTRY.read_text(encoding="utf-8")).get("entries", [])


def test_real_registry_has_no_two_way_cycle():
    # The shipped registry must already satisfy the no-two-way-sync invariant
    # (otherwise wiring this check into run_all_guards would break CI).
    assert two_way_sync_violations(_real_entries()) == []


def test_cross_repo_two_way_cycle_detected():
    entries = [
        {"id": "cr/a", "kind": "cross-repo", "source_ssot": "supremeai-public:a/**", "consumer": "b/**"},
        {"id": "cr/b", "kind": "cross-repo", "source_ssot": "supremeai:b/**", "consumer": "a/**"},
    ]
    viol = two_way_sync_violations(entries)
    assert len(viol) == 1
    eid_a, eid_b, node_a, node_b = viol[0]
    assert {eid_a, eid_b} == {"cr/a", "cr/b"}
    assert node_a == ("supremeai-public", "a/**")
    assert node_b == ("supremeai", "b/**")


def test_in_repo_two_way_cycle_detected():
    entries = [
        {"id": "in/a", "kind": "in-repo", "source_ssot": "core/x.py", "consumer": "browser/x.py"},
        {"id": "in/b", "kind": "in-repo", "source_ssot": "browser/x.py", "consumer": "core/x.py"},
    ]
    viol = two_way_sync_violations(entries)
    assert len(viol) == 1
    eid_a, eid_b, node_a, node_b = viol[0]
    assert {eid_a, eid_b} == {"in/a", "in/b"}
    assert node_a == ("supremeai", "core/x.py")
    assert node_b == ("supremeai", "browser/x.py")


def test_one_source_many_consumers_is_not_a_cycle():
    # Fan-out (single SSOT -> multiple consumers) is one-way sync, not split-brain.
    entries = [
        {"id": "fan/1", "kind": "cross-repo", "source_ssot": "supremeai-public:shared/**", "consumer": "a/**"},
        {"id": "fan/2", "kind": "cross-repo", "source_ssot": "supremeai-public:shared/**", "consumer": "b/**"},
    ]
    assert two_way_sync_violations(entries) == []


def test_lint_registry_reports_two_way_sync_problem():
    with tempfile.TemporaryDirectory(prefix="mirror-twoway-") as tmp:
        root = pathlib.Path(tmp)
        (root / "tests").mkdir()
        (root / "tests" / "test_proof.py").write_text("# proof\n", encoding="utf-8")
        registry = {
            "schema": "mirror-registry/1",
            "updated": "2026-01-01",
            "entries": [
                {"id": "cr/a", "kind": "cross-repo", "source_ssot": "supremeai-public:a/**", "consumer": "b/**", "sync_mechanism": "patch-lane", "proving_test": "tests/test_proof.py", "reason": "r", "expiry": "2099-01-01"},
                {"id": "cr/b", "kind": "cross-repo", "source_ssot": "supremeai:b/**", "consumer": "a/**", "sync_mechanism": "patch-lane", "proving_test": "tests/test_proof.py", "reason": "r", "expiry": "2099-01-01"},
            ],
            "decommission_waves": [{"wave": "W0", "domain": "d", "expected_pair_count": 2, "owner_gate": False}],
        }
        allowlist = {"allowlist": [{"glob": "supremeai:b/**"}, {"glob": "supremeai-public:a/**"}]}
        problems = lint_registry(registry, allowlist, root)
        assert any("two-way sync" in p for p in problems), problems
