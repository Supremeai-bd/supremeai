"""Divergent-enum sweep, final batch — and the ratchet that keeps it at zero.

Issue #1102 opened with EIGHTEEN enum names declared with conflicting value sets
across the tree. This batch closes the last eight:

  MERGED (one concept, different members)
    ExecutionStatus    circles/contracts vs canonical — canonical already won
    AttackType         two defence modules overlapping on one value
    MetricType         metrics_collector vs performance_monitor (summary vs timer)
    ProviderStatus     three sets; rate_limited was invisible to the registry
    VulnerabilityType  scanner classifies by technique, auditor by source

  RENAMED (different concepts wearing one name)
    meta_ai MetricType          -> MetricName      (metric NAMES, not kinds)
    execution_policy PolicyScope -> PolicyApplicability (WHEN, not WHAT)
    approval_workflow ProposalState -> ApprovalProposalState
    change_proposal ProposalState   -> ChangeProposalState
    pending_tasks TaskType      -> QueuedTaskType  (queued jobs, not intents)
    task_dashboard TaskType     -> CiTaskType      (CI lanes)

The last test is the important one: it fails if ANY enum name regains two
conflicting value sets. That is the ratchet, and it is why this does not need
repeating.
"""

from __future__ import annotations

import ast
import sys
from collections import defaultdict
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from core.contracts.canonical import (  # noqa: E402
    AttackType,
    MetricType,
    PolicyScope,
    ProviderStatus,
    VulnerabilityType,
)

SKIP_PARTS = {"__pycache__", ".git", "node_modules", "dist", "build", "target",
              "venv", ".venv", "gen", "out", "tests",
              # `api-schemas/generated` is produced by datamodel-codegen from
              # gateway.openapi.yaml and byte-matched by contract_codegen_guard.
              # Its enum names come from the OpenAPI schema, so a rename belongs
              # in the schema — not here, and not by hand in the artifact.
              "generated"}


def _src(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _declares(rel: str, name: str) -> bool:
    for node in ast.walk(ast.parse(_src(rel))):
        if isinstance(node, ast.ClassDef) and node.name == name:
            return True
    return False


# ── The unions cover every legacy member ────────────────────────────────────

@pytest.mark.tier1
def test_attack_type_covers_both_defence_vocabularies():
    gradient = {"fgsm", "pgd", "carlini_wagner", "jsma", "bim", "mim"}
    behaviour = {"prompt_injection", "jailbreak", "data_poisoning",
                 "adversarial_example", "model_extraction", "evasion"}
    present = {a.value for a in AttackType}
    assert gradient <= present, gradient - present
    assert behaviour <= present, behaviour - present


@pytest.mark.tier1
def test_metric_type_covers_both_kind_lists():
    """metrics_collector said `summary`, performance_monitor said `timer`, for
    the same slot in the same four-kind list."""
    assert {"counter", "gauge", "histogram", "summary"} <= {m.value for m in MetricType}
    assert {"counter", "gauge", "histogram", "timer"} <= {m.value for m in MetricType}


@pytest.mark.tier1
def test_provider_status_covers_all_three_sets():
    limiter = {"available", "rate_limited", "down", "unknown"}
    registry = {"active", "degraded", "disabled_temporary",
                "disabled_permanent", "not_configured", "unknown"}
    rotator = {"active", "inactive", "rate_limited", "failed",
               "maintenance", "pending_key_extraction"}
    present = {p.value for p in ProviderStatus}
    for vocab in (limiter, registry, rotator):
        assert vocab <= present, vocab - present


@pytest.mark.tier1
def test_provider_is_usable_is_fail_closed():
    assert ProviderStatus.is_usable("active") is True
    assert ProviderStatus.is_usable("available") is True
    for bad in ("rate_limited", "down", "disabled_permanent", "degraded",
                "maintenance", "failed", "unknown"):
        assert ProviderStatus.is_usable(bad) is False, bad
    # An unrecognised status must NOT be routed to.
    assert ProviderStatus.is_usable("nonsense") is False


@pytest.mark.tier1
def test_vulnerability_type_covers_both_axes():
    techniques = {"sql_injection", "xss", "csrf", "path_traversal",
                  "command_injection", "hardcoded_secret", "weak_crypto"}
    sources = {"dependency", "configuration", "code_pattern",
               "secret_leak", "permission"}
    present = {v.value for v in VulnerabilityType}
    assert techniques <= present, techniques - present
    assert sources <= present, sources - present


@pytest.mark.tier1
def test_policy_scope_keeps_the_what_axis():
    assert {p.value for p in PolicyScope} == {"global", "agent", "task_type",
                                              "provider", "tenant"}


# ── The renames keep their own vocabularies ─────────────────────────────────

@pytest.mark.tier1
@pytest.mark.parametrize("rel,name", [
    ("core/models/meta_ai.py", "MetricName"),
    ("core/models/execution_policy.py", "PolicyApplicability"),
    ("core/adaptive_engine/approval_workflow.py", "ApprovalProposalState"),
    ("core/evolution/change_proposal.py", "ChangeProposalState"),
])
def test_renamed_concepts_declare_their_new_name(rel, name):
    assert _declares(rel, name), f"{name} missing from {rel}"


@pytest.mark.tier1
def test_metric_name_kept_its_metric_names():
    assert "response_time_ms" in _src("core/models/meta_ai.py")


@pytest.mark.tier1
def test_approval_proposal_state_kept_its_uppercase_values():
    src = _src("core/adaptive_engine/approval_workflow.py")
    assert 'PENDING = "PENDING"' in src and 'DEFERRED = "DEFERRED"' in src


@pytest.mark.tier1
def test_change_proposal_state_kept_its_lifecycle():
    src = _src("core/evolution/change_proposal.py")
    for state in ("drafted", "validated", "canary_active", "promoted"):
        assert state in src, state


@pytest.mark.tier1
def test_the_two_task_type_domains_import_rather_than_redeclare():
    """QueuedTaskType and CiTaskType already live in canonical_status; the
    modules that used to own a `TaskType` now import them."""
    for rel, name in [("core/models/pending_tasks.py", "QueuedTaskType"),
                      ("scripts/ci/task_dashboard.py", "CiTaskType")]:
        assert not _declares(rel, name), f"{rel} redeclares {name}"
        assert f"from core.contracts.canonical_status import {name}" in _src(rel)
        assert not _declares(rel, "TaskType")


@pytest.mark.tier1
def test_queued_and_ci_task_types_keep_their_values():
    from core.contracts.canonical_status import CiTaskType, QueuedTaskType
    assert "CODE_PUSH" in {t.value for t in QueuedTaskType}
    assert "ci-fix" in {t.value for t in CiTaskType}


# ── THE RATCHET ─────────────────────────────────────────────────────────────

@pytest.mark.tier1
def test_no_enum_name_anywhere_has_two_conflicting_value_sets():
    """The sweep's whole purpose, asserted directly.

    Eighteen names failed this at the start. It must never fail again: a name
    with two value sets means two modules disagree about what it can be, and
    the bug that causes is silent until a value crosses between them.
    """
    enums: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for path in ROOT.rglob("*.py"):
        if any(p in path.parts for p in SKIP_PARTS):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, OSError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            bases = {ast.unparse(b).split(".")[-1] for b in node.bases}
            if not ({"StrEnum", "IntEnum", "Enum"} & bases):
                continue
            values = set()
            for stmt in node.body:
                if isinstance(stmt, ast.Assign):
                    for tgt in stmt.targets:
                        if isinstance(tgt, ast.Name) and isinstance(stmt.value, ast.Constant):
                            values.add(str(stmt.value.value))
            if values:
                enums[node.name][str(path.relative_to(ROOT))] = values

    divergent = {
        name: files for name, files in enums.items()
        if len({frozenset(v) for v in files.values()}) > 1
    }
    assert divergent == {}, (
        "enum name(s) regained conflicting value sets: "
        + ", ".join(sorted(divergent))
    )
