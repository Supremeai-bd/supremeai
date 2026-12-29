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

# ── Batch 1.4: mirror drift must be able to fail ─────────────────────────────


def test_mirror_drift_excludes_package_markers() -> None:
    """``__init__.py`` is a package marker, not a mirrored script.

    Without this exclusion the basename pairing reports every non-empty
    ``__init__.py`` as drift (measured: the only "drift" on main was this
    false positive, since empty ones all hash to the empty-string sha256).
    """
    source = (ROOT / "ops" / "ci" / "mirror_drift_guard.py").read_text(encoding="utf-8")
    assert "BULKHEAD_TRIVIAL" in source
    assert '"__init__.py"' in source or "'__init__.py'" in source


def test_mirror_drift_guard_cannot_compare_a_file_with_itself() -> None:
    """Regression for the bug that made this guard decorative for months.

    The old version walked ``scripts`` AND ``ops/ops`` (a directory nested
    inside ``scripts``), so every file was found twice and each "pair" was the
    same path twice. Simulated drift was unreachable: 31 groups, 0 drifted,
    always green. The guard must now reject a self-pair explicitly.
    """
    import tempfile

    sys.path.insert(0, str(ROOT / "ops" / "ci"))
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
    ops/**), even though the registry declared it.
    """
    import tempfile

    sys.path.insert(0, str(ROOT / "ops" / "ci"))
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

    ``ops/ops/**`` lives inside ``ops/**``; it is an ignore-glob
    declaration for detect_new_duplicates, not a mirror with two sides.
    """
    sys.path.insert(0, str(ROOT / "ops" / "ci"))
    import json as _json

    import mirror_drift_guard as mdg

    registry = _json.loads((ROOT / "ops" / "ci" / "mirror_registry.json").read_text(encoding="utf-8"))
    checked = {e["id"] for e in mdg.declared_pairs(registry)}
    assert "in-repo/scripts-ops-mirror" not in checked
    assert "in-repo/browser-url-policy" in checked


def test_every_checked_mirror_pair_shares_a_basename() -> None:
    """A declared pair with no shared filename is a registry fiction."""
    sys.path.insert(0, str(ROOT / "ops" / "ci"))
    import json as _json

    import mirror_drift_guard as mdg

    registry = _json.loads((ROOT / "ops" / "ci" / "mirror_registry.json").read_text(encoding="utf-8"))
    problems = mdg.check_registry(registry, ROOT)
    assert problems == [], problems


def test_importlinter_config_declares_the_core_gateway_boundary() -> None:
    """The contract that was silently BROKEN must stay declared."""
    text = (ROOT / ".importlinter").read_text(encoding="utf-8")
    assert "core-never-imports-gateway" in text
    # বাংলা মন্তব্য (2026-12-30): #2567 reorg-পরে root_packages = apps — browser এখন
    # apps.browser; তাই হয় root-packages-এ browser, নয়তো contract-4-এর
    # source_modules-এ apps.browser ঘোষিত থাকতে হবে (আগের শর্ত দুই লেআউটেই মানে)।
    assert "browser" in text.split("root_packages")[1].split("[")[0] or "apps.browser" in text, (
        "browser must be a root package (or apps.browser under root_packages=apps) "
        "or browser->core/gateway contracts cannot be expressed"
    )


