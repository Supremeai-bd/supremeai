"""colab_runner marker-mode — fast-path সাফল্য = আসল report (masked exit-1 পাঠ)।

Workflow-এর Colab compare fast-path (#17–#19) প্রতি run-এ exit 1 দিয়ে চাপা
পড়ছিল (continue-on-error) আর CPU fallback আসল কাজ করছিল। Marker-mode
নিশ্চিত করে: exit 0 মানেই Colab stdout-এ ``REPORT_JSON:``-পরবর্তী বৈধ JSON
আছে; না থাকলে সৎ exit 1 + কারণ log-এ।
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "colab_runner", _REPO_ROOT / "ops" / "compute" / "colab_runner.py"
)
runner = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runner)


def test_extract_marker_payload_from_stdout():
    output = {"stdout": "pip done\nREPORT_JSON: {\"cases_n\": 25, \"models\": {}}\n", "executionError": None}
    payload = runner.extract_marker_payload(output, "REPORT_JSON:")
    assert payload is not None
    assert json.loads(payload) == {"cases_n": 25, "models": {}}


def test_extract_marker_payload_missing_or_invalid_returns_none():
    assert runner.extract_marker_payload({"stdout": "no marker here"}, "REPORT_JSON:") is None
    assert runner.extract_marker_payload({"stdout": "REPORT_JSON: not-json"}, "REPORT_JSON:") is None
    assert runner.extract_marker_payload(None, "REPORT_JSON:") is None


def test_execution_error_tail_surfaces_traceback():
    output = {"executionError": {"name": "ValueError", "value": "boom", "traceback": "line1\nline2 boom"}}
    assert "boom" in runner._execution_error_tail(output)
    assert runner._execution_error_tail({"stdout": "ok"}) == ""


def _fake_result(monkeypatch, output):
    def _run(code, spec_key="t4", fallback_cpu=True, exec_timeout=600):
        assert exec_timeout == 1800  # workflow-এর বর্ধিত timeout পৌঁছেছে
        return {"ok": True, "spec_requested": spec_key, "runtime": "runtimes/test", "output": output}

    monkeypatch.setattr(runner, "run_on_colab", _run)


def test_main_marker_mode_writes_real_report(monkeypatch, tmp_path):
    _fake_result(monkeypatch, {"stdout": 'noise\nREPORT_JSON: {"cases_n": 25}\n', "executionError": None})
    out = tmp_path / "stage2_compare_report.json"
    rc = runner.main([
        "--code", "pass", "--out", str(out), "--out-marker", "REPORT_JSON:", "--timeout", "1800",
    ])
    assert rc == 0
    assert json.loads(out.read_text(encoding="utf-8")) == {"cases_n": 25}


def test_main_marker_mode_missing_marker_fails_honestly(monkeypatch, tmp_path, capsys):
    _fake_result(monkeypatch, {"stdout": "pip failed badly", "executionError": None})
    out = tmp_path / "stage2_compare_report.json"
    rc = runner.main([
        "--code", "pass", "--out", str(out), "--out-marker", "REPORT_JSON:", "--timeout", "1800",
    ])
    assert rc == 1
    assert not out.exists()
    captured = capsys.readouterr()
    # stdout-এর লেজ stderr-এ (আসল কারণ) + Actions annotation stdout-এ (API দৃশ্যমান)।
    assert "pip failed badly" in captured.err
    assert "::error title=Colab compare fast path failed::" in captured.out
    assert "pip failed badly" in captured.out


def test_main_marker_mode_execution_error_fails_honestly(monkeypatch, tmp_path, capsys):
    _fake_result(monkeypatch, {
        "stdout": "",
        "executionError": {"name": "ModuleNotFoundError", "value": "No module named 'peft'", "traceback": "tb peft"},
    })
    out = tmp_path / "stage2_compare_report.json"
    rc = runner.main([
        "--code", "pass", "--out", str(out), "--out-marker", "REPORT_JSON:", "--timeout", "1800",
    ])
    assert rc == 1
    assert not out.exists()
    assert "peft" in capsys.readouterr().out


def test_stdout_tail_prefers_cell_stdout():
    output = {"stdout": "x" * 5000, "text": "short"}
    tail = runner._stdout_tail(output, limit=100)
    assert tail == "x" * 100
    assert runner._stdout_tail(None) == ""


def test_main_envelope_mode_unchanged_without_marker(monkeypatch, tmp_path):
    def _run(code, spec_key="t4", fallback_cpu=True, exec_timeout=600):
        return {"ok": True, "spec_requested": spec_key, "runtime": "runtimes/test", "output": {"stdout": "python: 3.13.18\n"}}

    monkeypatch.setattr(runner, "run_on_colab", _run)
    out = tmp_path / "colab_run_report.json"
    rc = runner.main(["--code", "pass", "--out", str(out)])
    assert rc == 0
    envelope = json.loads(out.read_text(encoding="utf-8"))
    assert envelope["ok"] is True
    assert envelope["output"]["stdout"].startswith("python:")


@pytest.mark.parametrize("spec", ["t4", "cpu", "v5e1"])
def test_spec_map_covers_workflow_specs(spec):
    assert spec in runner.SPEC_MAP
