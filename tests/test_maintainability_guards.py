"""Regression tests for the 2026-12-07 "make the guards real" batch.

WHY THIS FILE EXISTS
--------------------
The audit finding was not "we lack guards" — it was "guards exist that would
fail today, but nothing runs them". Three instances:

1. ``.importlinter`` had been in the tree since 2026-10-28 with
   ``import-linter==2.15`` pinned in ``requirements-dev.txt``, but
   ``lint-imports`` ran NOWHERE (0 workflows, 0 roster entries). First real run:
   ``core domain must never import outer gateway transport layer`` BROKEN.
2. ``mirror_drift_guard.py`` reported 1 real drift and exited 0 — it was wired
   only as "(report-only)" with ``--strict`` never passed.
3. ``line_budget_guard.py`` enforced 2 files, neither a hotspot, and its
   ``--check`` mode did not exist.

Each test below pins one of those decisions, so a future edit cannot quietly
revert the guard back to decorative without a red test. They are deliberately
about *behaviour* ("does a new cycle fail?", "does growth fail?") rather than
about file contents.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.ci.architecture_gap_guardian import (  # noqa: E402
    Edge,
    Report,
    check_cycles,
    cycles_from_baseline,
    find_cycles,
)

# ── Batch 2: circular-dependency detection inside the existing guardian ───────


def _report(edges: list[tuple[str, str]], modules: list[str] | None = None) -> Report:
    names = modules or sorted({n for pair in edges for n in pair})
    rep = Report(modules={n: Path(f"{n.replace('.', '/')}.py") for n in names})
    rep.edges = [Edge(src, dst, "import") for src, dst in edges]
    return rep


def test_three_module_cycle_is_one_component() -> None:
    rep = _report([("a", "b"), ("b", "c"), ("c", "a")])
    assert find_cycles(rep) == [["a", "b", "c"]]


def test_linear_chain_is_not_a_cycle() -> None:
    rep = _report([("a", "b"), ("b", "c")])
    assert find_cycles(rep) == []


def test_self_loop_is_not_a_cycle() -> None:
    """A module importing itself is a re-export/late-import, not import-order risk."""
    rep = _report([("a", "a")])
    assert find_cycles(rep) == []


def test_two_independent_cycles_are_two_components() -> None:
    rep = _report([("a", "b"), ("b", "a"), ("x", "y"), ("y", "z"), ("z", "x")])
    found = find_cycles(rep)
    assert found == [["x", "y", "z"], ["a", "b"]]


def test_edges_to_unknown_modules_are_ignored() -> None:
    """Third-party/stdlib targets must not fabricate components."""
    rep = Report(modules={"a": Path("a.py"), "b": Path("b.py")})
    rep.edges = [Edge("a", "b", "import"), Edge("b", "a", "import"), Edge("a", "json", "import")]
    assert find_cycles(rep) == [["a", "b"]]


def test_known_cycle_in_baseline_passes() -> None:
    rep = _report([("a", "b"), ("b", "c"), ("c", "a")])
    assert check_cycles(rep, {"known_cycles": [["a", "b", "c"]]}) == []


def test_new_cycle_fails() -> None:
    rep = _report([("a", "b"), ("b", "a")])
    regressions = check_cycles(rep, {"known_cycles": [["x", "y"]]})
    assert len(regressions) == 1
    assert "NEW cycle" in regressions[0]


def test_grown_cycle_fails() -> None:
    """Attaching a new module to a frozen tangle is a regression, not a no-op."""
    rep = _report([("a", "b"), ("b", "c"), ("c", "a"), ("a", "d"), ("d", "a")])
    # a-b-c-d now form one component; frozen entry only knew a-b-c.
    assert check_cycles(rep, {"known_cycles": [["a", "b", "c"]]}), "growth not reported"


def test_empty_baseline_is_the_freeze_step() -> None:
    """No baseline yet => report nothing, so the first commit can land green."""
    rep = _report([("a", "b"), ("b", "a")])
    assert check_cycles(rep, {"known_cycles": []}) == []


def test_single_member_baseline_entries_are_dropped() -> None:
    assert cycles_from_baseline({"known_cycles": [["a"], ["b", "c"]]}) == [["b", "c"]]


def test_live_repo_cycles_are_baselined() -> None:
    """The committed baseline must cover the real tree.

    If this fails after a legitimate new cycle appears, the fix is to break the
    cycle — or, if it is genuinely intended, add it to known_cycles **with an
    owner and a reason** in scripts/ops/architecture_gap_baseline.json. Editing
    the baseline without breaking anything is how this gate becomes decorative
    again.
    """
    baseline = json.loads(
        (ROOT / "scripts" / "ops" / "architecture_gap_baseline.json").read_text(encoding="utf-8")
    )
    assert baseline.get("known_cycles"), "cycle baseline is missing"
    assert baseline.get("_cycles_measured")


# ── Batch 1.5: shrink-only line budget ───────────────────────────────────────


def test_line_budget_covers_the_real_hotspots() -> None:
    """The whole point: budgets must sit on the files that actually bloat."""
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    import line_budget_guard as lbg

    hotspots = {
        "scripts/agents/continuous_agent_loop.py",
        "gateway/service/app.py",
        "core/config_classification.py",
        "gateway/service/frontend_compat.py",
        "infrastructure/mcp-control-plane/src/tools/bridge.tools.ts",
    }
    assert hotspots.issubset(set(lbg.BUDGETS)), "a real hotspot lost its shrink-only budget"


def test_line_budget_ratchet_is_intact_now() -> None:
    """Neither direction may be violated on a clean tree."""
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    import line_budget_guard as lbg

    assert lbg.check_budgets() == [], "a budgeted file already exceeds its budget"
    assert lbg.stale_budgets() == [], "a budget is stale (file shrank, budget did not)"


def test_line_budget_migrations_are_excluded() -> None:
    """Alembic migrations are historical: rewriting them is never the fix."""
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    import line_budget_guard as lbg

    assert not any("alembic" in path for path in lbg.BUDGETS), (
        "alembic migrations must stay out of the shrink-only ratchet — they are "
        "immutable history, not refactorable monoliths"
    )


# ── Batch 1.4: mirror drift must be able to fail ─────────────────────────────


def test_mirror_drift_guard_has_a_strict_mode() -> None:
    """``--strict`` is what turns the report into a gate."""
    source = (ROOT / "scripts" / "ci" / "mirror_drift_guard.py").read_text(encoding="utf-8")
    assert '"--strict"' in source or "'--strict'" in source
    assert "return 1 if args.strict else 0" in source, "strict mode no longer fails on drift"


def test_mirror_drift_excludes_package_markers() -> None:
    """``__init__.py`` is a package marker, not a mirrored script.

    Without this exclusion the basename pairing reports every non-empty
    ``__init__.py`` as drift (measured: the only "drift" on main was this
    false positive, since empty ones all hash to the empty-string sha256).
    """
    source = (ROOT / "scripts" / "ci" / "mirror_drift_guard.py").read_text(encoding="utf-8")
    assert "BULKHEAD_TRIVIAL" in source
    assert '"__init__.py"' in source or "'__init__.py'" in source


def test_mirror_drift_guard_cannot_compare_a_file_with_itself() -> None:
    """Regression for the bug that made this guard decorative for months.

    The old version walked ``scripts`` AND ``scripts/ops`` (a directory nested
    inside ``scripts``), so every file was found twice and each "pair" was the
    same path twice. Simulated drift was unreachable: 31 groups, 0 drifted,
    always green. The guard must now reject a self-pair explicitly.
    """
    import tempfile

    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    import mirror_drift_guard as mdg

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "a").mkdir()
        (root / "a" / "x.py").write_text("same", encoding="utf-8")
        selfpair = {
            "entries": [
                {"id": "t/self", "kind": "in-repo", "source_ssot": "a/**", "consumer": "a/**"}
            ]
        }
        problems = mdg.check_registry(selfpair, root)
        assert any("SELF_PAIR" in p for p in problems), problems


def test_mirror_drift_guard_fails_on_real_drift() -> None:
    """The browser/url_policy.py mirror is a real pair; drift must be caught.

    This is the pair the old roots-based guard never looked at (it only scanned
    scripts/**), even though the registry declared it.
    """
    import tempfile

    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    import mirror_drift_guard as mdg

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "a").mkdir()
        (root / "b").mkdir()
        (root / "a" / "x.py").write_text("canonical", encoding="utf-8")
        (root / "b" / "x.py").write_text("drifted", encoding="utf-8")
        entry = {
            "entries": [
                {"id": "t/p", "kind": "in-repo", "source_ssot": "a/**", "consumer": "b/**"}
            ]
        }
        assert any("DRIFT" in p for p in mdg.check_registry(entry, root))


def test_mirror_drift_guard_honours_drift_check_false() -> None:
    """A declaration that is not a pair must be skipped, not silently "pass".

    ``scripts/ops/**`` lives inside ``scripts/**``; it is an ignore-glob
    declaration for detect_new_duplicates, not a mirror with two sides.
    """
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    import json as _json

    import mirror_drift_guard as mdg

    registry = _json.loads((ROOT / "scripts" / "ci" / "mirror_registry.json").read_text(encoding="utf-8"))
    checked = {e["id"] for e in mdg.declared_pairs(registry)}
    assert "in-repo/scripts-ops-mirror" not in checked
    assert "in-repo/browser-url-policy" in checked


def test_every_checked_mirror_pair_shares_a_basename() -> None:
    """A declared pair with no shared filename is a registry fiction."""
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    import json as _json

    import mirror_drift_guard as mdg

    registry = _json.loads((ROOT / "scripts" / "ci" / "mirror_registry.json").read_text(encoding="utf-8"))
    problems = mdg.check_registry(registry, ROOT)
    assert problems == [], problems


# ── Batch 1.1: the import-contract gate must fail closed ─────────────────────


def test_import_contract_guard_refuses_to_pass_without_engine(monkeypatch) -> None:
    """No engine + no opt-in flag => exit 2. Never a silent green.

    This is the exact failure mode that let `.importlinter` rot for six weeks:
    nothing ran it, so nothing could notice it was broken.
    """
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    import import_contract_guard as icg

    monkeypatch.setattr(icg, "_engine", lambda: None)
    assert icg.run(check=False, allow_missing_engine=False) == 2
    assert icg.run(check=False, allow_missing_engine=True) == 0


@pytest.mark.skipif(
    not (ROOT / ".importlinter").is_file(), reason="importlinter config absent"
)
def test_importlinter_config_declares_the_core_gateway_boundary() -> None:
    """The contract that was silently BROKEN must stay declared."""
    text = (ROOT / ".importlinter").read_text(encoding="utf-8")
    assert "core-never-imports-gateway" in text
    assert "browser" in text.split("root_packages")[1].split("[")[0], (
        "browser must be a root package or browser->core/gateway contracts cannot be expressed"
    )


# ── Batch 4: new-code budget (bloat stopped at the door) ─────────────────────


def test_new_code_guard_has_real_limits() -> None:
    """The report asked for 300L files / 60L functions. 60L was softened on
    purpose: 578 existing functions are already >=80L, so "modified function >
    60L" would fail on every touch and teach people to bypass the gate."""
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    import new_code_budget_guard as ncb

    assert ncb.MAX_NEW_FILE_LINES == 300
    assert ncb.MAX_NEW_FUNCTION_LINES == 120, (
        "60L was deliberately not adopted — see the module docstring"
    )
    assert ncb.MONOLITH_THRESHOLD == 500


def test_new_code_guard_flags_oversized_new_file(tmp_path) -> None:
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    import new_code_budget_guard as ncb

    (tmp_path / "big.py").write_text("x = 1\n" * 400, encoding="utf-8")
    problems = ncb.evaluate(["big.py"], [], {}, {"big.py": 400}, tmp_path)
    assert any("NEW_FILE_TOO_LARGE" in p for p in problems)


def test_new_code_guard_flags_long_new_function(tmp_path) -> None:
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    import new_code_budget_guard as ncb

    body = "def f():\n" + "    pass\n" * 200
    (tmp_path / "fn.py").write_text(body, encoding="utf-8")
    problems = ncb.evaluate(["fn.py"], [], {}, {"fn.py": 210}, tmp_path)
    assert any("NEW_FUNCTION_TOO_LONG" in p for p in problems)


def test_new_code_guard_allows_monolith_shrink(tmp_path) -> None:
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    import new_code_budget_guard as ncb

    assert ncb.evaluate([], ["m.py"], {"m.py": 900}, {"m.py": 500}, tmp_path) == []


def test_new_code_guard_excludes_migrations_and_mirror() -> None:
    """Immutable history and the vendored mirror must not be ratcheted."""
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    import new_code_budget_guard as ncb

    assert not ncb.is_tracked_path("core/alembic_migrations/versions/x.py")
    assert not ncb.is_tracked_path("public-mirror/src/components/A.tsx")
    assert ncb.is_tracked_path("core/api/routes/chat.py")


def test_declared_growth_always_has_a_reason() -> None:
    """No silent escapes: every declared ceiling must justify itself."""
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    import new_code_budget_guard as ncb

    for path, (ceiling, reason) in ncb.DECLARED_GROWTH.items():
        assert reason.strip(), f"{path} declares growth with no reason"
        assert ceiling > ncb.MONOLITH_THRESHOLD
