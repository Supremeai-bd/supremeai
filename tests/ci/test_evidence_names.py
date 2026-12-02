"""`Evidence` × 4 — four unrelated record shapes, one shared word (#1102).

Four classes declared `Evidence` for four different jobs:

    gateway/agents/runner/agent_runner.py       a 3-tier PR-submission check
                                                 result (tier, name, passed,
                                                 detail) — reflection/boot-
                                                 smoke/tests
    gateway/service/free_route_policy.py        a relay's recorded observation
                                                 of an engine's state at a
                                                 point in time, used to compute
                                                 the approval's age
    core/tools/discovery_fabric/.../trust_engine.py   a research claim scored
                                                 for authority/freshness/
                                                 reproducibility/directness
    core/tools/solution_synthesizer/.../solution_synthesizer.py   a code-patch
                                                 justification (path, reason,
                                                 excerpt)

None share a field, a method, or a caller. The first one's rename required
care beyond a blind substitution: its own module generates PR bodies
containing the literal markdown heading ``## Test Evidence`` — a string
contract an external tool (and this project's own tests) check for verbatim.
That string is untouched; only the four classes and their real references
(type hints, constructor calls, the import list) were renamed.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

SKIP_PARTS = {"__pycache__", ".git", "node_modules", "dist", "build", "target",
              "venv", ".venv", "gen", "out", "tests", "generated"}

RENAMED = {
    "gateway/agents/runner/agent_runner.py": "SubmissionTierEvidence",
    "gateway/service/free_route_policy.py": "RouteApprovalEvidence",
    "core/tools/discovery_fabric/supremeai_discovery/trust_engine.py": "TrustEvidence",
    "core/tools/solution_synthesizer/tools/solution_synthesizer.py": "PatchEvidence",
}


def _classes(rel: str) -> set[str]:
    tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
    return {n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef)}


@pytest.mark.tier1
def test_evidence_is_declared_nowhere_any_more():
    found = []
    for path in ROOT.rglob("*.py"):
        if any(p in SKIP_PARTS for p in path.parts):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, OSError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == "Evidence":
                found.append(str(path.relative_to(ROOT)))
    assert found == [], f"Evidence declared again in {found}"


@pytest.mark.tier1
@pytest.mark.parametrize("rel,name", sorted(RENAMED.items()))
def test_each_module_has_its_own_name(rel, name):
    classes = _classes(rel)
    assert name in classes, f"{name} missing from {rel}"
    assert "Evidence" not in classes, f"{rel} still declares a bare Evidence"


@pytest.mark.tier1
def test_the_four_names_are_distinct():
    assert len(set(RENAMED.values())) == 4


@pytest.mark.tier1
def test_the_markdown_contract_string_survived_the_rename_untouched():
    """The whole point of doing this one by hand instead of a blind regex:
    the PR body's '## Test Evidence' heading is a string contract, not a
    reference to the Evidence class, and must not have been touched."""
    src = (ROOT / "gateway/agents/runner/agent_runner.py").read_text(encoding="utf-8")
    assert '"## Test Evidence",' in src
    assert '"""Strict PR body: Closes #N + Test Evidence or ValueError (U2/U8)."""' in src


@pytest.mark.tier1
def test_the_runner_self_test_still_asserts_on_the_markdown_string():
    src = (ROOT / "gateway/agents/runner/agent_runner.py").read_text(encoding="utf-8")
    assert 'assert "## Test Evidence" in sub.submitted[0]["body"]' in src
    assert 'assert "Closes #334" in body and "## Test Evidence" in body' in src


@pytest.mark.tier1
def test_the_test_module_was_updated_in_lockstep():
    src = (ROOT / "gateway/agents/runner/tests/test_agent_runner.py").read_text(encoding="utf-8")
    assert "SubmissionTierEvidence" in src
    assert 'assert "## Test Evidence" in body' in src, "the markdown-contract assertion must survive unchanged"
    # No bare `Evidence` identifier left outside the "Test Evidence" phrase.
    stripped = src.replace("Test\nEvidence", "").replace("Test Evidence", "")
    assert not re.search(r"\bEvidence\b", stripped), "a bare Evidence reference survived the rename"


@pytest.mark.tier1
def test_the_two_solution_synthesizer_files_are_unrelated_despite_the_shared_filename():
    """core/tools/discovery_fabric/.../solution_synthesizer.py and
    core/tools/solution_synthesizer/tools/solution_synthesizer.py share a
    filename by coincidence, not a relationship — confirmed by inspection
    before this rename (#1102). The first imports TrustEvidence from its own
    sibling trust_engine.py; the second declares its own unrelated
    PatchEvidence. This pins that they stay independent."""
    discovery_src = (ROOT / "core/tools/discovery_fabric/supremeai_discovery/solution_synthesizer.py").read_text(encoding="utf-8")
    assert "from .trust_engine import TrustEvidence" in discovery_src

    tool_src = (ROOT / "core/tools/solution_synthesizer/tools/solution_synthesizer.py").read_text(encoding="utf-8")
    assert "class PatchEvidence" in tool_src
    assert "trust_engine" not in tool_src, "these two files becoming coupled would be a new finding, not expected here"
