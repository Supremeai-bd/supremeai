from pathlib import Path

from change_impact_detector import analyze, is_protected, resolve_local_import


def test_protected_paths_require_review():
    assert is_protected(".github/workflows/pr.yml")  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert is_protected("infrastructure/main.tf")  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert not is_protected("frontend/src/app.tsx")  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)


def test_missing_local_import_is_blocking(tmp_path: Path):
    source = tmp_path / "app.py"
    source.write_text("from .missing import value\n", encoding="utf-8")
    report = analyze(tmp_path, ["app.py"])
    assert report["status"] == "blocked"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert report["findings"][0]["category"] == "broken_import"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)


def test_existing_local_import_is_resolved(tmp_path: Path):
    source = tmp_path / "app.py"
    dependency = tmp_path / "helper.py"
    source.write_text("from .helper import value\n", encoding="utf-8")
    dependency.write_text("value = 1\n", encoding="utf-8")
    assert resolve_local_import(source, ".helper", tmp_path) == dependency  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert analyze(tmp_path, ["app.py"])["findings"] == []  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)


def test_package_change_without_lockfile_requires_review(tmp_path: Path):
    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    report = analyze(tmp_path, ["package.json"])
    assert report["status"] == "review"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert report["risk"] == "medium"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert report["risk_score"] == 3  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert report["findings"][0]["category"] == "lockfile_drift"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)


def test_multiple_high_risk_findings_become_critical(tmp_path: Path):
    source = tmp_path / "app.py"
    source.write_text("from .missing import value\n", encoding="utf-8")
    report = analyze(tmp_path, ["app.py", ".github/workflows/pr.yml"])
    assert report["status"] == "blocked"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert report["risk"] == "critical"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert report["risk_score"] >= 10  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert len(report["risk_reasons"]) == 2  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
