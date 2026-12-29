"""SSOT guard: canonical enum names have exactly one class definition.

History: Issue #1102 consolidated five competing `AlertSeverity`
definitions into `core.contracts.canonical`; #1096/#1097 did the same for
`TaskType` in `canonical_status.py`. The 2026-12 cleanup renamed the last
name collisions (`PolicyDecision` dataclasses in capability_seam /
tool_gateway / circles became `CapabilityPolicyDecision` /
`ToolPolicyDecision` / `CirclePolicyDecision`; kernel `ExecutionMode`
became `KernelExecutionMode`; provider/inference/routing mode aliases were
retired). This guard fails if a second class definition of a canonical
name ever reappears anywhere in the tracked tree.

Domain-scoped type *aliases* (e.g. `Role` in rbac vs the generated chat
roles, `TaskType = QueuedTaskType` in pending_tasks) are intentionally not
class definitions and are tracked in `ops/ops/duplication_baseline.json`
instead — they are different domains sharing a word, not competing
vocabularies for one domain.
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

CANONICAL_HOME = {
    "ExecutionStatus": "apps/core/contracts/canonical.py",
    "PolicyDecision": "apps/core/contracts/canonical.py",
    "Severity": "apps/core/contracts/canonical.py",
    "AlertSeverity": "apps/core/contracts/canonical.py",
    "TaskStatus": "apps/core/contracts/canonical.py",
    "TaskState": "apps/core/contracts/canonical.py",
    "DeploymentStatus": "apps/core/contracts/canonical.py",
    "AttackType": "apps/core/contracts/canonical.py",
    "MetricType": "apps/core/contracts/canonical.py",
    "ProviderStatus": "apps/core/contracts/canonical.py",
    "VulnerabilityType": "apps/core/contracts/canonical.py",
    "PolicyScope": "apps/core/contracts/canonical.py",
    "RiskLevel": "apps/core/contracts/canonical.py",
    "TaskType": "apps/core/contracts/canonical_status.py",
}
WATCH = set(CANONICAL_HOME) | {"ExecutionMode", "ProposalState"}

_defs_cache: dict[str, list[str]] | None = None


def _class_definitions() -> dict[str, list[str]]:
    """name -> [files] for every watched class name, one AST pass total."""
    global _defs_cache
    if _defs_cache is not None:
        return _defs_cache
    found: dict[str, list[str]] = {name: [] for name in WATCH}
    files = subprocess.check_output(
        ["git", "ls-files", "*.py"], cwd=ROOT, text=True
    ).splitlines()
    for rel in files:
        if rel == "tests/test_canonical_enums_ssot.py":
            continue
        try:
            tree = ast.parse((ROOT / rel).read_text(encoding="utf-8", errors="replace"))
        except Exception:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name in WATCH:
                found[node.name].append(rel)
    _defs_cache = found
    return found


def test_canonical_enums_have_single_definition_in_canonical_module():
    defs = _class_definitions()
    for name, home in CANONICAL_HOME.items():
        assert defs[name] == [home], (
            f"{name} must be defined exactly once, in {home}; found {defs[name]}"
        )


def test_retired_collision_names_stay_retired():
    defs = _class_definitions()
    for name in ("ExecutionMode", "ProposalState"):
        assert defs[name] == [], (
            f"{name} was renamed to domain-specific names; "
            f"unexpected class definitions: {defs[name]}"
        )
