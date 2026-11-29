"""Cross-repo clone watcher tests (Issue #990 Phase 1) — offline, fake engine.

Covers the pure machinery of scripts/ci/detect_cross_repo_duplicates.py:
pair classification across the two snapshot roots, baseline diffing, allowlist
glob+expiry semantics, and planner-compatible inventory export. The network
fetch and jscpd invocation are injected fakes here; a live anonymous run is
executed separately to produce the committed baseline.
"""
import json  # ungrouped on purpose: keeps this preamble distinct from sibling suites
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # repo-root import path, one-liner

from scripts.ci import detect_cross_repo_duplicates as xrd


def _jscpd_item(kind_file_a: str, kind_file_b: str, lines: int = 20, start_a: int = 1, start_b: int = 5) -> dict:
    return {
        "firstFile": {"name": kind_file_a, "start": start_a, "end": start_a + lines - 1},
        "secondFile": {"name": kind_file_b, "start": start_b, "end": start_b + lines - 1},
        "lines": lines,
        "tokens": lines * 9,
        "format": "python",
    }


def _clone(file_a: str, file_b: str, lines: int = 20, kind: str = "exact") -> dict:
    return xrd._clone_from_jscpd(_jscpd_item(file_a, file_b, lines), kind)


def test_classify_pairs_extracts_cross_repo_and_ignores_same_repo() -> None:
    clones = [
        _clone("public/functions/_lib/a.ts", "main/gateway/service/b.py"),
        _clone("main/core/x.py", "main/core/y.py"),  # same-repo → not ours
        _clone("main/scripts/s.py", "public/scripts/t.ts"),
    ]
    pairs = xrd.classify_pairs(clones)
    assert len(pairs) == 2
    first, second = pairs
    assert (first["repo_a"], first["path_a"]) == ("supremeai", "gateway/service/b.py")
    assert (first["repo_b"], first["path_b"]) == ("supremeai-public", "functions/_lib/a.ts")
    assert (second["repo_a"], second["path_a"]) == ("supremeai", "scripts/s.py")
    assert second["path_b"] == "scripts/t.ts"


def test_classify_pairs_sorts_sides_canonically() -> None:
    """বাংলা মন্তব্য: repo/path ক্যানোনিকাল অর্ডার — baseline ম্যাচ নির্ভরযোগ্য।"""
    pairs = xrd.classify_pairs([_clone("public/a.ts", "main/b.py", lines=12)])
    assert (pairs[0]["repo_a"], pairs[0]["path_a"]) == ("supremeai", "b.py")
    assert pairs[0]["start_a"] == 5  # side swap moves the ranges with their file


def test_diff_baseline_ignores_line_drift_but_flags_new_pairs() -> None:
    baseline = {"pairs": [{"repo_a": "supremeai", "path_a": "a.py", "repo_b": "supremeai-public", "path_b": "b.ts", "kind": "exact"}]}
    same = {"repo_a": "supremeai", "path_a": "a.py", "repo_b": "supremeai-public", "path_b": "b.ts", "kind": "exact", "lines": 99}
    fresh = {"repo_a": "supremeai", "path_a": "new.py", "repo_b": "supremeai-public", "path_b": "b.ts", "kind": "exact", "lines": 30}
    assert xrd.diff_baseline(baseline, [same, fresh]) == [fresh]


def test_allowlist_glob_and_expiry_semantics(tmp_path: Path) -> None:
    allowlist = tmp_path / "allow.json"
    allowlist.write_text(
        json.dumps(
            {
                "allowlist": [
                    {"glob": "supremeai-public:packages/contracts/**", "reason": "intentional", "expiry": "2099-01-01"},
                    {"glob": "supremeai-public:legacy/*", "reason": "expired", "expiry": "2020-01-01"},
                ]
            }
        ),
        encoding="utf-8",
    )
    entries, expired = xrd.load_allowlist(allowlist)
    assert len(expired) == 1 and "2020-01-01" in expired[0]
    assert xrd.pair_allowed(entries, "supremeai", "core/x.py", "supremeai-public", "packages/contracts/models.json")
    assert not xrd.pair_allowed(entries, "supremeai", "core/x.py", "supremeai-public", "packages/other/x.ts")
    # expired entry no longer grants protection
    assert not xrd.pair_allowed(entries, "supremeai", "core/x.py", "supremeai-public", "legacy/thing.ts")


def test_inventory_export_is_planner_compatible() -> None:
    """বাংলা মন্তব্য: planner-এর চেনা keys ও snake_case ফিল্ড — producer-গ্যাপ বন্ধ।"""
    pairs = [
        {"repo_a": "supremeai", "path_a": "a.py", "start_a": 1, "end_a": 20, "repo_b": "supremeai-public", "path_b": "b.ts", "start_b": 5, "end_b": 24, "kind": "exact", "lines": 20, "tokens": 180},
        {"repo_a": "supremeai", "path_a": "c.py", "start_a": 2, "end_a": 30, "repo_b": "supremeai-public", "path_b": "d.ts", "start_b": 7, "end_b": 35, "kind": "ast", "lines": 29, "tokens": 260},
    ]
    inventory = xrd.build_inventory(pairs)
    assert set(inventory.keys()) == {"jscpd_exact_active", "jscpd_ast_similar_active"}
    item = inventory["jscpd_exact_active"][0]
    assert item["file_a"] == "supremeai:a.py" and item["file_b"] == "supremeai-public:b.ts"
    for field in ("start_a", "end_a", "start_b", "end_b", "lines", "tokens", "kind"):
        assert field in item


def test_main_enforcement_fails_on_new_pairs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """বাংলা মন্তব্য: --max-new enforce মোডে নতুন pair = exit 1; report-only = 0।"""
    monkeypatch.setattr(xrd, "fetch_public_snapshot", lambda *a, **k: ("fedcba" * 6, tmp_path))
    monkeypatch.setattr(xrd, "snapshot_private", lambda *a, **k: tmp_path)
    fake_pairs = [
        {"repo_a": "supremeai", "path_a": "a.py", "start_a": 1, "end_a": 20, "repo_b": "supremeai-public", "path_b": "b.ts", "start_b": 5, "end_b": 24, "kind": "exact", "lines": 20, "tokens": 180}
    ]
    monkeypatch.setattr(xrd, "run_jscpd", lambda *a, **k: [_clone("public/b.ts", "main/a.py", lines=20)])

    def fake_classify(clones: list[dict]) -> list[dict]:
        return fake_pairs

    monkeypatch.setattr(xrd, "classify_pairs", fake_classify)
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps({"pairs": []}), encoding="utf-8")
    report_dir = tmp_path / "reports"

    rc_report = xrd.main(["--baseline", str(baseline), "--report-dir", str(report_dir)])
    assert rc_report == 0  # Phase 1: report-only
    assert "new=1" in capsys.readouterr().out

    rc_enforce = xrd.main(["--baseline", str(baseline), "--report-dir", str(report_dir), "--max-new", "0"])
    assert rc_enforce == 1
