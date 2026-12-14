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
PARENT = REPO_ROOT / "core" / "configuration" / "config_classification.py"
DATA = REPO_ROOT / "core" / "configuration" / "config_specs_data.py"


def test_data_module_exists_and_the_parent_shrank():
    """The table must live outside the API module, and both must stay small."""
    assert DATA.exists(), "the extracted data module is gone"
    parent_lines = len(PARENT.read_text(encoding="utf-8").splitlines())
    assert parent_lines < 100, (
        f"core/config_classification.py grew back to {parent_lines} lines; the "
        "metadata table belongs in core/config_specs_data.py"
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
    """The split must be a move: 440 entries, still unique, still ordered."""
    from core.configuration.config_classification import CONFIG_SPECS, all_config_names

    assert len(CONFIG_SPECS) == 440, (
        f"expected 440 config specs, found {len(CONFIG_SPECS)} -- the split "
        "dropped or duplicated entries"
    )
    names = [spec.name for spec in CONFIG_SPECS]
    duplicates = {n for n in names if names.count(n) > 1}
    assert not duplicates, f"duplicate config specs after the move: {duplicates}"
    assert names[0] == "SSLCOMMERZ_STORE_ID", (
        "entry order changed; BY_NAME and duplicate detection depend on it"
    )
    assert len(all_config_names()) == 450, "alias resolution changed"
