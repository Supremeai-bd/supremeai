# বাংলা মন্তব্য: Issue #2505 — performance_metrics টেবিল সুরক্ষা ও নো-ড্রপ রিগ্রেশন গার্ড টেস্ট।
"""Regression tests ensuring superseded migration k5l6m7n8o9p0 does not drop live data."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest.mock import MagicMock, patch

MIGRATION_PATH = (
    Path(__file__).resolve().parents[2]
    / "alembic_migrations"
    / "versions"
    / "k5l6m7n8o9p0_drop_dead_performance_metrics.py"
)


def _load_migration_module():
    spec = importlib.util.spec_from_file_location("k5l6_migration", MIGRATION_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


T7U8_PATH = MIGRATION_PATH.with_name("t7u8v9w0x1y2_recreate_performance_metrics.py")


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(module, fn: str, tables: set[str]) -> MagicMock:
    """বাংলা (#1580): আসল Alembic `op` proxy migration-context ছাড়া কাজ করে না
    ("proxy object has not yet been established") — তাই মডিউলের `op`/context
    বদলে online-mode-এ নির্দিষ্ট table-সেট দিয়ে ফাংশন চালাই।"""
    op = MagicMock()
    inspector = MagicMock()
    inspector.get_table_names.return_value = sorted(tables)
    with (
        patch.object(module, "op", op),
        patch.object(module, "_alembic_context", MagicMock(is_offline_mode=lambda: False)),
        patch("sqlalchemy.inspect", return_value=inspector),
    ):
        getattr(module, fn)()
    return op


def test_k5l6_migration_upgrade_does_not_drop_table():
    """k5l6 never drops performance_metrics when it is absent (fresh/offline-equivalent DB)."""
    op = _run(_load_migration_module(), "upgrade", tables=set())
    op.drop_table.assert_not_called()


def test_k5l6_drop_is_always_recreated_by_t7u8_chain():
    """Superseded k5l6 (#1177) is kept verbatim for chain integrity: on a DB that has the
    table it drops it, and t7u8v9w0x1y2 MUST recreate it — the chain never ends without
    the live table that performance_oracle / agent_breeding routes use."""
    tables = {"performance_metrics", "learning_events"}
    k5l6_op = _run(_load_migration_module(), "upgrade", tables=tables)
    k5l6_op.drop_table.assert_called_once_with("performance_metrics")
    tables.discard("performance_metrics")

    t7u8_op = _run(_load(T7U8_PATH, "t7u8_migration"), "upgrade", tables=tables)
    assert t7u8_op.create_table.call_args.args[0] == "performance_metrics"

    # idempotent: table already present → t7u8 does nothing
    again = _run(_load(T7U8_PATH, "t7u8_migration"), "upgrade", tables={"performance_metrics"})
    again.create_table.assert_not_called()


def test_k5l6_migration_downgrade_is_safe_noop():
    """k5l6 downgrade only (re)creates the table — it never drops live data."""
    op = _run(_load_migration_module(), "downgrade", tables={"performance_metrics"})
    op.drop_table.assert_not_called()
    assert op.create_table.call_args.args[0] == "performance_metrics"
