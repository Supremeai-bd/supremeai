"""Tests for scripts.ci.generate_audit_summary — organized errors/warnings/hints."""
from __future__ import annotations

import importlib
from pathlib import Path

import pytest

SUM = importlib.import_module("scripts.ci.generate_audit_summary")


def _write(report_dir: Path, name: str, lines):
    (report_dir / name).write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_hints_section_shown_when_only_hints_present(tmp_path, monkeypatch):
    report_dir = tmp_path / "ci-reports"
    report_dir.mkdir()
    _write(report_dir, "summary.txt", ["PASS: a", "PASS: b"])
    _write(report_dir, "hints.txt", ["cloudflare:primary at 80%", "Node.js 20 deprecated"])
    monkeypatch.chdir(tmp_path)

    captured = {}
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))
    SUM.generate_summary()
    text = (tmp_path / "summary.md").read_text()

    assert "💡 Status: **PASSED WITH HINTS**" in text
    assert "| 💡 Hints | 2 |" in text
    assert "### 💡 Hints (advisory — safe, actionable)" in text
    assert "cloudflare:primary at 80%" in text


def test_errors_warnings_hints_all_organized(tmp_path, monkeypatch):
    report_dir = tmp_path / "ci-reports"
    report_dir.mkdir()
    _write(report_dir, "errors.txt", ["boom"])
    _write(report_dir, "warnings.txt", ["careful"])
    _write(report_dir, "hints.txt", ["fyi"])
    monkeypatch.chdir(tmp_path)

    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))
    SUM.generate_summary()
    text = (tmp_path / "summary.md").read_text()

    assert "### ❌ Status: **FAILED**" in text
    assert "| ❌ Errors | 1 |" in text
    assert "| ⚠️ Warnings | 1 |" in text
    assert "| 💡 Hints | 1 |" in text
    assert "### ❌ Critical Errors" in text
    assert "### ⚠️ Warnings" in text
    assert "### 💡 Hints (advisory — safe, actionable)" in text


def test_missing_hints_file_is_safe(tmp_path, monkeypatch):
    report_dir = tmp_path / "ci-reports"
    report_dir.mkdir()
    _write(report_dir, "summary.txt", ["PASS: a"])
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))

    SUM.generate_summary()
    text = (tmp_path / "summary.md").read_text()
    assert "💡 Hints | 0 |" in text
    assert "PASSED**" in text


def test_empty_run_is_not_assessed_never_passed(tmp_path, monkeypatch):
    """#2443: an empty run with zero executed checks must never report PASSED."""
    (tmp_path / "ci-reports").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))

    SUM.generate_summary()
    text = (tmp_path / "summary.md").read_text(encoding="utf-8")
    assert "NOT ASSESSED" in text
    assert "PASSED**" not in text


def test_partial_run_with_not_assessed_is_never_passed(tmp_path, monkeypatch):
    """#2443: partial runs with unassessed/auth-gated checks must report PARTIAL."""
    report_dir = tmp_path / "ci-reports"
    report_dir.mkdir()
    _write(report_dir, "summary.txt", ["PASS: bandit"])
    _write(report_dir, "not_assessed.txt", ["hollow_read_guard: AUTH_GATED"])
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))

    SUM.generate_summary()
    text = (tmp_path / "summary.md").read_text(encoding="utf-8")
    assert "PARTIAL" in text
    assert "PASSED**" not in text


def test_classify_assessment_status_matrix():
    """#2443: failed, partial, not_assessed, and complete remain strictly distinct."""
    assert SUM.classify_assessment_status(passed=[], errors=["e"], warnings=[], hints=[], not_assessed=["n"])[0] == "failed"
    assert SUM.classify_assessment_status(passed=[], errors=[], warnings=[], hints=[], not_assessed=["n"])[0] == "not_assessed"
    assert SUM.classify_assessment_status(passed=["p"], errors=[], warnings=[], hints=[], not_assessed=["n"])[0] == "partial"
    assert SUM.classify_assessment_status(passed=["p"], errors=[], warnings=[], hints=[], not_assessed=[])[0] == "complete"
