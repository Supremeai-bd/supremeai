"""import_cycles — SCC detection used by architecture_gap_guardian (Batch 2).

বাংলা: এই মডিউলটা guardian-এর ভেতর থেকে সরানো হয়েছিল (guardian ২,০৪৩ → ২,২২৭
হয়ে monolith গার্ডে fail করছিল)। তাই অ্যালগরিদমের নিজের টেস্ট থাকা দরকার —
guardian-এর টেস্ট দিয়ে এটা আর কভার হয় না।
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "ci"))

import import_cycles as ic  # noqa: E402


def test_simple_cycle_is_found() -> None:
    edges = [("a", "b"), ("b", "a")]
    assert ic.find_cycles(edges, ["a", "b"]) == [["a", "b"]]


def test_acyclic_graph_has_no_cycle() -> None:
    edges = [("a", "b"), ("b", "c")]
    assert ic.find_cycles(edges, ["a", "b", "c"]) == []


def test_self_loop_is_not_a_cycle() -> None:
    """A module importing itself is a re-export or a guarded late import."""
    assert ic.find_cycles([("a", "a")], ["a"]) == []


def test_edges_outside_the_universe_are_ignored() -> None:
    """Third-party targets must not be able to fabricate a component."""
    assert ic.find_cycles([("a", "requests"), ("requests", "a")], ["a"]) == []


def test_larger_component_is_ordered_first() -> None:
    edges = [("a", "b"), ("b", "a"), ("x", "y"), ("y", "z"), ("z", "x")]
    got = ic.find_cycles(edges, ["a", "b", "x", "y", "z"])
    assert [len(c) for c in got] == [3, 2]


def test_output_is_stable() -> None:
    """The frozen baseline is compared structurally, so order must not wobble."""
    edges = [("c", "a"), ("a", "b"), ("b", "c")]
    first = ic.find_cycles(edges, ["a", "b", "c"])
    second = ic.find_cycles(list(reversed(edges)), ["c", "b", "a"])
    assert first == second == [["a", "b", "c"]]


def test_deep_chain_does_not_blow_the_recursion_limit() -> None:
    """Iterative Tarjan: ~2,000 modules would exceed Python's default limit."""
    n = 3000
    nodes = [f"m{i}" for i in range(n)]
    edges = [(nodes[i], nodes[i + 1]) for i in range(n - 1)]
    assert ic.find_cycles(edges, nodes) == []


def test_regressions_flags_a_new_cycle() -> None:
    # A non-empty baseline that does not contain this component => new cycle.
    current = [["a", "b"]]
    known = [["x", "y"]]
    assert any("NEW cycle" in r for r in ic.regressions(current, known))


def test_regressions_flags_a_frozen_cycle_that_gained_members() -> None:
    current = [["a", "b", "c"]]
    known = [["a", "b"]]
    problems = ic.regressions(current, known)
    assert len(problems) == 1 and "new member" in problems[0]


def test_regressions_accepts_an_unchanged_frozen_cycle() -> None:
    assert ic.regressions([["a", "b"]], [["a", "b"]]) == []


def test_no_baseline_means_no_regressions_yet() -> None:
    """Freezing is a separate step — an empty baseline is not a green light."""
    assert ic.from_baseline(None) == []
    assert ic.regressions([["a", "b"]], []) == []


def test_from_baseline_drops_degenerate_entries() -> None:
    baseline = {"known_cycles": [["a", "b"], ["solo"], "not-a-list"]}
    assert ic.from_baseline(baseline) == [["a", "b"]]
