"""Audit-2026-12-27 suggestion guards: direct-LLM surface, bundle budget,
provider key health, Bangla WER, pre-commit leak scan."""

from __future__ import annotations

import io
import json
from pathlib import Path

from ops.ci import bangla_wer, check_bundle_budget, direct_llm_surface_guard, precommit_secret_scan, provider_key_health


def _write(root: Path, rel: str, text: str) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def test_direct_surface_guard_detects_new_file(tmp_path):
    _write(tmp_path, "src/server/newDirectCall.ts", "import { GoogleGenerativeAI } from '@google/genai';")
    assert "src/server/newDirectCall.ts" in direct_llm_surface_guard.scan(tmp_path)
    assert direct_llm_surface_guard.main(["--root", str(tmp_path)]) == 1


def test_direct_surface_guard_clean_on_baseline(tmp_path):
    rel = sorted(direct_llm_surface_guard.BASELINE)[0]
    _write(tmp_path, rel, "const client = new GoogleGenerativeAI(key);")
    assert direct_llm_surface_guard.main(["--root", str(tmp_path)]) == 0


def test_bundle_budget_pass_over_and_missing(tmp_path):
    dist = tmp_path / "dist"
    _write(dist, "assets/app.js", "x" * 100)
    budget = tmp_path / "budget.json"
    budget.write_text(json.dumps({"max_js_bytes": 1000, "max_total_bytes": 5000}), encoding="utf-8")
    assert check_bundle_budget.main(["--dist", str(dist), "--budget", str(budget)]) == 0
    budget.write_text(json.dumps({"max_js_bytes": 10, "max_total_bytes": 5000}), encoding="utf-8")
    assert check_bundle_budget.main(["--dist", str(dist), "--budget", str(budget)]) == 1
    assert check_bundle_budget.main(["--dist", str(tmp_path / "nope"), "--budget", str(budget)]) == 2


def test_provider_key_health_classification_with_fake_fetch():
    codes = {"https://openrouter.ai/api/v1/models": (200, ""),
             "https://generativelanguage.googleapis.com/v1beta/models": (401, "bad key"),
             "https://api.cohere.com/v1/models": (429, "")}

    def fake_fetch(url):
        return codes[url]

    env = {"OPENROUTER_API_KEY": "x", "GEMINI_API_KEY": "y", "COHERE_API_KEY": "z",
           "KILO_API_KEY": "k"}
    report = provider_key_health.probe_envs(
        ["OPENROUTER_API_KEY", "GEMINI_API_KEY", "COHERE_API_KEY", "KILO_API_KEY", "MISTRAL_API_KEY"],
        env, fake_fetch)
    assert report == {"OPENROUTER_API_KEY": "valid", "GEMINI_API_KEY": "auth_fail",
                      "COHERE_API_KEY": "quota", "KILO_API_KEY": "present_unprobed",
                      "MISTRAL_API_KEY": "missing"}
    assert provider_key_health.classify(403, "CONSUMER_SUSPENDED project") == "suspended"


def test_bangla_wer_basic_cases():
    assert bangla_wer.wer("ajke brishti hobe", "ajke brishti hobe") == 0.0
    assert bangla_wer.wer("ajke brishti hobe kalke", "ajke brishti hobe") == 0.25
    assert bangla_wer.wer("আজ বৃষ্টি হবে", "") == 1.0
    assert bangla_wer.wer("", "") == 0.0


def test_precommit_scan_flags_leak_without_leaking_value(monkeypatch, capsys):
    fake_token = "ghp_" + "A" * 24
    diff = f"+++ b/src/x.py\n+const k = '{fake_token}'\n"
    monkeypatch.setattr("sys.stdin", io.StringIO(diff))
    assert precommit_secret_scan.main(["--stdin"]) == 1
    err = capsys.readouterr().err
    assert "github_token" in err and fake_token not in err  # মান কখনো print হয় না


def test_precommit_scan_clean_diff_passes(monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("+++ b/src/x.py\n+const x = 1\n"))
    assert precommit_secret_scan.main(["--stdin"]) == 0
