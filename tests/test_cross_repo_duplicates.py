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


# বাংলা মন্তব্য (#1627): একই directory success→failure হলে পুরনো evidence নয়।
def _artifact_scan_fixture(monkeypatch, tmp_path, entrypoint="canonical"):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    reports = tmp_path / "reports"
    reports.mkdir()
    baseline = tmp_path / "baseline.json"
    baseline.write_text('{"pairs": []}')
    allowlist = tmp_path / "allowlist.json"
    allowlist.write_text('{"allowlist": []}')
    inventory = reports / "inventory.json"
    monkeypatch.setattr(canonical_engine, "fetch_public_snapshot", lambda *a: ("a" * 40, tmp_path))
    monkeypatch.setattr(canonical_engine, "snapshot_private", lambda *a: tmp_path)

    def scanner(scan_root, output, *args):
        for kind in ("exact", "ast"):
            (output / f"xr-{kind}.json").write_text('{"duplicates": []}')
        return [_clone("main/a.py", "public/b.ts", lines=20)]

    monkeypatch.setattr(canonical_engine, "run_jscpd", scanner)
    cli = xrd.main if entrypoint == "legacy" else lambda argv: canonical_engine.main(["--scope", "cross-repo", *argv])

    def invoke(extra=()):
        return cli(["--report-dir", str(reports), "--inventory-out", str(inventory),
                    "--baseline", str(baseline), "--allowlist", str(allowlist), *extra])

    owned = [reports / "cross-repo-clone-summary.json", inventory, reports / "xr-exact.json", reports / "xr-ast.json"]
    return invoke, owned, baseline


@pytest.mark.parametrize("entrypoint", ["legacy", "canonical"])
@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("phase", ["fetch", "scanner"])
def test_failed_rerun_invalidates_only_owned_artifacts(monkeypatch, tmp_path, entrypoint, strict, phase):
    invoke, owned, baseline = _artifact_scan_fixture(monkeypatch, tmp_path, entrypoint)
    keep = tmp_path / "reports/unrelated.json"
    keep.write_text('{"keep": true}')
    assert invoke() == 0
    assert all(path.exists() for path in owned)
    original_baseline = baseline.read_bytes()

    def fail(*args):
        if phase == "scanner":
            owned[2].write_text('{"duplicates": []}')
        raise RuntimeError("fixture source unavailable")

    monkeypatch.setattr(canonical_engine, "fetch_public_snapshot" if phase == "fetch" else "run_jscpd", fail)
    assert invoke(["--no-online-skip"] if strict else []) == (1 if strict else 0)
    assert not any(path.exists() for path in owned)
    assert json.loads(keep.read_text()) == {"keep": True}
    assert baseline.read_bytes() == original_baseline


def test_invalid_input_rerun_does_not_leave_prior_scan_evidence(monkeypatch, tmp_path):
    invoke, owned, baseline = _artifact_scan_fixture(monkeypatch, tmp_path)
    assert invoke() == 0
    baseline.write_text("{broken")
    with pytest.raises(ValueError):
        invoke()
    assert not any(path.exists() for path in owned)
    assert baseline.read_text() == "{broken"


def test_verified_enforcement_failure_retains_fresh_evidence(monkeypatch, tmp_path):
    invoke, owned, _ = _artifact_scan_fixture(monkeypatch, tmp_path)
    assert invoke(["--max-new", "0"]) == 1
    assert all(path.exists() for path in owned)
    assert json.loads(owned[0].read_text())["public_head_sha"] == "a" * 40
    assert json.loads(owned[0].read_text())["new_pair_count"] == 1
    assert json.loads(owned[1].read_text())["jscpd_exact_active"]


@pytest.mark.parametrize("protected", ["baseline", "allowlist", "raw-output"])
def test_artifact_aliases_are_rejected_before_destructive_cleanup(monkeypatch, tmp_path, protected):
    invoke, owned, baseline = _artifact_scan_fixture(monkeypatch, tmp_path)
    assert invoke() == 0
    target = {"baseline": baseline, "allowlist": tmp_path / "allowlist.json", "raw-output": owned[2]}[protected]
    before = target.read_bytes()
    assert invoke(["--inventory-out", str(target)]) == 2
    assert target.read_bytes() == before


@pytest.mark.parametrize("code", [0, 2, -9])
def test_direct_scanner_never_reuses_previous_raw_reports(monkeypatch, tmp_path, code):
    from types import SimpleNamespace

    for kind in ("exact", "ast"):
        (tmp_path / f"xr-{kind}.json").write_text('{"duplicates": []}')
    monkeypatch.setattr(canonical_engine, "resolve_jscpd", lambda *a, **k: ["fixture-scanner"])
    monkeypatch.setattr(canonical_engine.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=code))
    with pytest.raises(RuntimeError):
        canonical_engine.run_jscpd(tmp_path, tmp_path, 10, 30, 0.8)
    assert not list(tmp_path.glob("xr-*.json"))


@pytest.mark.parametrize("payload,code", [("not-json", 0), ("[]", 0), ('{"duplicates": null}', 0), ('{"duplicates": []}', 2)])
def test_direct_scanner_invalid_fresh_output_is_not_valid_evidence(monkeypatch, tmp_path, payload, code):
    from types import SimpleNamespace

    monkeypatch.setattr(canonical_engine, "resolve_jscpd", lambda *a, **k: ["fixture-scanner"])

    def scanner(command, **kwargs):
        name = command[command.index("--report-name") + 1]
        (tmp_path / f"{name}.json").write_text(payload)
        return SimpleNamespace(returncode=code)

    monkeypatch.setattr(canonical_engine.subprocess, "run", scanner)
    with pytest.raises(RuntimeError):
        canonical_engine.run_jscpd(tmp_path, tmp_path, 10, 30, 0.8)
    assert not list(tmp_path.glob("xr-*.json"))


def test_direct_scanner_accepts_fresh_finding_exit_code(monkeypatch, tmp_path):
    from types import SimpleNamespace

    monkeypatch.setattr(canonical_engine, "resolve_jscpd", lambda *a, **k: ["fixture-scanner"])

    def scanner(command, **kwargs):
        name = command[command.index("--report-name") + 1]
        report = {"duplicates": [_jscpd_item("main/a.py", "public/b.ts")]}
        (tmp_path / f"{name}.json").write_text(json.dumps(report))
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(canonical_engine.subprocess, "run", scanner)
    clones = canonical_engine.run_jscpd(tmp_path, tmp_path, 10, 30, 0.8)
    assert {clone["kind"] for clone in clones} == {"exact", "ast"}
    assert len(list(tmp_path.glob("xr-*.json"))) == 2


@pytest.mark.parametrize("extra", [["--public-repo", "untrusted/peer"], ["--similarity", "0"]])
def test_rejected_scan_configuration_invalidates_old_evidence(monkeypatch, tmp_path, extra):
    invoke, owned, _ = _artifact_scan_fixture(monkeypatch, tmp_path)
    assert invoke() == 0
    assert invoke(extra) == 2
    assert not any(path.exists() for path in owned)


def test_invalid_allowlist_cleans_previous_evidence(monkeypatch, tmp_path):
    invoke, owned, _ = _artifact_scan_fixture(monkeypatch, tmp_path)
    assert invoke() == 0
    (tmp_path / "allowlist.json").write_text("{broken")
    with pytest.raises(ValueError):
        invoke()
    assert not any(path.exists() for path in owned)


@pytest.mark.parametrize("phase", ["inventory", "step-summary"])
def test_partial_publication_never_leaves_valid_looking_scan(monkeypatch, tmp_path, phase):
    invoke, owned, _ = _artifact_scan_fixture(monkeypatch, tmp_path)
    assert invoke() == 0
    if phase == "inventory":
        original_write = Path.write_text

        def fail_write(path, text, *args, **kwargs):
            if path == owned[1]:
                original_write(path, "partial", *args, **kwargs)
                raise OSError("fixture disk failure")
            return original_write(path, text, *args, **kwargs)

        monkeypatch.setattr(Path, "write_text", fail_write)
    else:
        monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "nonexistent/summary"))
    with pytest.raises(OSError):
        invoke()
    assert not any(path.exists() for path in owned)


@pytest.mark.parametrize("alias_kind", ["symlink", "hardlink", "relative", "parent"])
def test_alias_guards_preserve_protected_input_bytes(monkeypatch, tmp_path, alias_kind):
    invoke, owned, baseline = _artifact_scan_fixture(monkeypatch, tmp_path)
    assert invoke() == 0
    alias = tmp_path / "alias.json"
    if alias_kind == "symlink":
        alias.symlink_to(baseline)
    elif alias_kind == "hardlink":
        alias.hardlink_to(baseline)
    elif alias_kind == "relative":
        alias = tmp_path / "reports/../baseline.json"
    else:
        alias = baseline / "child.json"
    before = baseline.read_bytes()
    assert invoke(["--inventory-out", str(alias)]) == 2
    assert baseline.read_bytes() == before
    assert all(path.exists() for path in owned)


def test_output_cannot_be_parent_of_another_output(monkeypatch, tmp_path):
    invoke, owned, _ = _artifact_scan_fixture(monkeypatch, tmp_path)
    assert invoke() == 0
    before = owned[2].read_bytes()
    assert invoke(["--inventory-out", str(owned[2] / "child.json")]) == 2
    assert owned[2].read_bytes() == before


def test_cleanup_error_is_hard_failure_and_other_outputs_are_invalidated(monkeypatch, tmp_path):
    invoke, owned, _ = _artifact_scan_fixture(monkeypatch, tmp_path)
    assert invoke() == 0
    original_unlink = Path.unlink

    def blocked(path, *args, **kwargs):
        if path == owned[0]:
            raise PermissionError("fixture artifact locked")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", blocked)
    with pytest.raises(PermissionError):
        invoke()
    assert owned[0].exists()
    assert not any(path.exists() for path in owned[1:])


@pytest.mark.parametrize("phase", ["discovery", "second-pass", "malformed-clone"])
def test_direct_scanner_cleans_all_reports_if_scan_incomplete(monkeypatch, tmp_path, phase):
    from types import SimpleNamespace

    reports = canonical_engine._raw_cross_repo_reports(tmp_path)
    for report in reports:
        report.write_text('{"duplicates": []}')

    def discover(*args, **kwargs):
        if phase == "discovery":
            raise RuntimeError("fixture engine missing")
        return ["fixture-scanner"]

    def scanner(command, **kwargs):
        name = command[command.index("--report-name") + 1]
        if phase == "second-pass" and name == "xr-ast":
            raise OSError("fixture engine unavailable")
        payload = {"duplicates": [None] if phase == "malformed-clone" else []}
        (tmp_path / f"{name}.json").write_text(json.dumps(payload))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(canonical_engine, "resolve_jscpd", discover)
    monkeypatch.setattr(canonical_engine.subprocess, "run", scanner)
    with pytest.raises((RuntimeError, OSError)):
        canonical_engine.run_jscpd(tmp_path, tmp_path, 10, 30, 0.8)
    assert not any(report.exists() for report in reports)


def test_successful_rerun_replaces_previous_nonempty_summary_and_inventory(monkeypatch, tmp_path):
    invoke, owned, _ = _artifact_scan_fixture(monkeypatch, tmp_path)
    assert invoke() == 0
    assert json.loads(owned[0].read_text())["cross_pair_count"] == 1
    monkeypatch.setattr(canonical_engine, "run_jscpd", lambda *args: [])
    assert invoke() == 0
    assert json.loads(owned[0].read_text())["cross_pair_count"] == 0
    assert json.loads(owned[1].read_text())["jscpd_exact_active"] == []
    assert json.loads(owned[1].read_text())["jscpd_ast_similar_active"] == []


def test_real_subprocess_relative_reports_and_failed_rerun(monkeypatch, tmp_path):
    # বাংলা: offline executable fixture; cwd বদলালেও owned report path একই থাকে।
    scanner = tmp_path / "scanner.py"
    scanner.write_text(
        "import json, os, pathlib, sys\n"
        "args = sys.argv\n"
        "out = pathlib.Path(args[args.index('--output') + 1])\n"
        "name = args[args.index('--report-name') + 1]\n"
        "if not os.environ.get('FIXTURE_ENGINE_FAIL'):\n"
        "    (out / (name + '.json')).write_text(json.dumps({'duplicates': []}))\n"
        "sys.exit(2 if os.environ.get('FIXTURE_ENGINE_FAIL') else 1)\n"
    )
    root = tmp_path / "scan"
    root.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(canonical_engine, "resolve_jscpd", lambda *a, **k: [sys.executable, str(scanner)])
    assert canonical_engine.run_jscpd(root, Path("reports"), 10, 30, 0.8) == []
    assert len(list((tmp_path / "reports").glob("xr-*.json"))) == 2
    assert not (root / "reports").exists()
    monkeypatch.setenv("FIXTURE_ENGINE_FAIL", "1")
    with pytest.raises(RuntimeError):
        canonical_engine.run_jscpd(root, Path("reports"), 10, 30, 0.8)
    assert not list((tmp_path / "reports").glob("xr-*.json"))


def test_explicit_baseline_update_still_uses_verified_current_pairs(monkeypatch, tmp_path):
    invoke, owned, baseline = _artifact_scan_fixture(monkeypatch, tmp_path)
    assert invoke(["--update-baseline"]) == 0
    current = json.loads(baseline.read_text())
    assert current["public_head_sha"] == "a" * 40
    assert current["pair_count"] == 1
    before = baseline.read_bytes()

    def fail(*args):
        raise RuntimeError("fixture source unavailable")

    monkeypatch.setattr(canonical_engine, "fetch_public_snapshot", fail)
    assert invoke(["--update-baseline"]) == 0
    assert baseline.read_bytes() == before
    assert not any(path.exists() for path in owned)


def test_second_pass_requires_its_own_fresh_report(monkeypatch, tmp_path):
    from types import SimpleNamespace

    monkeypatch.setattr(canonical_engine, "resolve_jscpd", lambda *a, **k: ["fixture-scanner"])

    def scanner(command, **kwargs):
        if command[command.index("--report-name") + 1] == "xr-exact":
            for kind in ("exact", "ast"):
                (tmp_path / f"xr-{kind}.json").write_text('{"duplicates": []}')
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(canonical_engine.subprocess, "run", scanner)
    with pytest.raises(RuntimeError):
        canonical_engine.run_jscpd(tmp_path, tmp_path, 10, 30, 0.8)
    assert not list(tmp_path.glob("xr-*.json"))
