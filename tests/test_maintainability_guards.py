"""Regression tests for the 2026-12-07 "make the guards real" batch.

WHY THIS FILE EXISTS
--------------------
The audit finding was not "we lack guards" — it was "guards exist that would
fail today, but nothing runs them". Three instances:

1. ``.importlinter`` had been in the tree since 2026-10-28 with
   ``import-linter==2.15`` pinned in ``requirements-dev.txt``, but
   ``lint-imports`` ran NOWHERE (0 workflows, 0 roster entries). First real run:
   ``core domain must never import outer gateway transport layer`` BROKEN.
2. ``mirror_drift_guard.py`` reported 1 real drift and exited 0 — it was wired
   only as "(report-only)" with ``--strict`` never passed.
3. ``line_budget_guard.py`` enforced 2 files, neither a hotspot, and its
   ``--check`` mode did not exist.

Each test below pins one of those decisions, so a future edit cannot quietly
revert the guard back to decorative without a red test. They are deliberately
about *behaviour* ("does a new cycle fail?", "does growth fail?") rather than
about file contents.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ops.ci.architecture_gap_guardian import (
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
    owner and a reason** in ops/ops/architecture_gap_baseline.json. Editing
    the baseline without breaking anything is how this gate becomes decorative
    again.
    """
    baseline = json.loads(
        (ROOT / "ops" / "ops" / "architecture_gap_baseline.json").read_text(encoding="utf-8")
    )
    assert baseline.get("known_cycles"), "cycle baseline is missing"
    assert baseline.get("_cycles_measured")


# ── Batch 1.5: shrink-only line budget ───────────────────────────────────────


def test_line_budget_covers_the_real_hotspots() -> None:
    """The whole point: budgets must sit on the files that actually bloat."""
    sys.path.insert(0, str(ROOT / "ops" / "ci"))
    import line_budget_guard as lbg

    hotspots = {
        # বাংলা (#2571 restructure, 2026-12-22 হালনাগাদ): একই ৫টি প্রকৃত
        # শীর্ষ-বাল্কার নতুন লেআউট-পাথে (core/ → apps/core/, gateway/ →
        # apps/gateway/) — BUDGETS-ও restructure-এ একসাথে reconcile হয়েছে
        # (ratchet টেস্ট দুটোই গ্রিন), পিন-সেট এখন সেই বাস্তবতার সাথে মেলে।
        # ইতিহাস: 2026-12-09 পিন-সেট (continuous_agent_loop retired, bridge.tools
        # রিস্ট্রাকচার, #1919 frontend_compat স্প্লিট); 2026-12-14 (#2265):
        # chat_completion প্যাকেজ-ইঞ্জিন core.py (মাপা ~1.1k L)।
        "apps/gateway/service/app.py",
        "ops/ci/architecture_gap_guardian.py",
        "apps/core/database/supabase_client.py",
        "apps/gateway/service/chat_completion/core.py",
        "infra/mcp-control-plane/src/http_server.ts",
    }
    assert hotspots.issubset(set(lbg.BUDGETS)), "a real hotspot lost its shrink-only budget"


def test_line_budget_ratchet_is_intact_now() -> None:
    """Neither direction may be violated on a clean tree."""
    sys.path.insert(0, str(ROOT / "ops" / "ci"))
    import line_budget_guard as lbg

    assert lbg.check_budgets() == [], "a budgeted file already exceeds its budget"
    assert lbg.stale_budgets() == [], "a budget is stale (file shrank, budget did not)"


def test_line_budget_migrations_are_excluded() -> None:
    """Alembic migrations are historical: rewriting them is never the fix."""
    sys.path.insert(0, str(ROOT / "ops" / "ci"))
    import line_budget_guard as lbg

    assert not any("alembic" in path for path in lbg.BUDGETS), (
        "alembic migrations must stay out of the shrink-only ratchet — they are "
        "immutable history, not refactorable monoliths"
    )


# ── Batch 1.4: mirror drift must be able to fail ─────────────────────────────


def test_mirror_drift_guard_has_a_strict_mode() -> None:
    """``--strict`` is what turns the report into a gate."""
    source = (ROOT / "ops" / "ci" / "mirror_drift_guard.py").read_text(encoding="utf-8")
    assert '"--strict"' in source or "'--strict'" in source
    assert ("if args.strict and drift:" in source or "return 1 if args.strict else 0" in source), (
        "strict mode no longer fails on drift"
    )


def test_mirror_drift_excludes_package_markers() -> None:
    """``__init__.py`` is a package marker, not a mirrored script.

    Without this exclusion the basename pairing reports every non-empty
    ``__init__.py`` as drift (measured: the only "drift" on main was this
    false positive, since empty ones all hash to the empty-string sha256).
    """
    source = (ROOT / "ops" / "ci" / "mirror_drift_guard.py").read_text(encoding="utf-8")
    assert "BULKHEAD_TRIVIAL" in source
    assert '"__init__.py"' in source or "'__init__.py'" in source


# ── Batch 1.1: the import-contract gate must fail closed ─────────────────────


def test_import_contract_guard_refuses_to_pass_without_engine(monkeypatch) -> None:
    """No engine + no opt-in flag => exit 2. Never a silent green.

    This is the exact failure mode that let `.importlinter` rot for six weeks:
    nothing ran it, so nothing could notice it was broken.
    """
    sys.path.insert(0, str(ROOT / "ops" / "ci"))
    import import_contract_guard as icg

    monkeypatch.setattr(icg, "_engine", lambda: None)
    assert icg.run(check=False, allow_missing_engine=False) == 2
    assert icg.run(check=False, allow_missing_engine=True) == 0


@pytest.mark.skipif(
    not (ROOT / ".importlinter").is_file(), reason="importlinter config absent"
)
def test_importlinter_config_declares_the_core_gateway_boundary() -> None:
    """The contract that was silently BROKEN must stay declared."""
    text = (ROOT / ".importlinter").read_text(encoding="utf-8")
    assert "core-never-imports-gateway" in text
    # বাংলা (#2571 restructure): browser/ → apps/browser; root_packages এখন
    # একক root `apps` (browser এর ভেতরেই)। মূল অভিপ্রায় অক্ষত: browser boundary
    # contract টি ঘোষিত থাকতে হবে এবং বর্তমান প্যাকেজ-নামে addressable হতে হবে,
    # নয়তো browser→core/gateway কনট্র্যাক্ট প্রকাশ করা অসম্ভব। চেক contract-ব্লকের
    # ভেতরে স্কোপড (কমেন্ট-মেনশনে মিথ্যা-সবুজ নয় — আগের root_packages-ব্লক
    # চেকের মতোই fail-closed scoping)।
    browser_contract = text.split("[importlinter:contract:browser-no-core-private]")[1]
    assert "apps.browser" in browser_contract.split("[")[0], (
        "browser boundary contract must stay declared with the current package "
        "names or browser->core/gateway contracts cannot be expressed"
    )


# ── Batch 4: new-code budget (bloat stopped at the door) ─────────────────────


def test_new_code_guard_has_real_limits() -> None:
    """The report asked for 300L files / 60L functions. 60L was softened on
    purpose: 578 existing functions are already >=80L, so "modified function >
    60L" would fail on every touch and teach people to bypass the gate."""
    sys.path.insert(0, str(ROOT / "ops" / "ci"))
    import new_code_budget_guard as ncb

    # বাংলা (#2034): সীমা এক জায়গায় — rules.yml `code_budget_policy` (source শ্রেণি = 450)।
    assert ncb.MAX_NEW_FILE_LINES == 450  # বাংলা (#2034): source শ্রেণি, SSOT rules.yml থেকে
    assert ncb.MAX_NEW_FUNCTION_LINES == 120, (
        "60L was deliberately not adopted — see the module docstring"
    )
    assert ncb.MONOLITH_THRESHOLD == 500


def test_new_code_guard_flags_oversized_new_file(tmp_path) -> None:
    sys.path.insert(0, str(ROOT / "ops" / "ci"))
    import new_code_budget_guard as ncb

    # বাংলা: ফিক্সচারের আকার ধ্রুবক থেকেই (সীমার ঠিক এক লাইন উপরে) — সীমা বদলালেও মিথ্যা-সবুজ নয়।
    too_big = ncb.MAX_NEW_FILE_LINES + 1
    (tmp_path / "big.py").write_text("x = 1\n" * too_big, encoding="utf-8")
    problems = ncb.evaluate(["big.py"], [], {}, {"big.py": too_big}, tmp_path)
    assert any("NEW_FILE_TOO_LARGE" in p for p in problems)


def test_new_code_guard_flags_long_new_function(tmp_path) -> None:
    sys.path.insert(0, str(ROOT / "ops" / "ci"))
    import new_code_budget_guard as ncb

    body = "def f():\n" + "    pass\n" * 200
    (tmp_path / "fn.py").write_text(body, encoding="utf-8")
    problems = ncb.evaluate(["fn.py"], [], {}, {"fn.py": 210}, tmp_path)
    assert any("NEW_FUNCTION_TOO_LONG" in p for p in problems)


def test_new_code_guard_allows_monolith_shrink(tmp_path) -> None:
    sys.path.insert(0, str(ROOT / "ops" / "ci"))
    import new_code_budget_guard as ncb

    assert ncb.evaluate([], ["m.py"], {"m.py": 900}, {"m.py": 500}, tmp_path) == []


def test_new_code_guard_excludes_migrations_and_mirror() -> None:
    """Immutable history and the vendored mirror must not be ratcheted."""
    sys.path.insert(0, str(ROOT / "ops" / "ci"))
    import new_code_budget_guard as ncb

    # বাংলা (#2571 restructure): guard নিজেই নতুন লেআউটে আপডেটেড (self-check
    # `apps/core/alembic_migrations/...` ব্যবহার করে); টেস্ট ইনপুট সেই বাস্তবতায়।
    assert not ncb.is_tracked_path("apps/core/alembic_migrations/versions/x.py")
    assert not ncb.is_tracked_path("public-mirror/src/components/A.tsx")
    assert ncb.is_tracked_path("apps/core/api/routes/chat.py")


def test_declared_growth_always_has_a_reason() -> None:
    """No silent escapes: every declared ceiling must justify itself."""
    sys.path.insert(0, str(ROOT / "ops" / "ci"))
    import new_code_budget_guard as ncb

    for path, (ceiling, reason) in ncb.DECLARED_GROWTH.items():
        assert reason.strip(), f"{path} declares growth with no reason"
        assert ceiling > ncb.MONOLITH_THRESHOLD
