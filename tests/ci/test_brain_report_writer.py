#!/usr/bin/env python3
"""tests/ci/test_brain_report_writer.py — brain রিপোর্ট-রাইটারের সৎ skip-চুক্তি।

বাংলা: brain_report_writer.py পাইপলাইন-আর্টিফ্যাক্ট JSON থেকে Supabase টেবিলে সেভ
করে; ক্রেডেনশিয়াল না থাকলে নীরবে skip (advisory)। এই টেস্ট পিন করে: (১) ক্রেডেনশিয়াল
ছাড়া _post_row সৎভাবে False ফেরায় (নেটওয়ার্ক স্পর্শ করে না), (২) main-এর compare/colab
রাউ-ম্যাপিং আকৃতি সঠিক, (৩) ইনপুট না থাকলে বিনা-ক্ষতিতে exit 0।
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "ops" / "ci" / "brain_report_writer.py"


def _load():
    spec = importlib.util.spec_from_file_location("brain_report_writer", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_post_row_honest_skip_without_credentials(monkeypatch):
    # বাংলা: কোনো URL/KEY নেই → False + স্কিপ-বার্তা; কোনো নেটওয়ার্ক কল হয় না
    mod = _load()
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    monkeypatch.delenv("BRAIN_REPORT_WRITER_KEY", raising=False)
    called = {"n": 0}

    def _fail_request(*a, **k):  # pragma: no cover — কখনই ডাকা উচিত নয়
        called["n"] += 1
        raise AssertionError("network touched in credential-less skip path")

    monkeypatch.setattr(mod.urllib.request, "Request", _fail_request)
    assert mod._post_row("stage2_compare_reports", {"run_id": "x"}) is False
    assert called["n"] == 0


def test_main_input_missing_exits_zero(tmp_path):
    # বাংলা: ইনপুট ফাইল নেই → সৎ বার্তা + exit 0 (পাইপলাইন-আর্টিফ্যাক্ট অক্ষত থাকে)
    r = subprocess.run(
        [sys.executable, str(SCRIPT), "--kind", "compare", "--input", str(tmp_path / "nope.json")],
        capture_output=True, text=True, timeout=60,
    )
    assert r.returncode == 0
    assert "input missing" in r.stdout


def test_main_compare_row_shape(monkeypatch, tmp_path, capsys):
    # বাংলা: compare JSON → stage2_compare_reports রাউ; _post_row মক করে আকৃতি যাচাই
    mod = _load()
    inp = tmp_path / "cmp.json"
    inp.write_text(json.dumps({"cases_n": 109, "models": {"m1": 1.0}}), encoding="utf-8")
    seen = {}

    def fake_post(table, row):
        seen["table"] = table
        seen["row"] = row
        return True

    monkeypatch.setattr(mod, "_post_row", fake_post)
    rc = mod.main(["--kind", "compare", "--input", str(inp), "--run-id", "r9", "--commit-sha", "s42"])
    assert rc == 0
    assert seen["table"] == "stage2_compare_reports"
    assert seen["row"] == {"run_id": "r9", "commit_sha": "s42", "runner_target": "colab-t4",
                           "cases_n": 109, "models": {"m1": 1.0}}


def test_main_colab_row_shape(monkeypatch, tmp_path):
    mod = _load()
    inp = tmp_path / "colab.json"
    inp.write_text(json.dumps({"ok": True, "runtime": "colab-t4", "spec_requested": "t4",
                                "output": {"seed": 7}}), encoding="utf-8")
    seen = {}

    def fake_post(table, row):
        seen["table"] = table
        seen["row"] = row
        return True

    monkeypatch.setattr(mod, "_post_row", fake_post)
    rc = mod.main(["--kind", "colab", "--input", str(inp), "--run-id", "r1", "--mode", "full"])
    assert rc == 0
    assert seen["table"] == "brain_training_runs"
    row = seen["row"]
    assert row["ok"] is True and row["colab_mode"] == "full"
    assert row["spec_requested"] == "t4" and row["payload"] == {"seed": 7}


def test_post_row_prefers_scoped_writer_key_over_service_role(monkeypatch):
    # বাংলা (2027-01-01): মন্তব্যের নীতি অনুযায়ী insert-only writer key-ই অগ্রাধিকার —
    # stale org-level SUPABASE_SERVICE_ROLE_KEY থাকলেও তাকে ব্যবহার করা যাবে না
    # (public run #53013218753: 401 → compare report হারানো)।
    mod = _load()
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co/")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "stale-service-role")
    monkeypatch.setenv("BRAIN_REPORT_WRITER_KEY", "scoped-writer")
    seen = {}

    class _Resp:
        status = 201

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_urlopen(req, timeout=0):
        seen["apikey"] = req.get_header("Apikey")  # urllib header-name capitalize করে রাখে
        seen["auth"] = req.get_header("Authorization")
        return _Resp()

    monkeypatch.setattr(mod.urllib.request, "urlopen", fake_urlopen)
    assert mod._post_row("stage2_compare_reports", {"run_id": "x"}) is True
    assert seen["apikey"] == "scoped-writer"
    assert seen["auth"] == "Bearer scoped-writer"


def test_post_row_falls_back_to_service_role_without_writer_key(monkeypatch):
    mod = _load()
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co/")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "core-service-role")
    monkeypatch.delenv("BRAIN_REPORT_WRITER_KEY", raising=False)
    seen = {}

    class _Resp:
        status = 201

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_urlopen(req, timeout=0):
        seen["apikey"] = req.get_header("Apikey")
        return _Resp()

    monkeypatch.setattr(mod.urllib.request, "urlopen", fake_urlopen)
    assert mod._post_row("brain_training_runs", {"run_id": "x"}) is True
    assert seen["apikey"] == "core-service-role"
