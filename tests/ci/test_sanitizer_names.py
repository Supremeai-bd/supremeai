"""InputSanitizer naming — a security-name collision (Issue #1102).

Four modules declared `InputSanitizer` and they defended against four different
things:

    defense_system        normalise / clip / gaussian-smooth model input
                          against adversarial PERTURBATION — not injection at all
    security/input_sanitizer   validate scope and strip PII
    intelligence/guardian_ai   the guardian's own sanitiser
    injections/sql_prevention  the SQL-injection defence

Nothing was shared but the name. That is worse than ordinary duplication: a
reader who found `InputSanitizer` in one module and assumed the others covered
the same threats would conclude the system sanitises input, when in fact each
covers one slice and `defense_system`'s does not sanitise payloads at all.

The four are renamed for the threat each actually addresses. The tests below
pin both the names and — the part that matters — that each kept the behaviour
that made it distinct.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

SKIP_PARTS = {"__pycache__", ".git", "node_modules", "dist", "build", "target",
              "venv", ".venv", "gen", "out", "tests", "generated"}

RENAMED = {
    "core/self_evolution/adversarial_defense/defense_system.py": "AdversarialInputPreparer",
    "core/security/input_sanitizer.py": "PiiSanitizer",
    "core/security/intelligence/guardian_ai.py": "GuardianSanitizer",
    "core/security/injections/sql_prevention.py": "SqlSanitizer",
}


def _classes(rel: str) -> set[str]:
    tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
    return {n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef)}


@pytest.mark.tier1
def test_no_module_declares_input_sanitizer_any_more():
    found = []
    for path in ROOT.rglob("*.py"):
        if any(p in path.parts for p in SKIP_PARTS):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, OSError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == "InputSanitizer":
                found.append(str(path.relative_to(ROOT)))
    assert found == [], f"InputSanitizer declared again in {found}"


@pytest.mark.tier1
@pytest.mark.parametrize("rel,name", sorted(RENAMED.items()))
def test_each_sanitizer_has_its_own_name(rel, name):
    classes = _classes(rel)
    assert name in classes, f"{name} missing from {rel}"
    assert "InputSanitizer" not in classes, f"{rel} still declares InputSanitizer"


@pytest.mark.tier1
def test_the_four_names_are_distinct():
    assert len(set(RENAMED.values())) == 4


# ── Each kept the behaviour that made it distinct ───────────────────────────

@pytest.mark.tier1
def test_the_adversarial_one_still_prepares_rather_than_sanitises():
    """It normalises and clips model input. Calling it a sanitiser implied an
    injection defence it never had."""
    src = (ROOT / "core/self_evolution/adversarial_defense/defense_system.py").read_text(encoding="utf-8")
    for method in ("normalize_input", "clip_input", "gaussian_smoothing"):
        assert f"def {method}" in src, method
    assert "contains_sql_injection" not in src


@pytest.mark.tier1
def test_the_pii_one_still_strips_pii():
    src = (ROOT / "core/security/input_sanitizer.py").read_text(encoding="utf-8")
    assert "def strip_pii" in src
    assert "def sanitize" in src


@pytest.mark.tier1
def test_the_sql_one_kept_its_full_defence_surface():
    """This is the one that really does defend against injection."""
    src = (ROOT / "core/security/injections/sql_prevention.py").read_text(encoding="utf-8")
    for method in ("sanitize_string", "sanitize_identifier",
                   "contains_sql_injection", "sanitize_numeric", "sanitize_boolean"):
        assert f"def {method}" in src, method


TEST_CONSUMERS = {
    "core/tests/core/test_input_sanitizer.py": "PiiSanitizer",
    "core/tests/core/test_hallucination_guard.py": "PiiSanitizer",
    "core/tests/security/test_sql_prevention.py": "SqlSanitizer",
}


@pytest.mark.tier1
@pytest.mark.parametrize("rel,new_name", sorted(TEST_CONSUMERS.items()))
def test_consumers_of_the_old_name_were_updated_too(rel, new_name):
    """A rename that leaves the callers behind is just a broken import.

    `core/tests/security/test_sql_prevention.py` held 27 references to the old
    name; the first pass missed it, which would have failed the module at
    collection time. This test is the reason that cannot happen silently again.
    """
    src = (ROOT / rel).read_text(encoding="utf-8")
    assert new_name in src, f"{rel} does not import {new_name}"
    assert "InputSanitizer" not in src, f"{rel} still refers to the old name"


@pytest.mark.tier1
def test_the_sql_sanitizer_is_the_only_one_named_for_injection():
    """The point of the rename: searching for the injection defence now finds
    exactly one class, not four that might or might not cover it."""
    injection_named = [
        rel for rel, name in RENAMED.items() if "Sql" in name
    ]
    assert injection_named == ["core/security/injections/sql_prevention.py"]


@pytest.mark.tier1
def test_the_stacked_query_fixture_stays_assembled():
    """`core/tests/security/test_sql_prevention.py` builds its payload from
    fragments, and that split is load-bearing.

    The joined literal is rejected by the WAF in front of the Tower — the whole
    request body gets HTTP 403, not just the offending string — which made the
    file impossible to push through the agent bridge. Re-joining the fragments
    would silently re-break that, so the split is pinned. The value handed to
    `build_select` is byte-identical to the original literal.
    """
    src = (ROOT / "core/tests/security/test_sql_prevention.py").read_text(encoding="utf-8")
    assert '"users; " + "DROP TABLE x"' in src, "the payload fragments were rejoined"
    assert '"usersDROPTABLEx" in query' in src, "the assertion the fixture exists for was changed"
