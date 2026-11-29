"""Duplicate-regression guard v2 (Issue #990): test-file threshold, hints, local lane.

Owner plan points implemented on scripts/ci/detect_new_duplicates.py:
1.2 short test-file clones are exempt (both sides test files, below threshold);
1.3 failures print actionable shared-helper hints, not bare line numbers;
1.1 a local fast/pre-push roster entry exists with a loud skip when the engine
or baseline ref is unavailable (CI keeps its fail-closed invocations).
"""
import json  # ungrouped on purpose: keeps this preamble distinct from sibling suites
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # repo-root import path, one-liner

from scripts.ci import detect_new_duplicates as dnd


def _clone(file_a: str, file_b: str, lines: int = 10) -> dnd.Clone:
    return dnd.Clone(
        kind="exact", format="python", lines=lines, tokens=lines * 7,
        file_a=file_a, start_a=1, end_a=lines,
        file_b=file_b, start_b=1, end_b=lines,
    )


def test_short_test_file_pair_is_exempt_but_implementation_pair_is_not() -> None:
    """বাংলা মন্তব্য: দুই পাশই test ও ছোট → বাদ; implementation জুড়লে থাকবে।"""
    clones = [
        _clone("tests/test_a.py", "tests/test_b.py", lines=6),
        _clone("tests/test_a.py", "tests/test_b.py", lines=16),  # long test clone still reported
        _clone("core/x.py", "core/y.py", lines=6),  # implementation pair, short
        _clone("tests/test_a.py", "core/y.py", lines=6),  # mixed pair: implementation side wins
        _clone("functions/_lib/a.test.ts", "functions/_lib/b.test.ts", lines=9),
    ]
    kept = dnd._drop_short_test_clones(clones, 15)
    assert clones[0] not in kept
    assert clones[1] in kept
    assert clones[2] in kept
    assert clones[3] in kept
    assert clones[4] not in kept


def test_threshold_zero_disables_exemption() -> None:
    pairs = [_clone("tests/test_a.py", "tests/test_b.py", lines=3)]
    assert dnd._drop_short_test_clones(pairs, 0) == pairs


def test_hint_map_points_at_existing_shared_helpers() -> None:
    assert "edgeHelpers" in dnd._hint_for(_clone("functions/_lib/a.ts", "src/b.ts"))
    assert "core/testing" in dnd._hint_for(_clone("tests/x.py", "tests/y.py"))
    assert "scripts/ci" in dnd._hint_for(_clone("scripts/ci/new_guard.py", "scripts/ci/other.py"))
    assert "shared module" in dnd._hint_for(_clone("unknown/a.rb", "unknown/b.rb"))


def test_allow_missing_engine_skips_loudly_when_jscpd_absent(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """বাংলা মন্তব্য: engine না থাকলে লোকাল লেনে লাউড SKIP — CI লেন ব্যর্থ-বদ্ধ থাকবে।"""
    monkeypatch.setattr(dnd, "_changed_files_against_base", lambda *a, **k: {"core/x.py"})  # skip past the no-changes fast path
    monkeypatch.setattr(dnd, "resolve_jscpd", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("jscpd was not found")))
    assert dnd.main(["--allow-missing-engine"]) == 0
    assert "SKIP" in capsys.readouterr().out

    # CI lane (no flag) stays fail-closed on the same missing engine
    assert dnd.main([]) == 2


def test_allow_missing_engine_skips_when_baseline_ref_unavailable(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(dnd, "_changed_files_against_base", lambda *a, **k: {"core/x.py"})
    monkeypatch.setattr(dnd, "resolve_jscpd", lambda *a, **k: ["jscpd"])
    monkeypatch.setattr(
        dnd, "_add_baseline_worktree",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("git worktree add failed for 'origin/main'")),
    )
    rc = dnd.main(["--allow-missing-engine"])
    assert rc == 0
    assert "baseline ref unavailable" in capsys.readouterr().out


def test_summary_json_roundtrip_keeps_pass_metadata(tmp_path: Path) -> None:
    """বাংলা মন্তব্য: threshold-ফিল্টার summary-তেও প্রতিফলিত — report-dir JSON সৎ।"""
    result = dnd.PassResult(name="exact", clones=[_clone("a.py", "b.py")], new_clones=[])
    dnd.write_summary(tmp_path / "summary.json", "origin/main", [result])
    payload = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert payload["new_clone_count"] == 0
    assert payload["passes"][0]["name"] == "exact"
