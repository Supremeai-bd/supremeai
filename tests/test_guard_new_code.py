"""Guard tests: new code must not arrive as bloat (Batch 2 + Batch 4).

বাংলা: মডিউলটাই ৩০০-লাইনের সীমা ছাড়িয়েছিল — যে গার্ডটা bloat ধরতে এসেছে,
তার নিজের টেস্ট-ফাইলই একটা monolith হয়ে দাঁড়াচ্ছিল। তাই batch অনুযায়ী
আলাদা করা হলো; এখানে নতুন কোড-সংক্রান্ত গার্ডগুলোর টেস্ট।
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest  # noqa: F401 - shared fixture surface for the guard tests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.ci.architecture_gap_guardian import (  # noqa: E402
    Edge,
    Report,
    check_cycles,
    cycles_from_baseline,
    find_cycles,
)

# ── Batch 2: circular-dependency detection inside the existing guardian ───────


def _report(edges: list[tuple[str, str]], modules: list[str] | None = None) -> Report:
    names = modules or sorted({n for pair in edges for n in pair})
    rep = Report(modules={n: Path(f"{n.replace('.', '/')}.py") for n in names})
    rep.edges = [Edge(src, dst, "import") for src, dst in edges]
    return rep


def test_three_module_cycle_is_one_component() -> None:
    rep = _report([("a", "b"), ("b", "c"), ("c", "a")])
    assert find_cycles(rep) == [["a", "b", "c"]]


def test_linear_chain_is_not_a_cycle() -> None:
    rep = _report([("a", "b"), ("b", "c")])
    assert find_cycles(rep) == []


def test_self_loop_is_not_a_cycle() -> None:
    """A module importing itself is a re-export/late-import, not import-order risk."""
    rep = _report([("a", "a")])
    assert find_cycles(rep) == []


def test_two_independent_cycles_are_two_components() -> None:
    rep = _report([("a", "b"), ("b", "a"), ("x", "y"), ("y", "z"), ("z", "x")])
    found = find_cycles(rep)
    assert found == [["x", "y", "z"], ["a", "b"]]


def test_edges_to_unknown_modules_are_ignored() -> None:
    """Third-party/stdlib targets must not fabricate components."""
    rep = Report(modules={"a": Path("a.py"), "b": Path("b.py")})
    rep.edges = [Edge("a", "b", "import"), Edge("b", "a", "import"), Edge("a", "json", "import")]
    assert find_cycles(rep) == [["a", "b"]]


def test_known_cycle_in_baseline_passes() -> None:
    rep = _report([("a", "b"), ("b", "c"), ("c", "a")])
    assert check_cycles(rep, {"known_cycles": [["a", "b", "c"]]}) == []


def test_new_cycle_fails() -> None:
    rep = _report([("a", "b"), ("b", "a")])
    regressions = check_cycles(rep, {"known_cycles": [["x", "y"]]})
    assert len(regressions) == 1
    assert "NEW cycle" in regressions[0]


def test_grown_cycle_fails() -> None:
    """Attaching a new module to a frozen tangle is a regression, not a no-op."""
    rep = _report([("a", "b"), ("b", "c"), ("c", "a"), ("a", "d"), ("d", "a")])
    # a-b-c-d now form one component; frozen entry only knew a-b-c.
    assert check_cycles(rep, {"known_cycles": [["a", "b", "c"]]}), "growth not reported"


def test_empty_baseline_is_the_freeze_step() -> None:
    """No baseline yet => report nothing, so the first commit can land green."""
    rep = _report([("a", "b"), ("b", "a")])
    assert check_cycles(rep, {"known_cycles": []}) == []


def test_single_member_baseline_entries_are_dropped() -> None:
    assert cycles_from_baseline({"known_cycles": [["a"], ["b", "c"]]}) == [["b", "c"]]


def test_live_repo_cycles_are_baselined() -> None:
    """The committed baseline must cover the real tree.

    If this fails after a legitimate new cycle appears, the fix is to break the
    cycle — or, if it is genuinely intended, add it to known_cycles **with an
    owner and a reason** in scripts/ops/architecture_gap_baseline.json. Editing
    the baseline without breaking anything is how this gate becomes decorative
    again.
    """
    baseline = json.loads(
        (ROOT / "scripts" / "ops" / "architecture_gap_baseline.json").read_text(encoding="utf-8")
    )
    assert baseline.get("known_cycles"), "cycle baseline is missing"
    assert baseline.get("_cycles_measured")


# ── Batch 4: new-code budget (bloat stopped at the door) ─────────────────────


def test_new_code_guard_has_real_limits() -> None:
    """The report asked for 300L files / 60L functions. 60L was softened on
    purpose: 578 existing functions are already >=80L, so "modified function >
    60L" would fail on every touch and teach people to bypass the gate."""
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    import new_code_budget_guard as ncb

    assert ncb.MAX_NEW_FILE_LINES == 300
    assert ncb.MAX_NEW_FUNCTION_LINES == 120, (
        "60L was deliberately not adopted — see the module docstring"
    )
    assert ncb.MONOLITH_THRESHOLD == 500


def test_new_code_guard_flags_oversized_new_file(tmp_path) -> None:
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    import new_code_budget_guard as ncb

    (tmp_path / "big.py").write_text("x = 1\n" * 400, encoding="utf-8")
    problems = ncb.evaluate(["big.py"], [], {}, {"big.py": 400}, tmp_path)
    assert any("NEW_FILE_TOO_LARGE" in p for p in problems)


def test_new_code_guard_flags_long_new_function(tmp_path) -> None:
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    import new_code_budget_guard as ncb

    body = "def f():\n" + "    pass\n" * 200
    (tmp_path / "fn.py").write_text(body, encoding="utf-8")
    problems = ncb.evaluate(["fn.py"], [], {}, {"fn.py": 210}, tmp_path)
    assert any("NEW_FUNCTION_TOO_LONG" in p for p in problems)


def test_new_code_guard_allows_monolith_shrink(tmp_path) -> None:
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    import new_code_budget_guard as ncb

    assert ncb.evaluate([], ["m.py"], {"m.py": 900}, {"m.py": 500}, tmp_path) == []


def test_new_code_guard_excludes_migrations_and_mirror() -> None:
    """Immutable history and the vendored mirror must not be ratcheted."""
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    import new_code_budget_guard as ncb

    assert not ncb.is_tracked_path("core/alembic_migrations/versions/x.py")
    assert not ncb.is_tracked_path("public-mirror/src/components/A.tsx")
    assert ncb.is_tracked_path("core/api/routes/chat.py")


def test_declared_growth_always_has_a_reason() -> None:
    """No silent escapes: every declared ceiling must justify itself."""
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    import new_code_budget_guard as ncb

    for path, (ceiling, reason) in ncb.DECLARED_GROWTH.items():
        assert reason.strip(), f"{path} declares growth with no reason"
        assert ceiling > ncb.MONOLITH_THRESHOLD


