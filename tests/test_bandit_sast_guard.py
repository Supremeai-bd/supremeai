#!/usr/bin/env python3
"""tests/test_bandit_sast_guard.py — fail-closed behavioral suite for #1809.

Verifies the Python source static-security ratchet gate delivered by #1809:

  - exclusion predicate: the exact #1809 exclusion set (test-pattern files,
    the labeled teaching sample core/examples/sample_buggy.py, paths outside
    the scan targets, never .github/**);
  - aggregation: bandit JSON reports aggregate to (path, test_id) -> count
    with the exclusions applied and counts preserved;
  - ratchet semantics: equal counts pass, grown counts and new (path, id)
    pairs are drift, shrunk counts are improvements (shrink the baseline
    entry in the same change);
  - routing decision tree: NEW drift under scripts/** is fail-closed
    (exit 1 — the agent-bridge-able surface), drift under the satellite
    mirrors (core/, gateway/, browser/, ...) is report-only (exit 0) per the
    #1809 never-do (agents never edit the mirrors); a missing or malformed
    baseline fail-closes; a missing bandit binary skips with evidence and
    NEVER fabricates a PASS (the #1760 honest-degradation pattern);
  - live baseline pin: on the real repo the dated floor passes --check
    (the landing state), and its meta provenance is intact;
  - wiring SSOT: the guard is present in the LIVE run_all_guards.py roster
    and the LIVE .githooks/pre-push hook (never duplicated here).

Design (zero-dependency doctrine, dual mode — pytest + stdlib runners):

  - pytest:  pytest tests/test_bandit_sast_guard.py
  - stdlib:  python3 tests/test_bandit_sast_guard.py   (plain runner)

Scanner-dependent paths are hermetic: run_bandit_json / bandit_version are
monkeypatched with fixture reports, so every test is offline and
deterministic — the same pattern as the guard's own --self-test.
"""

from __future__ import annotations

import importlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent / "ci"))  # nightly_ops_support
from nightly_ops_support import nightly_text  # noqa: E402 — split nightly workflow loader

REPO_ROOT = Path(__file__).resolve().parents[1]
GUARD = REPO_ROOT / "scripts" / "ci" / "bandit_sast_guard.py"
BASELINE = "scripts/ci/bandit_sast_baseline.json"
TAG = "[bandit-sast-guard]"

sys.path.insert(0, str(REPO_ROOT / "scripts" / "ci"))
guard = importlib.import_module("bandit_sast_guard")

# --------------------------------------------------------------------------- #
# Wiring SSOT: the live roster and the live hook carry the guard               #
# --------------------------------------------------------------------------- #

def test_guard_module_reachable_and_pinned() -> None:
    assert GUARD.is_file(), f"guard script missing: {GUARD}"
    src = GUARD.read_text(encoding="utf-8")
    assert BASELINE in src, "guard must name its versioned baseline file"
    assert "shrink-only" in src, "ratchet doctrine must be stated in the guard"
    assert TAG in src, "evidence tag must stay stable for CI grepping"
    assert guard.PINNED_BANDIT == "1.9.4", "scanner pin must stay explicit"


def test_live_roster_and_hook_wiring() -> None:
    roster = REPO_ROOT / "scripts" / "ci" / "run_all_guards.py"
    assert roster.is_file(), "run_all_guards.py must exist"
    assert "scripts/ci/bandit_sast_guard.py" in roster.read_text(encoding="utf-8"), (
        "guard missing from the run_all_guards roster"
    )
    hook = REPO_ROOT / ".githooks" / "pre-push"
    assert hook.is_file(), ".githooks/pre-push must exist"
    htext = hook.read_text(encoding="utf-8")
    assert "bandit_sast_guard.py" in htext, "guard missing from the pre-push hook"
    assert "BANDIT SAST GUARD (#1809)" in htext, "hook section must document the guard"


# --------------------------------------------------------------------------- #
# Exclusion predicate + aggregation                                            #
# --------------------------------------------------------------------------- #

def test_exclusion_predicate_is_the_1809_set() -> None:
    assert not guard.is_test_path("scripts/ci/bandit_sast_guard.py")
    assert guard.is_test_path("core/tests/test_x.py")
    assert guard.is_test_path("scripts/agents/test_foo.py")
    assert guard.is_test_path("core/api/conftest.py")
    assert guard.is_test_path("gateway/tests/unit/deep_test.py")
    assert not guard.is_test_path("scripts/ci/data/fixture.py")
    assert guard.in_scan_targets("core/api/x.py")
    assert not guard.in_scan_targets("studio/src/x.ts")
    assert not guard.in_scan_targets(".github/workflows/ci.yml")


def test_aggregation_applies_exclusions_and_counts() -> None:
    fake = {
        "results": [
            {"filename": "scripts/a.py", "test_id": "B602"},
            {"filename": "scripts/a.py", "test_id": "B602"},
            {"filename": "scripts/test_a.py", "test_id": "B101"},
            {"filename": "core/examples/sample_buggy.py", "test_id": "B102"},
            {"filename": "core/b.py", "test_id": "B324"},
            {"filename": "studio/outside.py", "test_id": "B101"},
            {"filename": "", "test_id": "B101"},
        ]
    }
    agg, raw, skipped = guard.aggregate(fake)
    assert raw == 7 and skipped == 4, (raw, skipped)
    assert agg == {"scripts/a.py": {"B602": 2}, "core/b.py": {"B324": 1}}, agg


# --------------------------------------------------------------------------- #
# Ratchet semantics                                                            #
# --------------------------------------------------------------------------- #

def test_ratchet_equal_grown_shrunk_new_pair() -> None:
    baseline = {"scripts/a.py": {"B602": 2}, "core/b.py": {"B324": 1}}
    drift, improvements, _ = guard.compare(
        {"scripts/a.py": {"B602": 2}, "core/b.py": {"B324": 1}}, baseline
    )
    assert not drift and not improvements, (drift, improvements)
    drift, _, _ = guard.compare({"scripts/new.py": {"B105": 1}}, baseline)
    assert len(drift) == 1 and drift[0]["path"] == "scripts/new.py"
    drift, _, _ = guard.compare({"scripts/a.py": {"B602": 3}}, baseline)
    assert len(drift) == 1 and drift[0]["current"] == 3 and drift[0]["baseline"] == 2
    _, improvements, _ = guard.compare({"scripts/a.py": {"B602": 1}}, baseline)
    assert len(improvements) == 1 and improvements[0]["current"] == 1


# --------------------------------------------------------------------------- #
# Decision tree (hermetic: scanner seams monkeypatched)                        #
# --------------------------------------------------------------------------- #

def _sandbox_repo(tmp: Path, baseline_findings: dict) -> Path:
    root = tmp
    (root / "scripts" / "ci").mkdir(parents=True, exist_ok=True)
    (root / BASELINE).write_text(
        json.dumps({"meta": {"issue": 1809, "tool": "bandit"}, "findings": baseline_findings}),
        encoding="utf-8",
    )
    return root


def test_decision_tree_scripts_failclosed_satellite_reportonly() -> None:
    with tempfile.TemporaryDirectory(prefix="bandit-guard-test-") as td:
        root = _sandbox_repo(Path(td), {"core/b.py": {"B324": 1}})
        saved_run, saved_ver = guard.run_bandit_json, guard.bandit_version
        try:
            guard.bandit_version = lambda: "1.9.4"
            guard.run_bandit_json = lambda paths, cwd: {
                "results": [
                    {"filename": "scripts/new.py", "test_id": "B602"},
                    {"filename": "core/b.py", "test_id": "B324"},
                    {"filename": "core/c.py", "test_id": "B324"},
                ]
            }
            code, drift, report_only, _notes = guard.evaluate(root)
            assert code == 1, (code, drift)
            assert [d["path"] for d in drift] == ["scripts/new.py"], drift
            assert [d["path"] for d in report_only] == ["core/c.py"], report_only
            assert not any(d["path"] == "core/b.py" for d in drift + report_only), (
                "an at-baseline satellite pair must stay silent"
            )
        finally:
            guard.run_bandit_json, guard.bandit_version = saved_run, saved_ver


def test_files_mode_honest_skip_for_off_target_changes() -> None:
    with tempfile.TemporaryDirectory(prefix="bandit-guard-test-") as td:
        root = _sandbox_repo(Path(td), {})
        saved_ver = guard.bandit_version
        try:
            guard.bandit_version = lambda: "1.9.4"
            code, drift, _ro, notes = guard.evaluate(root, files=["README.md", "studio/x.py"])
            assert code == 0 and not drift
            assert any("nothing to scan" in n for n in notes), notes
        finally:
            guard.bandit_version = saved_ver


def test_missing_bandit_skips_with_evidence_never_fake_pass() -> None:
    with tempfile.TemporaryDirectory(prefix="bandit-guard-test-") as td:
        root = _sandbox_repo(Path(td), {})
        saved_ver = guard.bandit_version
        try:
            guard.bandit_version = lambda: None
            code, drift, _ro, notes = guard.evaluate(root)
            assert code == 0 and not drift, (code, drift)
            assert any("not installed" in n for n in notes), notes
            assert any("skipped with evidence" in n for n in notes), notes
        finally:
            guard.bandit_version = saved_ver


def test_missing_or_malformed_baseline_fails_closed() -> None:
    with tempfile.TemporaryDirectory(prefix="bandit-guard-test-") as td:
        root = Path(td)  # no baseline file at all
        (root / "scripts" / "ci").mkdir(parents=True)
        saved_run, saved_ver = guard.run_bandit_json, guard.bandit_version
        try:
            guard.bandit_version = lambda: "1.9.4"
            code, drift, _, _ = guard.evaluate(root)
            assert code == 1 and drift and drift[0]["test_id"] == "BASELINE", (code, drift)
            (root / BASELINE).write_text("{not json", encoding="utf-8")
            code2, drift2, _, _ = guard.evaluate(root)
            assert code2 == 1 and drift2[0]["test_id"] == "BASELINE"
        finally:
            guard.run_bandit_json, guard.bandit_version = saved_run, saved_ver


# --------------------------------------------------------------------------- #
# Live baseline pin (the dated floor at the landing head)                      #
# --------------------------------------------------------------------------- #

def test_live_baseline_meta_provenance() -> None:
    bl_path = REPO_ROOT / BASELINE
    assert bl_path.is_file(), "the versioned baseline must be landed with the guard"
    data = json.loads(bl_path.read_text(encoding="utf-8"))
    meta = data["meta"]
    assert meta["tool"] == "bandit" and meta["tool_version"] == guard.PINNED_BANDIT
    assert meta["issue"] == 1809
    assert meta["doctrine"].startswith("shrink-only")
    assert isinstance(data["findings"], dict) and data["findings"], "floor must be non-empty"


def test_guard_self_test_suite_passes() -> None:
    r = subprocess.run(
        [sys.executable, str(GUARD), "--self-test"],
        cwd=REPO_ROOT, capture_output=True, text=True, timeout=120, check=False,
    )
    assert r.returncode == 0, f"guard --self-test failed:\n{r.stdout}\n{r.stderr}"


# বাংলা মন্তব্য (#1608): source text নয়, scanner coverage/verdict-ই evidence।
def _evaluate_fixture(report=None, *, version="1.9.4", error=None, require_tool=False):
    from unittest.mock import patch

    with tempfile.TemporaryDirectory(prefix="bandit-evidence-test-") as td:
        root = _sandbox_repo(Path(td), {})
        with patch.object(guard, "bandit_version", return_value=version), patch.object(
            guard, "run_bandit_json", return_value=report, side_effect=error,
        ):
            return guard.evaluate(root, **({"require_tool": True} if require_tool else {}))


def test_partial_scanner_errors_fail_closed_without_source_leak():
    result = _evaluate_fixture({"results": [], "errors": [{"reason": "PRIVATE_SOURCE_CANARY"}]})
    code, drift, _, notes = result
    assert code == 1 and drift[0]["test_id"] == "SCAN_ERROR", result
    assert "scan_status=SCAN_FAIL" in notes
    assert "PRIVATE_SOURCE_CANARY" not in json.dumps(result)


def test_malformed_scanner_reports_fail_closed():
    for report in (None, [], {}, {"results": None}, {"results": "wrong"},
                   {"results": [None]}, {"results": [{}]},
                   {"results": [], "errors": "wrong"}):
        result = _evaluate_fixture(report)
        assert result[0] == 1 and result[1][0]["test_id"] == "SCAN_ERROR", result


def test_scanner_process_errors_fail_closed_without_traceback_or_snippets():
    for error in (RuntimeError("PRIVATE_SOURCE_CANARY"), OSError("PRIVATE_SOURCE_CANARY"),
                  subprocess.TimeoutExpired("PRIVATE_SOURCE_CANARY", 1)):
        result = _evaluate_fixture(error=error)
        assert result[0] == 1 and result[1][0]["test_id"] == "SCAN_ERROR", result
        assert "PRIVATE_SOURCE_CANARY" not in json.dumps(result)


def test_required_tool_missing_or_wrong_version_fails_closed():
    for version in (None, "unknown", "1.0.0"):
        result = _evaluate_fixture({"results": []}, version=version, require_tool=True)
        assert result[0] == 1 and result[1][0]["test_id"] == "TOOL", result
        assert "scan_status=SCAN_FAIL" in result[3]


def test_scan_statuses_distinguish_clean_failure_and_optional_skip():
    clean = _evaluate_fixture({"results": []}, require_tool=True)
    fail = _evaluate_fixture({"results": [{"filename": "scripts/new.py", "test_id": "B602"}]})
    skip = _evaluate_fixture(version=None)
    assert clean[0] == 0 and "scan_status=SCAN_PASS" in clean[3], clean
    assert fail[0] == 1 and "scan_status=SCAN_FAIL" in fail[3], fail
    assert skip[0] == 0 and "scan_status=TOOL_MISSING_SKIP" in skip[3], skip


def test_skipped_scan_text_never_claims_ratchet_clean():
    import contextlib
    import io

    skip = _evaluate_fixture(version=None)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        guard.render(skip[1], skip[2], [], skip[3])
    assert "TOOL_MISSING_SKIP" in out.getvalue()
    assert "ratchet clean" not in out.getvalue()


def test_cli_machine_status_and_required_flag():
    import contextlib
    import io
    from unittest.mock import patch

    for required, expected_code, status in ((False, 0, "TOOL_MISSING_SKIP"), (True, 1, "SCAN_FAIL")):
        out, err = io.StringIO(), io.StringIO()
        argv = ["bandit_sast_guard.py", "--json"] + (["--require-tool"] if required else [])
        with patch.object(sys, "argv", argv), patch.object(guard, "bandit_version", return_value=None):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = guard.main()
        assert code == expected_code
        assert json.loads(out.getvalue())["scan_status"] == status


def test_empty_changed_set_skips_without_scanning_whole_tree():
    from unittest.mock import patch

    with tempfile.TemporaryDirectory(prefix="bandit-empty-files-") as td:
        root = _sandbox_repo(Path(td), {})
        with patch.object(guard, "bandit_version", return_value="1.9.4"), patch.object(guard, "run_bandit_json") as run:
            result = guard.evaluate(root, files=[])
            assert result[0] == 0 and "scan_status=SCAN_SKIPPED" in result[3], result
            run.assert_not_called()


def test_process_failure_and_bad_json_do_not_leak_scanner_output():
    from types import SimpleNamespace
    from unittest.mock import patch

    for returncode, stdout in ((2, "PRIVATE_SOURCE_CANARY"), (0, "PRIVATE_SOURCE_CANARY")):
        proc = SimpleNamespace(returncode=returncode, stdout=stdout, stderr="PRIVATE_SOURCE_CANARY")
        with patch.object(guard.shutil, "which", return_value="bandit"), patch.object(
            guard.subprocess, "run", return_value=proc,
        ):
            try:
                guard.run_bandit_json(["scripts"], REPO_ROOT)
            except RuntimeError as exc:
                assert "PRIVATE_SOURCE_CANARY" not in str(exc)
            else:
                raise AssertionError("invalid scanner execution was accepted")


def test_nightly_environment_requires_tool_without_duplicate_scan():
    import contextlib
    import io
    from unittest.mock import patch

    out = io.StringIO()
    with patch.dict("os.environ", {"BANDIT_REQUIRE_TOOL": "1"}), patch.object(
        sys, "argv", ["bandit_sast_guard.py", "--json"],
    ), patch.object(guard, "bandit_version", return_value=None):
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            assert guard.main() == 1
    assert json.loads(out.getvalue())["scan_status"] == "SCAN_FAIL"


def test_cli_empty_files_has_explicit_skipped_mode():
    import contextlib
    import io
    from unittest.mock import patch

    out = io.StringIO()
    with patch.object(sys, "argv", ["bandit_sast_guard.py", "--json", "--files"]), patch.object(
        guard, "bandit_version", return_value="1.9.4",
    ), patch.object(guard, "run_bandit_json") as run:
        with contextlib.redirect_stdout(out):
            assert guard.main() == 0
        run.assert_not_called()
    result = json.loads(out.getvalue())
    assert result["mode"] == "files" and result["scan_status"] == "SCAN_SKIPPED"


def test_nightly_requires_the_pinned_real_scan():
    workflow = nightly_text()
    roster = workflow.split("\n  guard-roster:\n", 1)[1].split("\n  silent-error:\n", 1)[0]
    assert 'bandit==1.9.4' in roster
    run_step = roster.split("    - name: Run every guard\n", 1)[1].split("\n    - name:", 1)[0]
    assert "BANDIT_REQUIRE_TOOL: '1'" in run_step
    assert "python scripts/ci/run_all_guards.py --full" in roster
    assert 'pip install pip-audit "bandit[sarif]==1.9.4"' in workflow


# --------------------------------------------------------------------------- #
# #1598 relocation doctrine: classification, manifest, reconcile               #
# --------------------------------------------------------------------------- #

def test_relocation_classification_is_advisory_only() -> None:
    # বাংলা মন্তব্য (#1598): শ্রেণিবিন্যাস শুধু দৃশ্যমানতা যোগ করে — compare-এর
    # কড়া path-exact সিদ্ধান্ত কখনো বদলায় না (auto-forgive নিষিদ্ধ)।
    baseline = {"scripts/ops/old_one.py": {"B602": 2}, "scripts/ops/old_two.py": {"B602": 1}}
    current = {
        "scripts/new/old_one.py": {"B602": 2},
        "scripts/x/old_two.py": {"B602": 1},
        "scripts/y/old_two.py": {"B602": 1},
    }
    with tempfile.TemporaryDirectory(prefix="bandit-reloc-pytest-") as td:
        drift = [
            {"path": "scripts/new/old_one.py", "test_id": "B602", "baseline": 0, "current": 2},
            {"path": "scripts/x/old_two.py", "test_id": "B602", "baseline": 0, "current": 1},
            {"path": "scripts/elsewhere.py", "test_id": "B101", "baseline": 0, "current": 1},
        ]
        counts = guard.classify_drift_relocations(current, drift, baseline, Path(td))
        assert drift[0]["reloc_class"] == "reloc_candidate" and drift[0]["reloc_from"] == "scripts/ops/old_one.py"
        assert drift[1]["reloc_class"] == "reloc_ambiguous", "দুই current heir — basename ambiguity"
        assert drift[2]["reloc_class"] == "untriaged"
        assert counts == {"reloc_candidate": 1, "reloc_ambiguous": 1, "reloc_grown": 0, "untriaged": 1}, counts


def test_relocation_manifest_validation_fail_closed() -> None:
    with tempfile.TemporaryDirectory(prefix="bandit-manifest-pytest-") as td:
        root = Path(td)
        (root / "scripts" / "new").mkdir(parents=True)
        (root / "scripts" / "new" / "thing.py").write_text("x = 1\n", encoding="utf-8")
        # লিগ্যাসি baseline (ম্যানিফেস্ট অনুপস্থিত) — বৈধ।
        assert guard.validate_relocation_manifest({"meta": {}, "findings": {}}, root) == []
        # সৎ ম্যানিফেস্ট — বৈধ।
        good = {
            "meta": {"relocations": [{"from": "scripts/ops/thing.py", "to": "scripts/new/thing.py", "rules": {"B602": 2}}]},
            "findings": {"scripts/new/thing.py": {"B602": 2}},
        }
        assert guard.validate_relocation_manifest(good, root) == []
        # পুরনো path ডিস্কে ফিরে এলে fail-closed।
        (root / "scripts" / "ops").mkdir(parents=True)
        (root / "scripts" / "ops" / "thing.py").write_text("y = 2\n", encoding="utf-8")
        assert any("still exists on disk" in e for e in guard.validate_relocation_manifest(good, root))
        (root / "scripts" / "ops" / "thing.py").unlink()
        # basename mismatch — fail-closed (গ্লোবাল basename match কখনো নয়)।
        bad_base = {
            "meta": {"relocations": [{"from": "scripts/ops/thing.py", "to": "scripts/renamed.py", "rules": {"B602": 2}}]},
            "findings": {"scripts/renamed.py": {"B602": 2}},
        }
        assert any("basename identity mismatch" in e for e in guard.validate_relocation_manifest(bad_base, root))
        # count অসঙ্গতি — fail-closed।
        bad_cnt = {
            "meta": {"relocations": [{"from": "scripts/ops/thing.py", "to": "scripts/new/thing.py", "rules": {"B602": 5}}]},
            "findings": {"scripts/new/thing.py": {"B602": 2}},
        }
        assert any("!= manifest" in e for e in guard.validate_relocation_manifest(bad_cnt, root))


def test_inconsistent_manifest_fails_closed_in_evaluate() -> None:
    # বাংলা মন্তব্য (#1598): অসঙ্গত ম্যানিফেস্ট = অবিশ্বস্ত floor → BASELINE ব্যর্থতা।
    from unittest.mock import patch

    with tempfile.TemporaryDirectory(prefix="bandit-manifest-eval-") as td:
        root = _sandbox_repo(Path(td), {"scripts/new.py": {"B602": 2}})
        data = json.loads((root / BASELINE).read_text(encoding="utf-8"))
        data["meta"]["relocations"] = [{"from": "scripts/ops/thing.py", "to": "scripts/new.py", "rules": {"B602": 9}}]
        (root / BASELINE).write_text(json.dumps(data), encoding="utf-8")
        with patch.object(guard, "bandit_version", return_value="1.9.4"), patch.object(
            guard, "run_bandit_json", return_value={"results": [{"filename": "scripts/new.py", "test_id": "B602"}]}
        ):
            code, drift, _ro, _notes = guard.evaluate(root)
        assert code == 1 and drift and drift[0]["test_id"] == "BASELINE", (code, drift)


def test_reconcile_plan_strict_identity_and_refusals() -> None:
    with tempfile.TemporaryDirectory(prefix="bandit-plan-pytest-") as td:
        root = Path(td)
        (root / "scripts" / "ci").mkdir(parents=True)
        baseline = {
            "scripts/ops/moved.py": {"B602": 2},
            "scripts/grown.py": {"B101": 1},
            "scripts/one/twin.py": {"B101": 1},
            "scripts/two/twin.py": {"B101": 1},
            "scripts/gone.py": {"B101": 3},
        }
        current = {
            "scripts/newdir/moved.py": {"B602": 2},
            "scripts/grown.py": {"B101": 4},
            "scripts/amb/twin.py": {"B101": 1},
        }
        plan = guard.compute_relocation_plan(current, baseline, root)
        assert len(plan["moves"]) == 1
        move = plan["moves"][0]
        assert move["from"] == "scripts/ops/moved.py" and move["to"] == "scripts/newdir/moved.py"
        assert move["rules"] == {"B602": 2} and move["old_rules"] == {"B602": 2}
        assert plan["dead"] == ["scripts/gone.py"], "heir-বিহীন path = dead entry (shrink)"
        assert [a["basename"] for a in plan["ambiguous"]] == ["twin.py"], "একই basename-এ দুই candidate — কখনো মেলানো হয় না"
        assert plan["unresolved"] and plan["unresolved"][0]["from"] == "scripts/grown.py"
        # improved move (counts শুধু কমে) বৈধ।
        plan2 = guard.compute_relocation_plan({"scripts/better/better.py": {"B101": 1}}, {"scripts/worse/better.py": {"B101": 3}}, root)
        assert len(plan2["moves"]) == 1 and plan2["moves"][0]["rules"] == {"B101": 1}
        # heir baseline-এ থাকলে refuse — মুভ কভারেজ বাড়িয়ে দিতে পারে।
        (root / "scripts" / "exists.py").write_text("e = 1\n", encoding="utf-8")
        plan3 = guard.compute_relocation_plan(
            {"scripts/exists.py": {"B101": 1}},
            {"scripts/oldx/exists.py": {"B101": 1}, "scripts/exists.py": {"B101": 5}},
            root,
        )
        assert not plan3["moves"] and "already baselined" in plan3["unresolved"][0]["reason"], plan3


def test_reconcile_apply_records_manifest_and_preserves_floor() -> None:
    with tempfile.TemporaryDirectory(prefix="bandit-apply-pytest-") as td:
        root = Path(td)
        (root / "scripts" / "ci").mkdir(parents=True)
        (root / "scripts" / "newdir").mkdir(parents=True)
        (root / "scripts" / "newdir" / "moved.py").write_text("x = 1\n", encoding="utf-8")
        baseline = {"scripts/ops/moved.py": {"B602": 2}, "scripts/gone.py": {"B101": 3}}
        (root / BASELINE).write_text(
            json.dumps({"meta": {"issue": 1809, "tool": "bandit", "tool_version": guard.PINNED_BANDIT}, "findings": baseline}),
            encoding="utf-8",
        )
        plan = guard.compute_relocation_plan(
            {"scripts/newdir/moved.py": {"B602": 2}}, baseline, root
        )
        result = guard.apply_relocation_plan(root, plan)
        after = json.loads((root / BASELINE).read_text(encoding="utf-8"))
        # পুরনো entry সরে, নতুন path-এ চলতি counts (old-এর চেয়ে বেশি নয়)।
        assert "scripts/ops/moved.py" not in after["findings"]
        assert after["findings"]["scripts/newdir/moved.py"] == {"B602": 2}
        # dead entry সরে (shrink-only)।
        assert "scripts/gone.py" not in after["findings"]
        # প্রমাণ-ম্যানিফেস্ট রেকর্ড হয়।
        manifest = after["meta"]["relocations"]
        assert manifest and manifest[0]["from"] == "scripts/ops/moved.py" and manifest[0]["to"] == "scripts/newdir/moved.py"
        assert manifest[0]["rules"] == {"B602": 2}
        # floor-preservation invariant: মোট pair/count কখনো বাড়ে না।
        assert result["new_totals"]["pairs"] <= result["old_totals"]["pairs"], result
        assert result["new_totals"]["findings_in_baseline"] <= result["old_totals"]["findings_in_baseline"], result
        # apply-পরবর্তী baseline বৈধ ম্যানিফেস্ট বহন করে।
        assert guard.validate_relocation_manifest(after, root) == []


def test_reconcile_requires_pinned_scanner() -> None:
    # প্রমাণহীন reconcile নিষিদ্ধ — pinned স্ক্যানার ছাড়া কখনো apply হয় না।
    from unittest.mock import patch

    for version in (None, "unknown", "1.0.0"):
        with tempfile.TemporaryDirectory(prefix="bandit-reconcile-tool-") as td:
            root = _sandbox_repo(Path(td), {})
            with patch.object(guard, "bandit_version", return_value=version):
                code = guard.run_reconcile(root, apply=True, as_json=False)
            assert code == 1, f"version {version} must refuse reconcile"


def test_reconcile_plan_only_never_writes_baseline() -> None:
    from unittest.mock import patch

    with tempfile.TemporaryDirectory(prefix="bandit-reconcile-ro-") as td:
        root = _sandbox_repo(Path(td), {"scripts/ops/moved.py": {"B602": 2}})
        before = (root / BASELINE).read_text(encoding="utf-8")
        with patch.object(guard, "bandit_version", return_value="1.9.4"), patch.object(
            guard, "run_bandit_json", return_value={"results": [{"filename": "scripts/newdir/moved.py", "test_id": "B602"}]}
        ):
            code = guard.run_reconcile(root, apply=False, as_json=False)
        assert code == 0
        assert (root / BASELINE).read_text(encoding="utf-8") == before, "plan-only মোড baseline লেখে না"


def test_reconcile_apply_resolves_relocated_drift_in_sandbox() -> None:
    # বাংলা মন্তব্য (#1598): end-to-end sandbox — মুভ → reconcile-apply → ওই ফাইলের
    # drift আর থাকে না; অন্য ফাইলের আসল drift দৃশ্যমানই থাকে (কখনো suppress নয়)।
    from unittest.mock import patch

    with tempfile.TemporaryDirectory(prefix="bandit-reconcile-e2e-") as td:
        root = _sandbox_repo(Path(td), {"scripts/ops/moved.py": {"B602": 2}})
        (root / "scripts" / "newdir").mkdir(parents=True)
        (root / "scripts" / "newdir" / "moved.py").write_text("x = 1\n", encoding="utf-8")
        with patch.object(guard, "bandit_version", return_value="1.9.4"), patch.object(
            guard, "run_bandit_json", return_value={"results": [{"filename": "scripts/newdir/moved.py", "test_id": "B602"}]}
        ):
            assert guard.run_reconcile(root, apply=True, as_json=False) == 0
            code, drift, _ro, _notes = guard.evaluate(root)
        assert code == 0 and not drift, (code, drift)


# --------------------------------------------------------------------------- #
# stdlib plain runner (no pytest required)                                     #
# --------------------------------------------------------------------------- #

if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in fns:
        try:
            fn()
            print(f"PASS | {fn.__name__}")
        except AssertionError as exc:
            failed += 1
            print(f"FAIL | {fn.__name__}: {exc}")
    print(f"\n{len(fns) - failed}/{len(fns)} tests passed")
    sys.exit(1 if failed else 0)


def test_ambiguous_relocation_without_unique_origin_renders_both_routes(capsys):
    # বাংলা: একাধিক absent source হলে classifier ইচ্ছাকৃতভাবেই reloc_from দেয় না।
    from copy import deepcopy

    row = {"path": "scripts/new/shared.py", "test_id": "B603", "baseline": 0,
           "current": 1, "surface": "scripts", "reloc_class": "reloc_ambiguous"}
    before = deepcopy(row)
    guard.render([row], [dict(row, surface="browser", path="browser/shared.py")], [],
                 ["scan_status=SCAN_FAIL"])
    text = capsys.readouterr().out
    assert "NEW-DRIFT (fail-closed)" in text and "SATELLITE-DRIFT" in text
    assert text.count("reloc_ambiguous") == 2
    assert " from " not in text and "ratchet clean" not in text
    assert row == before


def test_text_cli_ambiguous_origin_preserves_json_failure_verdict(monkeypatch, capsys):
    row = {"path": "scripts/new/shared.py", "test_id": "B603", "baseline": 0,
           "current": 1, "surface": "scripts", "reloc_class": "reloc_ambiguous"}
    monkeypatch.setattr(guard, "evaluate", lambda *a, **k:
                        (guard.EXIT_DRIFT, [row], [], ["scan_status=SCAN_FAIL"]))
    for options in ([], ["--json"]):
        monkeypatch.setattr(sys, "argv", ["bandit_sast_guard.py", "--check", *options])
        assert guard.main() == guard.EXIT_DRIFT
        output = capsys.readouterr()
        assert "SCAN_FAIL" in output.err and "Traceback" not in output.err
        if options:
            parsed = json.loads(output.out)
            assert parsed["new_drift"] == [row] and parsed["scan_status"] == "SCAN_FAIL"
        else:
            assert "reloc_ambiguous" in output.out and "ratchet clean" not in output.out
