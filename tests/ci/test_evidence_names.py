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

import re

import pytest
from class_rename_support import ROOT, classes_in, modules_declaring

RENAMED = {
    "apps/gateway/service/free_route_policy.py": "RouteApprovalEvidence",
    "apps/core/tools/discovery_fabric/supremeai_discovery/trust_engine.py": "TrustEvidence",
    "apps/core/tools/solution_synthesizer/tools/solution_synthesizer.py": "PatchEvidence",
}


@pytest.mark.tier1
def test_evidence_is_declared_nowhere_any_more():
    found = modules_declaring("Evidence")
    assert found == [], f"Evidence declared again in {found}"


@pytest.mark.tier1
@pytest.mark.parametrize("rel,name", sorted(RENAMED.items()))
def test_each_module_has_its_own_name(rel, name):
    classes = classes_in(rel)
    assert name in classes, f"{name} missing from {rel}"
    assert "Evidence" not in classes, f"{rel} still declares a bare Evidence"


@pytest.mark.tier1
def test_the_three_names_are_distinct():
    assert len(set(RENAMED.values())) == 3


@pytest.mark.tier1
def test_the_two_solution_synthesizer_files_are_unrelated_despite_the_shared_filename():
    """core/tools/discovery_fabric/.../solution_synthesizer.py and
    core/tools/solution_synthesizer/tools/solution_synthesizer.py share a
    filename by coincidence, not a relationship — confirmed by inspection
    before this rename (#1102). The first imports TrustEvidence from its own
    sibling trust_engine.py; the second declares its own unrelated
    PatchEvidence. This pins that they stay independent."""
    discovery_src = (ROOT / "apps/core/tools/discovery_fabric/supremeai_discovery/solution_synthesizer.py").read_text(encoding="utf-8")
    assert "from .trust_engine import TrustEvidence" in discovery_src

    tool_src = (ROOT / "apps/core/tools/solution_synthesizer/tools/solution_synthesizer.py").read_text(encoding="utf-8")
    assert "class PatchEvidence" in tool_src
    assert "trust_engine" not in tool_src, "these two files becoming coupled would be a new finding, not expected here"
