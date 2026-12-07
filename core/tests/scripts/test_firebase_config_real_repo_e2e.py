"""Real-repo firebase.template.json end-to-end generator contract.

বাংলা: ``firebase.template.json`` একটি deploy-artifact — গিট-ট্রিতে সবসময় নেই।
এই suite-টি ``core/tests/conftest.py``-এর collection-gate দ্বারা গেট করা:
template থাকলে স্বাভাবিকভাবেই collect+run হয়, না থাকলে collect-ই হয় না
(সৎ অনুপস্থিতি — নতুন skip-marker constitution test_guard-ব্লকড)।

The ACTUAL committed template must satisfy the fail-closed contract of
scripts/deploy/generate_firebase_config.py (see
test_generate_firebase_config.py for the full fail-closed test battery over
hermetic tmp trees).
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = REPO_ROOT / "scripts" / "deploy" / "generate_firebase_config.py"

_spec = importlib.util.spec_from_file_location("generate_firebase_config", SCRIPT_PATH)
gen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gen)

BACKEND_URL = "https://api.example.com"


def test_real_repo_template_passes_end_to_end(monkeypatch, tmp_path):
    """The ACTUAL committed template must satisfy the fail-closed contract."""
    real_template_path = REPO_ROOT / "firebase.template.json"
    real_template = real_template_path.read_text(encoding="utf-8")
    out_dir = tmp_path / "repo"
    out_dir.mkdir()
    (out_dir / "firebase.template.json").write_text(real_template, encoding="utf-8")
    monkeypatch.chdir(out_dir)
    monkeypatch.setenv("BACKEND_URL", BACKEND_URL)
    gen.generate_firebase_config()
    produced = json.loads((out_dir / "firebase.json").read_text(encoding="utf-8"))
    sites = produced["hosting"]
    assert {s["target"] for s in sites} == {"user", "admin"}
    for site in sites:
        # বাংলা: চুক্তি — কেবল SPA fallback; কোনো /api rewrite নেই (অসম্ভব স্তর)।
        srcs = {rw["source"] for rw in site["rewrites"]}
        assert srcs == {"**"}
        assert site["rewrites"][0]["destination"] == "/index.html"

        # বাংলা: সিকিউরিটি হেডার যাচাই — CSP উপস্থিত ও X-XSS-Protection অনুপস্থিত
        headers_by_key = {
            h["key"].lower(): h["value"]
            for h_rule in site.get("headers", [])
            for h in h_rule.get("headers", [])
        }
        assert "content-security-policy" in headers_by_key
        assert "x-xss-protection" not in headers_by_key
