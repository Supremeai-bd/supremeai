"""Tests for scripts.ci.emit_finding — durable warning/hint persistence helper."""
from __future__ import annotations

import importlib

import pytest

EMIT = importlib.import_module("scripts.ci.emit_finding")


def test_emit_warning_persists_and_prints(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("CI_REPORT_DIR", str(tmp_path))
    EMIT.emit_warning("Redis quota monitor could not complete (exit 3)")
    out = capsys.readouterr().out
    assert "::warning::Redis quota monitor could not complete (exit 3)" in out
    assert (tmp_path / "warnings.txt").read_text().strip() == \
        "Redis quota monitor could not complete (exit 3)"


def test_emit_hint_persists_and_prints_notice(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("CI_REPORT_DIR", str(tmp_path))
    EMIT.emit_hint("cloudflare:primary at 80% (4/5 cron triggers used)")
    out = capsys.readouterr().out
    assert "::notice::cloudflare:primary at 80% (4/5 cron triggers used)" in out
    assert (tmp_path / "hints.txt").read_text().strip() == \
        "cloudflare:primary at 80% (4/5 cron triggers used)"


def test_emit_rejects_unknown_level(tmp_path, monkeypatch):
    monkeypatch.setenv("CI_REPORT_DIR", str(tmp_path))
    with pytest.raises(ValueError):
        EMIT.emit("error", "boom")


def test_emit_rejects_empty_message(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("CI_REPORT_DIR", str(tmp_path))
    with pytest.raises(ValueError):
        EMIT.emit_warning("   ")


def test_emit_appends_across_calls(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("CI_REPORT_DIR", str(tmp_path))
    EMIT.emit_hint("first")
    EMIT.emit_hint("second")
    lines = (tmp_path / "hints.txt").read_text().splitlines()
    assert lines == ["first", "second"]


def test_emit_survives_missing_report_dir_permission_gracefully(tmp_path, capsys, monkeypatch):
    # Point at a file (not a dir) so mkdir/open fails; live print must still fire.
    bad = tmp_path / "not-a-dir"
    bad.write_text("x")
    monkeypatch.setenv("CI_REPORT_DIR", str(bad))
    EMIT.emit_warning("visible anyway")  # must not raise
    assert "::warning::visible anyway" in capsys.readouterr().out
