# বাংলা মন্তব্য: advisory_fast_preflight.py (Task 9 Phase 6, issue #1872) —
# নির্বাচন ও advisory-চুক্তির hermetic টেস্ট। সবসময় exit 0 (advisory)।

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "ops" / "ci" / "advisory_fast_preflight.py"


def _load():
    name = "advisory_preflight_under_test"
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


pf = _load()


def test_select_maps_core_changes_to_core_tests():
    """Given core/ পরিবর্তন
    When নির্বাচন হয়
    Then core/tests tree থেকে import-মিলে টেস্ট আসে; অসম্পর্কিত টেস্ট আসে না।"""
    selected = pf.select_impacted_tests({"apps/core/health_check.py"}, repo_root=ROOT)
    assert all(t.startswith(("apps/core/tests/", "tests/", "apps/gateway/tests/")) for t in selected)


def test_select_ignores_test_files_as_changed_sources():
    """Given শুধু test ফাইল পরিবর্তিত
    When নির্বাচন হয়
    Then production মডিউল নেই — ইমপ্যাক্ট সেট শূন্য/সর্বনিম্ন (কোনো crash নয়)।"""
    selected = pf.select_impacted_tests({"tests/ci/test_x.py"}, repo_root=ROOT)
    assert isinstance(selected, list)


def test_main_is_advisory_zero_even_with_failures(monkeypatch, tmp_path):
    """Given নির্বাচিত টেস্ট ফেইল করে (stub pytest rc=1)
    When preflight চলে
    Then exit 0 (advisory) এবং measurement রিপোর্ট লেখা হয়।"""
    import textwrap

    stub = tmp_path / "fake_pytest.py"
    stub.write_text(textwrap.dedent("import sys\nsys.exit(1)\n"), encoding="utf-8")
    report = tmp_path / "rep.json"
    rc = pf.main([
        "--changed-since", "HEAD",
        "--budget", "25",
        "--write-report", str(report),
        "--pytest-cmd", f"{sys.executable} {stub}",
    ])
    assert rc == 0
    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["budget_s"] == 25
    assert data["note"].startswith("advisory only")
    assert "outcome" in data


def test_missing_base_in_shallow_checkout_is_a_notice_not_an_error(monkeypatch, capsys):
    """বাংলা: nightly-র depth-1 checkout-এ `HEAD~1` নেই — আগে `::error::git diff failed` (মিথ্যা লাল annotation)।"""
    calls = []

    def fake_git(*argv):
        calls.append(argv[0])
        return False  # বাংলা: ref নেই, deepen-ও ব্যর্থ
    monkeypatch.setattr(pf, "_git", fake_git)
    assert pf.main(["--changed-since", "HEAD~1"]) == 0
    out = capsys.readouterr().out
    assert "::error::" not in out and "::notice::" in out
    assert calls == ["rev-parse", "fetch"]


def test_shallow_checkout_is_deepened_once_then_the_ref_resolves(monkeypatch):
    answers = iter([False, True, True])
    monkeypatch.setattr(pf, "_git", lambda *argv: next(answers))
    assert pf._ensure_ref("HEAD~1") is True
