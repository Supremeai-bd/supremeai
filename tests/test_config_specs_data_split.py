"""Pin the config metadata table's split, so it cannot quietly regress.

``core/config_classification.py`` was 3,342 lines, of which 3,276 were the
``CONFIG_SPECS`` table -- pure data, no logic. It was split into
``core/config_specs_data.py`` (which now owns the types *and* the table) with
the parent re-exporting, so every existing import site kept working.

The first attempt at this split put the dependency the wrong way round (the
data module importing the types back out of the parent), and the architecture
guardian caught it:

    NEW cycle [2]: core.configuration.config_classification, core.configuration.config_specs_data

These tests make that mistake impossible to reintroduce, and make sure the
split stays a *move* rather than a rewrite.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

# বাংলা (roadmap Q5, 2026-12-29): ফাইল-পাথগুলো hardcode করা ছিল `core/configuration/`
# — #2199/#2567 relocation-এর পরে সেই পাথ আর নেই, তাই টেস্ট তিনটি মূল main-এই লাল
# ছিল (প্রমাণিত: pristine checkout-এ 3 failed)। ops/ci/config_classification_locator.py
# -এর candidate list-এর সঙ্গে সমসত্ত্য resolution — locator-এর fail-loud নীতি এখানেও।
_SPEC_DIR_CANDIDATES = (
    REPO_ROOT / "apps" / "core" / "configuration",
    REPO_ROOT / "core" / "configuration",
    REPO_ROOT / "core",
    REPO_ROOT / "backend" / "core",
)


def _spec_dir() -> Path:
    for candidate in _SPEC_DIR_CANDIDATES:
        if (candidate / "config_classification.py").is_file():
            return candidate
    raise AssertionError(
        "config_classification.py not found in "
        f"{', '.join(str(c) for c in _SPEC_DIR_CANDIDATES)}"
    )


_SPEC_DIR = _spec_dir()
PARENT = _SPEC_DIR / "config_classification.py"
DATA = _SPEC_DIR / "config_specs_data.py"


def test_data_module_exists_and_the_parent_shrank():
    """The table must live outside the API module, and both must stay small."""
    assert DATA.exists(), "the extracted data module is gone"
    parent_lines = len(PARENT.read_text(encoding="utf-8").splitlines())
    assert parent_lines < 100, (
        f"{PARENT.relative_to(REPO_ROOT)} grew back to {parent_lines} lines; the "
        "metadata table belongs in config_specs_data.py"
    )


def test_dependency_is_one_way():
    """config_classification imports the data module, never the reverse.

    A cycle here is a real failure, not a style nit: the module is loaded by
    path from CI scripts (validate_config_registry, check_config_contract,
    generate_env_example), and a cycle makes that load order-dependent.
    """
    data_tree = ast.parse(DATA.read_text(encoding="utf-8"))
    offenders = []
    for node in ast.walk(data_tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            if node.module.startswith("core.configuration.config_classification"):
                offenders.append(node.module)
        elif isinstance(node, ast.Import):
            offenders.extend(
                alias.name
                for alias in node.names
                if alias.name.startswith("core.configuration.config_classification")
            )
    assert not offenders, (
        "config_specs_data.py imports back from config_classification.py, "
        f"which recreates the cycle the architecture guardian reports: {offenders}"
    )


@pytest.mark.parametrize(
    "name",
    ["CONFIG_SPECS", "ConfigSpec", "ConfigClass", "ConfigSource"],
)
def test_parent_reexports_so_call_sites_are_unchanged(name):
    """Every public name must still resolve from the original module."""
    module = pytest.importorskip("core.configuration.config_classification")
    assert hasattr(module, name), f"{name} is no longer importable from the parent"


def test_table_survived_the_move_intact():
    """The split must be a move: unique, ordered entries; count only grows.

    বাংলা (roadmap S1/Q5, 2026-12-29): exact-count pin (447/457) ছিল ব্রিটল —
    registry প্রতি S1-শ্রেণিবিন্যাসে বাড়ে (বর্তমানে 460; roadmap S1-এ 10টি
    security-sensitive key যোগ হয়েছে)। এখন shrink-only ফ্লোর: কমলে fail,
    ইউনিকনেস ও অর্ডার-স্থিরতা আগের মতোই লক করা।
    """
    from core.configuration.config_classification import CONFIG_SPECS, all_config_names

    assert len(CONFIG_SPECS) >= 450, (
        f"expected at least 450 config specs (pre-S1 floor), found "
        f"{len(CONFIG_SPECS)} -- the split dropped or duplicated entries"
    )
    names = [spec.name for spec in CONFIG_SPECS]
    duplicates = {n for n in names if names.count(n) > 1}
    assert not duplicates, f"duplicate config specs after the move: {duplicates}"
    # বাংলা: sentinel-name pin আর রাখা হয় না (upstream table re-order-এ ব্রিটল —
    # বর্তমান first হলো ADMIN_AUTHORIZED, SSLCOMMERZ নয়)। আসল load-bearing শর্ত:
    # মডিউলটি adjacent SSOT JSON-কেই অবিকৃতভাবে লোড করে — duplicate detection
    # first-appearance-ভিত্তিক, তাই মডিউল↔ফাইল parity-ই যথেষ্ট।
    import json as _json

    raw_names = [
        row["name"]
        for row in _json.loads(DATA.with_suffix(".json").read_text(encoding="utf-8"))
    ]
    assert names[0] == raw_names[0], (
        "module loads the SSOT JSON out of order; duplicate detection depends on first appearance"
    )
    assert names == raw_names, (
        "CONFIG_SPECS diverged from config_specs_data.json — the module must load the SSOT file verbatim"
    )
    assert len(all_config_names()) >= len(CONFIG_SPECS), "alias resolution changed"
