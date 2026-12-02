"""Regression battery for scripts/ci/duplication_guard.py (Issues #1085, #1102).

The guard is the permanent answer to the 2026-12-01 root audit: 241 duplicate
class names, 18 divergent enums, and eight path-mirrored modules. Fixing those
by hand fixes today; this battery proves the guard makes the CLASSES impossible
to re-introduce.

The four defect classes, each with a live instance from the audit:

  1. line endings  — a CRLF copy and an LF copy are byte-different, so jscpd
                     goes blind and `diff` calls a 12-line change 100%
  2. class names   — `AnomalyDetector` in 8 files, `Finding` in 13
  3. enum vocab    — `HealthStatus` with five incompatible value sets, which is
                     why `system_deep_health` reported `healthy` on an HTTP 404
  4. mirrors       — `gateway/agents/*` copies of `core/*`, unregistered
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CI = ROOT / "scripts" / "ci"
BASELINE = ROOT / "scripts" / "ops" / "duplication_baseline.json"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


dg = _load("duplication_guard", CI / "duplication_guard.py")


def _repo(tmp_path: Path, files: dict[str, bytes]) -> Path:
    for relpath, content in files.items():
        p = tmp_path / relpath
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content)
    return tmp_path


# ── Class 1: line endings ───────────────────────────────────────────────────

@pytest.mark.tier1
def test_crlf_only_file_is_detected(tmp_path):
    repo = _repo(tmp_path, {"core/a.py": b"class X:\n    pass\n",
                            "gateway/a.py": b"class X:\r\n    pass\r\n"})
    e = dg.scan_line_endings(dg.iter_py(("core", "gateway"), repo), repo)
    assert e["counts"]["crlf_only"] == 1
    assert e["crlf_only"] == ["gateway/a.py"]


@pytest.mark.tier1
def test_mixed_endings_inside_one_file_is_detected(tmp_path):
    """Mixed endings are worse than pure CRLF: every downstream tool disagrees."""
    repo = _repo(tmp_path, {"core/b.py": b"x = 1\r\ny = 2\n"})
    e = dg.scan_line_endings(dg.iter_py(("core",), repo), repo)
    assert e["counts"]["mixed"] == 1
    assert e["mixed"][0][0] == "core/b.py"


@pytest.mark.tier1
def test_known_mixed_file_does_not_fail_but_a_new_one_does(tmp_path):
    """Ratchet: pre-existing debt is tracked, new debt fails."""
    repo = _repo(tmp_path, {"core/old.py": b"a\r\nb\n", "core/new.py": b"c\r\nd\n"})
    endings = dg.scan_line_endings(dg.iter_py(("core",), repo), repo)
    known = {"core/old.py"}
    new = [f for f, _, _ in endings["mixed"] if f not in known]
    assert new == ["core/new.py"]


@pytest.mark.tier1
def test_explainer_documents_the_diff_mystery():
    """The explainer is load-bearing: without it the first instinct is to
    disable the guard rather than fix the endings."""
    text = dg.explain_line_endings()
    assert "quick_ratio" in text
    assert "0.965" in text          # the true ratio for pr_manager.py
    assert "12" in text             # the true changed-line count
    assert "get_opcodes" in text
    assert "renormalize" in text    # the permanent fix


# ── Class 2: duplicate class names ──────────────────────────────────────────

@pytest.mark.tier1
def test_duplicate_class_across_trees_is_detected(tmp_path):
    repo = _repo(tmp_path, {"core/c.py": b"class Dup:\n    pass\n",
                            "gateway/c.py": b"class Dup:\n    pass\n"})
    where = dg.scan_class_names(dg.iter_py(("core", "gateway"), repo), repo)
    assert "Dup" in where
    assert len(where["Dup"]) == 2


@pytest.mark.tier1
def test_test_fakes_are_not_flagged(tmp_path):
    """Fake*/Mock*/Test* repeated across test files is idiomatic, not a defect."""
    repo = _repo(tmp_path, {"core/t.py": b"class FakeDup:\n    pass\n",
                            "gateway/t.py": b"class FakeDup:\n    pass\n",
                            "core/m.py": b"class MockThing:\n    pass\n",
                            "gateway/m.py": b"class MockThing:\n    pass\n"})
    where = dg.scan_class_names(dg.iter_py(("core", "gateway"), repo), repo)
    assert "FakeDup" not in where
    assert "MockThing" not in where


@pytest.mark.tier1
def test_tests_directory_is_skipped(tmp_path):
    repo = _repo(tmp_path, {"core/tests/x.py": b"class Dup:\n    pass\n",
                            "gateway/tests/x.py": b"class Dup:\n    pass\n"})
    where = dg.scan_class_names(dg.iter_py(("core", "gateway"), repo), repo)
    assert "Dup" not in where


@pytest.mark.tier1
def test_baseline_suppresses_known_duplicate(tmp_path):
    v = dg.check_class_names(
        {"Dup": ["core/c.py", "gateway/c.py"]},
        {"duplicate_class_names": ["Dup"], "counts": {"duplicate_class_names": 1}},
    )
    assert v == []


@pytest.mark.tier1
def test_new_duplicate_still_fails_despite_baseline(tmp_path):
    v = dg.check_class_names(
        {"Dup": ["a", "b"], "Brand": ["c", "d"]},
        {"duplicate_class_names": ["Dup"], "counts": {"duplicate_class_names": 1}},
    )
    assert any("Brand" in x for x in v)
    assert not any("'Dup'" in x for x in v)


@pytest.mark.tier1
def test_allowlist_suppresses_an_intentional_shared_name():
    v = dg.check_class_names(
        {"ResponseFormat": ["core/tools/mcp/a.py", "core/tools/mcp/b.py"]},
        {"duplicate_class_names": [], "counts": {"duplicate_class_names": 0}},
    )
    assert v == []


# ── Class 3: enum vocabulary divergence ─────────────────────────────────────

@pytest.mark.tier1
def test_divergent_enum_is_detected(tmp_path):
    """The HealthStatus defect: same name, incompatible value sets."""
    repo = _repo(tmp_path, {
        "core/e1.py": b"from enum import StrEnum\nclass HS(StrEnum):\n    A='healthy'\n",
        "gateway/e2.py": b"from enum import StrEnum\nclass HS(StrEnum):\n    A='HEALTHY'\n",
    })
    enums = dg.scan_enums(dg.iter_py(("core", "gateway"), repo), repo)
    v, _ = dg.check_enum_vocabulary(enums, {"divergent_enums": []})
    assert any("HS" in x for x in v)


@pytest.mark.tier1
def test_agreeing_enum_is_not_flagged(tmp_path):
    repo = _repo(tmp_path, {
        "core/e1.py": b"from enum import StrEnum\nclass HS(StrEnum):\n    A='healthy'\n",
        "gateway/e2.py": b"from enum import StrEnum\nclass HS(StrEnum):\n    A='healthy'\n",
    })
    enums = dg.scan_enums(dg.iter_py(("core", "gateway"), repo), repo)
    v, _ = dg.check_enum_vocabulary(enums, {"divergent_enums": []})
    assert not any("HS" in x for x in v)


@pytest.mark.tier1
def test_known_divergent_enum_warns_instead_of_failing():
    """18 enums are already divergent. Failing on them would disable the guard;
    warning keeps them visible while the ratchet holds."""
    enums = {"HS": {"a.py": {"healthy"}, "b.py": {"HEALTHY"}}}
    v, w = dg.check_enum_vocabulary(enums, {"divergent_enums": ["HS"]})
    assert v == []
    assert any("HS" in x for x in w)


# ── Class 4: mirrors ────────────────────────────────────────────────────────

@pytest.mark.tier1
def test_identical_across_trees_is_a_mirror(tmp_path):
    repo = _repo(tmp_path, {"core/m.py": b"x = 1\ny = 2\n",
                            "browser/m.py": b"x = 1\ny = 2\n"})
    mirrors = dg.scan_mirrors(dg.iter_py(("core", "browser"), repo), repo)
    assert any("m.py" in a for a, _, _ in mirrors)


@pytest.mark.tier1
def test_crlf_does_not_hide_a_mirror(tmp_path):
    """The whole point: normalise endings BEFORE hashing, or jscpd goes blind."""
    repo = _repo(tmp_path, {"core/m.py": b"x = 1\ny = 2\n",
                            "browser/m.py": b"x = 1\r\ny = 2\r\n"})
    mirrors = dg.scan_mirrors(dg.iter_py(("core", "browser"), repo), repo)
    assert any("m.py" in a for a, _, _ in mirrors), "CRLF hid a real mirror"


@pytest.mark.tier1
def test_same_tree_is_not_a_mirror(tmp_path):
    repo = _repo(tmp_path, {"core/a/m.py": b"x = 1\n", "core/b/m.py": b"x = 1\n"})
    mirrors = dg.scan_mirrors(dg.iter_py(("core",), repo), repo)
    assert mirrors == []


# ── Baseline integrity (the shipped ratchet) ────────────────────────────────

@pytest.mark.tier1
def test_live_baseline_exists_and_declares_counters():
    b = json.loads(BASELINE.read_text(encoding="utf-8"))
    for key in ("duplicate_class_names", "divergent_enums", "unregistered_mirrors",
                "crlf_only", "mixed_endings"):
        assert isinstance(b["counts"][key], int), key


@pytest.mark.tier1
def test_live_baseline_is_internally_consistent():
    """The baseline must describe the tree it ships with.

    This used to assert that specific names appeared, but the HealthStatus and
    TaskType consolidation (Issues #1096/#1097) legitimately removed them — a
    fixed name list turns every successful fix into a test failure. What must
    hold is consistency: the counters match the lists, and the ratchet only
    ever falls.
    """
    b = json.loads(BASELINE.read_text(encoding="utf-8"))
    assert b["counts"]["duplicate_class_names"] == len(b["duplicate_class_names"])
    assert b["counts"]["divergent_enums"] == len(b["divergent_enums"])
    # The ratchet is a ceiling, so it may not exceed the frozen post-audit value.
    assert b["counts"]["duplicate_class_names"] <= 241
    assert b["counts"]["divergent_enums"] <= 18
    # Every entry must be a name, not a path.
    assert all("/" not in n for n in b["duplicate_class_names"])


@pytest.mark.tier1
def test_live_repo_passes_its_own_guards():
    """A guard that is red on main is not a guard."""
    files = dg.iter_py(dg.SCAN_ROOTS, ROOT)
    baseline = dg.load_baseline(ROOT)
    endings = dg.scan_line_endings(files, ROOT)
    classes = dg.scan_class_names(files, ROOT)
    enums = dg.scan_enums(files, ROOT)
    violations = []
    violations += dg.check_class_names(classes, baseline)
    v, _ = dg.check_enum_vocabulary(enums, baseline)
    violations += v
    known_mixed = set(baseline.get("mixed_ending_files", []))
    violations += [f"new mixed endings in {f}"
                   for f, _, _ in endings["mixed"] if f not in known_mixed]
    assert violations == [], violations


@pytest.mark.tier1
def test_guard_self_test_passes():
    assert dg.self_test() == 0
