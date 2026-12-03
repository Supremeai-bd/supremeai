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
from scripts.ci import detect_new_duplicates as canonical_engine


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


@pytest.mark.parametrize("entrypoint", ["legacy", "canonical"])
def test_main_enforcement_fails_on_new_pairs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                            capsys: pytest.CaptureFixture[str], entrypoint: str) -> None:
    """বাংলা (#1102): দুই CLI-তে একই enforcement; আসল HTTP/git/scanner চলা নিষিদ্ধ।"""
    io_calls = []

    def forbid_io(*args, **kwargs):
        io_calls.append(args)
        raise AssertionError("offline clone test attempted HTTP or subprocess I/O")

    monkeypatch.setattr(canonical_engine.urllib.request, "urlopen", forbid_io)
    monkeypatch.setattr(canonical_engine.subprocess, "run", forbid_io)
    monkeypatch.setattr(canonical_engine.subprocess, "check_output", forbid_io)
    invoke = xrd.main if entrypoint == "legacy" else lambda argv: canonical_engine.main(["--scope", "cross-repo", *argv])
    # বাংলা: shim-এর re-export নয়—delegated main যেখানে globals খোঁজে, সেই canonical seam mock করি।
    monkeypatch.setattr(canonical_engine, "fetch_public_snapshot", lambda *a, **k: ("fedcba" * 6, tmp_path))
    monkeypatch.setattr(canonical_engine, "snapshot_private", lambda *a, **k: tmp_path)
    fake_pairs = [
        {"repo_a": "supremeai", "path_a": "a.py", "start_a": 1, "end_a": 20, "repo_b": "supremeai-public", "path_b": "b.ts", "start_b": 5, "end_b": 24, "kind": "exact", "lines": 20, "tokens": 180}
    ]
    monkeypatch.setattr(canonical_engine, "run_jscpd", lambda *a, **k: [_clone("public/b.ts", "main/a.py", lines=20)])

    def fake_classify(clones: list[dict]) -> list[dict]:
        return fake_pairs

    monkeypatch.setattr(canonical_engine, "classify_pairs", fake_classify)
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps({"pairs": []}), encoding="utf-8")
    report_dir = tmp_path / "reports"

    rc_report = invoke(["--baseline", str(baseline), "--report-dir", str(report_dir)])
    assert rc_report == 0  # Phase 1: report-only
    assert "new=1" in capsys.readouterr().out

    rc_enforce = invoke(["--baseline", str(baseline), "--report-dir", str(report_dir), "--max-new", "0"])
    assert rc_enforce == 1
    summary = json.loads((report_dir / "cross-repo-clone-summary.json").read_text())
    assert summary["new_pair_count"] == 1
    assert summary["pairs"] == fake_pairs
    assert io_calls == []


def test_domain_of_pair_classifies_decommission_domains() -> None:
    """P1.1 W0: প্রতি-ডোমেইন breakdown ওয়েভ W1–W7-এর সাথে সরাসরি মেপে যায়।"""
    assert xrd.domain_of_pair(
        "infrastructure/edge-gateway/src/lib/adminAudit.ts", "functions/_lib/adminAudit.ts"
    ) == "admin/control-plane"
    assert xrd.domain_of_pair(
        "infrastructure/edge-gateway/src/routes/mcpTower.ts", "functions/api/mcp-tower/[[path]].ts"
    ) == "admin/control-plane"
    assert xrd.domain_of_pair(
        "infrastructure/edge-gateway/src/routes/passkey.ts", "src/api/routes/passkey.ts"
    ) == "auth"
    assert xrd.domain_of_pair(
        "infrastructure/edge-gateway/src/lib/providerVault.ts", "functions/_lib/providerVault.ts"
    ) == "pool/provider"
    assert xrd.domain_of_pair(
        "infrastructure/edge-gateway/src/lib/userMemories.ts", "functions/_lib/userMemories.ts"
    ) == "user/memory"
    assert xrd.domain_of_pair(
        "infrastructure/edge-gateway/src/routes/agentExecute.ts", "functions/api/agent/execute.ts"
    ) == "agent/workspace"
    assert xrd.domain_of_pair(
        "infrastructure/edge-gateway/src/routes/research.ts", "src/api/routes/research.ts"
    ) == "research"
    assert xrd.domain_of_pair(
        "scripts/ci/create_cross_repo_patch.py", "scripts/ci/create_cross_repo_patch.py"
    ) == "patch-tooling"
    assert xrd.domain_of_pair(
        "infrastructure/edge-gateway/src/lib/sharedTypes.ts", "src/types/controlCenter.ts"
    ) == "gateway-core/misc"


def test_summarize_per_domain_counts_pairs_lines_and_allowlisted() -> None:
    def _pair(path_a: str, path_b: str, lines: int, kind: str = "exact") -> dict:
        return {
            "repo_a": "supremeai",
            "path_a": path_a,
            "repo_b": "supremeai-public",
            "path_b": path_b,
            "kind": kind,
            "lines": lines,
        }

    pairs = [
        _pair("infrastructure/edge-gateway/src/lib/providerVault.ts", "functions/_lib/providerVault.ts", 629),
        _pair("infrastructure/edge-gateway/src/lib/adminAudit.ts", "functions/_lib/adminAudit.ts", 245),
        _pair("scripts/ci/apply_cross_repo_patch.py", "scripts/ci/apply_cross_repo_patch.py", 11),
    ]
    allowed_keys = {
        ("supremeai", "scripts/ci/apply_cross_repo_patch.py", "supremeai-public", "scripts/ci/apply_cross_repo_patch.py", "exact")
    }
    out = xrd.summarize_per_domain(pairs, allowed_keys)
    assert out["pool/provider"] == {"pairs": 1, "lines": 629, "allowlisted": 0}
    assert out["admin/control-plane"] == {"pairs": 1, "lines": 245, "allowlisted": 0}
    assert out["patch-tooling"] == {"pairs": 1, "lines": 11, "allowlisted": 1}
    # pairs descending, tie-break: domain name ascending (deterministic)
    assert list(out) == ["admin/control-plane", "patch-tooling", "pool/provider"]


def test_render_summary_markdown_includes_domain_breakdown_table() -> None:
    md = xrd.render_summary_markdown(
        "supremeai-public",
        "abcdef123456",
        [],
        [],
        0,
        per_domain={"auth": {"pairs": 5, "lines": 1071, "allowlisted": 0}},
    )
    assert "ডোমেইন-ভিত্তিক breakdown" in md
    assert "| auth | 5 | 1071 | 0 |" in md


def test_mirror_registry_lints_clean_and_self_test_passes() -> None:
    """P1.1 W0: registry lint — roster লেনে প্রমাণ; lint লজিকের গভীর প্রমাণ guard-এর --self-test-এ।"""
    import subprocess
    import sys as _sys

    repo_root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [_sys.executable, str(repo_root / "scripts/ci/mirror_registry_guard.py")],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, f"registry lint failed:\n{result.stdout}\n{result.stderr}"
    assert "allowlist coverage verified" in result.stdout
