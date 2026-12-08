"""Three guards that sat permanently green because nothing could make them red.

The shared symptom: each one existed, each one printed an OK line, and none of
them could fail. These tests pin the failure path rather than the happy path.

  * line-budget: 2 files, neither a hotspot, and no --check mode at all
  * mirror-drift: --strict existed but was never passed by any caller
  * import-contract: lint-imports ran in 0 workflows and 0 roster entries, so
    four "KEPT" contracts had never actually been enforced
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest  # noqa: F401 - shared fixture surface

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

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


