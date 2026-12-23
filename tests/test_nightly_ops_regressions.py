from __future__ import annotations

import sys
from pathlib import Path


from ops.advanced_analysis import ai_memory_integrity_audit
from ops.quality import self_audit_scan
from ops.ops import detect_silent_errors
sys.path.insert(0, str(Path(__file__).resolve().parent / "ci"))  # nightly_ops_support
from nightly_ops_support import nightly_workflow  # noqa: E402 — split nightly workflow loader

ROOT = Path(__file__).resolve().parents[1]


def test_self_audit_honors_python_encoding_and_detects_invalid_syntax(tmp_path):
    (tmp_path / "bom.py").write_bytes(b"\xef\xbb\xbfvalue = 1\n")
    (tmp_path / "latin.py").write_bytes(b"# coding: latin-1\nname = '\xe9'\n")
    (tmp_path / "broken.py").write_text("def broken(:\n", encoding="utf-8")
    result = self_audit_scan.scan_python(tmp_path)
    assert len(result["syntax_errors"]) == 1
    assert result["syntax_errors"][0].startswith("broken.py:")


def test_silent_error_scanner_honors_bom_and_detects_real_syntax(tmp_path):
    bom = tmp_path / "bom.py"
    bom.write_bytes(b"\xef\xbb\xbfvalue = 1\n")
    assert detect_silent_errors.scan_python_file(str(bom), True) == []
    broken = tmp_path / "broken.py"
    broken.write_text("def broken(:\n", encoding="utf-8")
    findings = detect_silent_errors.scan_python_file(str(broken), True)
    assert any(item["type"] == "syntax-error" for item in findings)


def test_self_audit_reports_invalid_source_encoding(tmp_path):
    (tmp_path / "bad.py").write_bytes(b"# coding: imaginary-codec\nvalue=1\n")
    assert len(self_audit_scan.scan_python(tmp_path)["syntax_errors"]) == 1


def test_memory_integrity_checks_actual_core_service(monkeypatch, tmp_path):
    assert ai_memory_integrity_audit.BACKEND_ROOT == ROOT / "apps" / "core"
    assert ai_memory_integrity_audit.audit_memory_service_implementation() == []
    monkeypatch.setattr(ai_memory_integrity_audit, "BACKEND_ROOT", tmp_path)
    assert "Missing memory service" in ai_memory_integrity_audit.audit_memory_service_implementation()[0]


def test_local_composite_actions_have_checkout_first():
    workflow = nightly_workflow()
    # বাংলা: local action লোড হওয়ার আগেই checkout লাগে; তার নিজের step আগে চলে না।
    for job_name, job in workflow["jobs"].items():
        checked_out = False
        for step in job.get("steps", []):
            uses = step.get("uses", "")
            if uses.startswith("actions/checkout@"):
                checked_out = True
            if uses.startswith("./"):
                assert checked_out, f"{job_name}: local action {uses} before checkout"


def test_nightly_load_and_security_checks_do_not_claim_unrun_scans():
    workflow = nightly_workflow()
    jobs = workflow['jobs']
    locust = jobs['load-locust']['steps']
    require = next(step['run'] for step in locust if step.get('id') == 'target')
    assert 'exit 1' in require and 'skip=true' not in require
    garak = '\n'.join(step.get('run', '') for step in jobs['garak-redteam']['steps'])
    assert 'live red-team scan NOT RUN' in garak
    dast = jobs['dast-zap']['steps'] if 'dast-zap' in jobs else next(j['steps'] for j in jobs.values() if any('zaproxy/action-api-scan@' in s.get('uses', '') for s in j.get('steps', [])))
    # বাংলা (#2080 Phase 3): হাতে-রাখা `core/API-swagger.yaml` (৩২৭ op, ৪০ ডেড
    # পাথ) বাদ। এখন **উৎপন্ন** দুই স্পেক — gateway আর core — দুটোই স্ক্যান হয়,
    # কারণ রুট দুই পোর্টে ভাগ করা আর এক স্পেকে মিলালে "কোনটা কোথায়" হারায়।
    api_scans = [s['with'] for s in dast if 'zaproxy/action-api-scan@' in s.get('uses', '')]
    assert [scan['target'] for scan in api_scans] == ['apps/gateway/openapi.json', 'apps/core/openapi.json'], api_scans
    for scan in api_scans:
        assert scan['cmd_options'] == '-O ${{ env.ZAP_TARGET }}'
        assert scan['fail_action'] is True


def test_nightly_points_to_current_suites_and_registry():
    workflow = nightly_workflow()
    jobs = workflow['jobs']
    chaos = next(s for s in jobs['chaos-suite']['steps'] if s.get('name') == 'Run chaos-marked tests')
    assert chaos['working-directory'] == './apps/core'
    assert 'pytest tests/chaos' in chaos['run']
    assert (ROOT / 'apps/core/tests/chaos').is_dir()
    assert 'guard_inventory.py --check' in jobs['run-guards-registry-check']['steps'][-1]['run']
    assert 'exit 1' in next(s['run'] for s in jobs['browser-e2e']['steps'] if s.get('name') == 'Require real-browser test suite')


def test_browser_e2e_targets_existing_suite():
    """বাংলা: browser-e2e job যে suite চালায় সেটি repo-তে আসলেই থাকতে হবে
    (core/tests/browser → browser/tests স্থানান্তরের পরে প্রতি রাতে লাল ছিল)।"""
    workflow = nightly_workflow()
    steps = workflow['jobs']['browser-e2e']['steps']
    require = next(s['run'] for s in steps if s.get('name') == 'Require real-browser test suite')
    run = next(s for s in steps if s.get('name') == 'Run real-browser e2e suite')
    assert 'browser/tests' in require or 'apps/browser/tests' in require
    assert run['working-directory'] == './apps/browser'
    assert 'pytest tests -m e2e' in run['run']
    assert '/apps/core' in run['env']['PYTHONPATH']
    suite = ROOT / 'apps' / 'browser' / 'tests'
    assert suite.is_dir()
    assert any('pytest.mark.e2e' in f.read_text(encoding='utf-8') for f in suite.glob('test_*.py'))


def test_mission_harness_rejects_partial_xml_on_infrastructure_error(monkeypatch, tmp_path):
    from ops.ci import mission_passk
    import pytest

    monkeypatch.setattr(mission_passk, 'CORE_DIR', tmp_path)
    (tmp_path / 'mission_junit_1.xml').write_text('<testsuite tests="1"/>')

    class FakeProcess:
        returncode = 2
        def communicate(self, timeout):
            assert not (tmp_path / 'mission_junit_1.xml').exists()
            (tmp_path / 'mission_junit_1.xml').write_text('<testsuite tests="1"/>')
            return ('collection failed', '')

    monkeypatch.setattr(mission_passk.subprocess, 'Popen', lambda *args, **kwargs: FakeProcess())
    with pytest.raises(SystemExit) as exc:
        mission_passk.run_mission_suite(1)
    assert exc.value.code == 2
    assert not (tmp_path / 'mission_junit_1.xml').exists()
    assert mission_passk.MISSION_DIR == 'tests/missions'


def test_mission_gate_counts_same_tests_passing_every_run(monkeypatch, tmp_path):
    import json
    import sys
    from ops.ci import mission_passk

    all_ids = frozenset({('module', 'a'), ('module', 'b')})
    outcomes = iter([
        (1, 2, all_ids, frozenset({('module', 'a')})),
        (1, 2, all_ids, frozenset({('module', 'b')})),
    ])
    monkeypatch.setattr(mission_passk, 'run_mission_suite', lambda _: next(outcomes))
    monkeypatch.setattr(mission_passk, 'REPORT_DIR', tmp_path)
    monkeypatch.setattr(sys, 'argv', ['mission_passk', '--k', '2', '--min-pass-hat-k', '0.1'])
    assert mission_passk.main() == 1
    report = json.loads((tmp_path / 'mission_passk.json').read_text())
    assert report['successes_all_runs'] == 0
    assert report['pass_hat_k'] == 0


def test_mission_gate_rejects_changed_test_identity(monkeypatch, tmp_path):
    import sys
    import pytest
    from ops.ci import mission_passk
    first = frozenset({('module', 'a')})
    second = frozenset({('module', 'b')})
    outcomes = iter([(1, 1, first, first), (1, 1, second, second)])
    monkeypatch.setattr(mission_passk, 'run_mission_suite', lambda _: next(outcomes))
    monkeypatch.setattr(mission_passk, 'REPORT_DIR', tmp_path)
    (tmp_path / 'mission_passk.json').write_text('stale')
    monkeypatch.setattr(sys, 'argv', ['mission_passk', '--k', '2'])
    with pytest.raises(SystemExit) as exc:
        mission_passk.main()
    assert exc.value.code == 2
    assert not (tmp_path / 'mission_passk.json').exists()


def test_zap_is_disabled_until_authorized_staging_exists():
    workflow = nightly_workflow()
    dast = workflow['jobs']['dast']
    # Applies to both scheduled runs and manual dispatch, including run_all.
    assert dast['if'] is False
    assert dast['env']['ZAP_TARGET'] == '${{ vars.STAGING_BASE_URL }}'
    assert any(s.get('name') == 'Require scan target' and 'exit 1' in s['run'] for s in dast['steps'])
    assert any(s.get('name') == 'Validate authorized staging target syntax' for s in dast['steps'])


# ── #2070: baseline dead-entry prune (shrink-only ratchet) ────────────────────

def test_prune_baseline_drops_only_non_reproducing_entries(tmp_path):
    """বাংলা: শুধু যে entry আর reproduce করে না সরে — live key টিকে থাকে, count মিলে যায়।"""
    import json
    bl = tmp_path / "bl.json"
    bl.write_text(json.dumps({"generated_at": "2026-01-01T00:00:00+00:00", "findings": [
        {"file": "live.py", "line": 3, "type": "except-pass", "severity": "low"},
        {"file": "deleted/old.py", "line": 9, "type": "except-pass", "severity": "medium"},
        {"file": "live.py", "line": 99, "type": "except-pass", "severity": "low"},
    ]}), encoding="utf-8")
    kept, dropped = detect_silent_errors.prune_baseline(str(bl), {"live.py:3:except-pass"})
    assert (kept, dropped) == (1, 2)
    data = json.loads(bl.read_text(encoding="utf-8"))
    assert [f["file"] for f in data["findings"]] == ["live.py"]
    assert data["generated_at"], "snapshot অবশ্যই কার্যকর থাকবে"
    assert detect_silent_errors.load_baseline(str(bl)) == {"live.py:3:except-pass"}


def test_save_baseline_one_finding_per_line_roundtrip(tmp_path):
    """বাংলা (#2070): এক finding = এক লাইন; load একই key ফেরত দেয় (format-agnostic loader)."""
    import json
    p = tmp_path / "bl.json"
    findings = [{"file": f"f{i}.py", "line": i, "type": "except-pass", "severity": "low"}
                for i in range(5)]
    detect_silent_errors.save_baseline(str(p), findings)
    text = p.read_text(encoding="utf-8")
    # ৫ finding + wrapper: indent=২ ফরম্যাট হলে ~৩২ লাইন, এক-লাইনে ~৯
    assert len(text.splitlines()) < 15
    assert text.count('"file"') == 5
    keys = detect_silent_errors.load_baseline(str(p))
    assert keys == {f"f{i}.py:{i}:except-pass" for i in range(5)}
    assert json.loads(text)["findings"][0]["severity"] == "low"
