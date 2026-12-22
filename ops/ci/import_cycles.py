"""import_cycles.py — strongly-connected-component analysis for the import graph.

বাংলা (কেন আলাদা module):
  audit 2026-12-07-এ cycle detection যোগ করার সময় প্রথমে কোডটা
  `architecture_gap_guardian.py`-এর ভেতরেই লেখা হয়েছিল। কিন্তু guardian তখন
  ২,০৪৩ → ২,২২৭ লাইনে গিয়ে দাঁড়ায়, আর নতুন `new_code_budget_guard.py` সেটাকে
  MONOLITH_GREW হিসেবে fail করে — ঠিক যে সমস্যাটা ওই গার্ড ধরতে এসেছে।

  তাই algorithm-টা এখানে আলাদা: guardian গ্রাফ বানায়, এই module সাইকেল খোঁজে,
  আর policy (কোনটা নতুন, কোনটা frozen) guardian-এর baseline-এর সাথে মিলিয়ে
  হয়। এতে guardian একটা ফাংশন-কল যোগ করে, ১২৩ লাইন টেনে আনে না।

  এখানে কোনো repo-নির্দিষ্ট জ্ঞান নেই — ইনপুট শুধু (node, node) edge-এর তালিকা।
  তাই `Report`/`Edge` ক্লাস import করা হয় না (circular import এড়াতে); caller
  সাধারণ iterable পাঠায়।
"""

from __future__ import annotations

from typing import Dict, Iterable, Iterator, List, Sequence, Set, Tuple


def find_cycles(edges: Iterable[Tuple[str, str]], nodes: Iterable[str]) -> List[List[str]]:
    """Strongly-connected components of size > 1, each sorted, list sorted.

    Iterative Tarjan — a recursive DFS over ~2,000 modules hits Python's
    recursion limit. Self-loops are dropped on purpose: a module importing
    itself is a re-export or a guarded late import, not import-order risk.

    Args:
        edges: ``(src, dst)`` pairs. Pairs whose endpoints are not in ``nodes``
            are ignored, so third-party/stdlib targets cannot fabricate a
            component.
        nodes: the full module universe (needed to filter edges).

    Returns:
        Components ordered by size (desc) then name, so the output is stable —
        the frozen baseline is compared structurally, not by list order.
    """
    universe: Set[str] = set(nodes)
    outgoing: Dict[str, Set[str]] = {}
    for src, dst in edges:
        if src in universe and dst in universe and src != dst:
            outgoing.setdefault(src, set()).add(dst)

    index_of: Dict[str, int] = {}
    lowlink: Dict[str, int] = {}
    on_stack: Set[str] = set()
    stack: List[str] = []
    components: List[List[str]] = []
    counter = 0

    for root in sorted(outgoing):
        if root in index_of:
            continue
        work: List[Tuple[str, Iterator[str]]] = [(root, iter(sorted(outgoing.get(root, ()))))]
        index_of[root] = lowlink[root] = counter
        counter += 1
        stack.append(root)
        on_stack.add(root)

        while work:
            node, successors = work[-1]
            advanced = False
            for nxt in successors:
                if nxt not in index_of:
                    index_of[nxt] = lowlink[nxt] = counter
                    counter += 1
                    stack.append(nxt)
                    on_stack.add(nxt)
                    work.append((nxt, iter(sorted(outgoing.get(nxt, ())))))
                    advanced = True
                    break
                if nxt in on_stack:
                    lowlink[node] = min(lowlink[node], index_of[nxt])
            if advanced:
                continue

            work.pop()
            if work:
                parent = work[-1][0]
                lowlink[parent] = min(lowlink[parent], lowlink[node])
            if lowlink[node] == index_of[node]:
                component: List[str] = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.append(member)
                    if member == node:
                        break
                if len(component) > 1:
                    components.append(sorted(component))

    components.sort(key=lambda c: (-len(c), c))
    return components


def from_baseline(baseline: dict | None) -> List[List[str]]:
    """Frozen cycles from the baseline.

    বাংলা: বেসলাইনের দুটি শেপই গ্রহণযোগ্য — শেপ ড্রিফট হলে র‍্যাচেট নীরবে মৃত
    হয়ে যায় না (#2567 রেস্টোরেশন):

    - legacy list-of-lists: ``{"known_cycles": [["a", "b"], ["solo"]]}``
    - dict shape (2026-12-12 থেকে লাইভ): ``{"known_cycles": {"count": N,
      "modules": M, "components": [{"size": N, "members": [...]}, ...]}}``

    dict-shape পার্স না হলে ফাংশনটি পপুলেটেড বেসলাইনেও ``[]`` দিত — ফলে
    ``check_cycles()`` প্রতিটি কম্পোনেন্টকে "নতুন" বলার বদলে কিছুই ধরত না
    (গার্ড রেগ্রেশন; 2026-12-12 থেকে 2026-12-21 পর্যন্ত নীরব no-op)।
    """
    if not baseline:
        return []
    raw = baseline.get("known_cycles") or []
    if isinstance(raw, dict):
        entries = [
            comp.get("members", [])
            for comp in (raw.get("components") or [])
            if isinstance(comp, dict)
        ]
    else:
        entries = raw
    return [sorted(c) for c in entries if isinstance(c, list) and len(c) > 1]


def regressions(current: Sequence[Sequence[str]], known: Sequence[Sequence[str]]) -> List[str]:
    """Cycles that are brand-new, or frozen ones that gained members.

    A baseline entry matches when all its members are still in the same current
    component. Extra members mean growth, which fails — you may not quietly
    attach new modules to a known tangle.

    With no baseline at all this returns nothing: that is the freeze step, not a
    green light.
    """
    if not known:
        return []
    out: List[str] = []
    for component in current:
        members = set(component)
        for frozen in known:
            if set(frozen).issubset(members):
                extra = sorted(members - set(frozen))
                if extra:
                    out.append(
                        f"{frozen[0]}… (+{len(extra)} new member(s): {', '.join(extra[:3])}"
                        f"{'…' if len(extra) > 3 else ''})"
                    )
                break
        else:
            out.append(
                f"NEW cycle [{len(component)}]: {', '.join(component[:4])}"
                f"{'…' if len(component) > 4 else ''}"
            )
    return out
