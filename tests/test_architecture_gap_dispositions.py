"""Audit P0-3: every frozen unreachable module carries an explicit disposition.

The architecture-gap baseline froze 12 unreachable modules whose disposition was
prose (``_pruned_note``). The machine-checkable record now lives in the
``dispositions`` block of both (identical) baseline copies; this test keeps it
complete so a future deliberate re-baseline cannot silently drop it. The
baseline stamp (``ops/ci/_arch_baseline_stamp.py``) preserves unknown keys, so
``dispositions`` survives ``architecture_gap_guardian.py --update``.
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINES = (
    ROOT / "ops/ops/architecture_gap_baseline.json",
    ROOT / "infra/mcp-control-plane/architecture_gap_baseline.json",
)


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_baseline_copies_are_identical():
    first, second = BASELINES
    assert first.read_bytes() == second.read_bytes(), (
        "architecture_gap_baseline copies drifted (ops/ops vs infra/mcp-control-plane)"
    )


def test_every_unreachable_module_has_a_disposition():
    for path in BASELINES:
        data = _load(path)
        unreachable = set(data.get("unreachable_modules") or [])
        dispositions = data.get("dispositions") or {}
        assert set(dispositions) == unreachable, (
            f"{path.name}: dispositions must cover exactly the frozen unreachable set"
        )
        for module, entry in dispositions.items():
            assert (entry.get("disposition") or "").strip(), (
                f"{module}: empty disposition class"
            )
            assert (entry.get("evidence") or "").strip(), f"{module}: empty evidence"
