"""tests/ci/test_actions_quota_check.py — public-repo N/A চুক্তি (#1502 ফিক্স ৪)।

repo public হলে org-billing minutes মিটার অপ্রযোজ্য — guard N/A verdict + exit 0;
private হলে বিদ্যমান billing পথ অপরিবর্তিত; token না থাকলে fail-closed।
"""

from __future__ import annotations

import importlib.util
import json
import sys
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "ops" / "actions_quota_check.py"


def _load():
    spec = importlib.util.spec_from_file_location("actions_quota_check_1502", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("actions_quota_check_1502", m)
    spec.loader.exec_module(m)
    return m


@pytest.fixture
def m(monkeypatch):
    mod = _load()
    monkeypatch.setenv("GH_TOKEN", "fake-token")
    monkeypatch.setattr(sys, "argv", [str(SCRIPT)])  # argparse pytest-argv না পড়ে
    return mod


class _FakeResp:
    """context-manager প্রোটোকল টাইপ-স্তরে দরকার — SimpleNamespace যথেষ্ট নয়।"""

    def __init__(self, body: dict):
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return json.dumps(self._body).encode()


def _fake_urlopen(monkeypatch, routes):
    """URL-ভিত্তিক fake urlopen (module-নেমস্পেসে); handler exception উঠলে সেটাই propagate।"""
    calls = []

    def fake_urlopen(req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        calls.append(url)
        handler = routes.get("match")
        body = handler(url) if handler else {}
        if isinstance(body, Exception):
            raise body
        return _FakeResp(body)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    return calls


def test_public_repo_reports_na_and_exits_zero(m, monkeypatch):
    calls = _fake_urlopen(
        monkeypatch, {"match": lambda url: {"private": False} if "/repos/" in url else {}}
    )
    rc = m.main()
    assert rc == 0
    assert any("/repos/" in c for c in calls)  # visibility যাচাই হয়েছে
    assert not any("billing/usage" in c for c in calls)  # billing আদৌ ডাকা হয়নি


def test_private_repo_keeps_billing_path(m, monkeypatch, capsys):
    usage = {"usageItems": [{"product": "actions", "unitType": "Minutes", "quantity": 1900.0}]}
    calls = _fake_urlopen(
        monkeypatch,
        {"match": lambda url: ({"private": True} if "/repos/" in url else usage)},
    )
    rc = m.main()
    assert rc == 1  # 1900/2000 = 95% ≥ 80% → alert, fail-closed
    out = json.loads(capsys.readouterr().out)
    assert out["minutes_used"] == 1900.0 and out["alert"] is True
    assert any("billing/usage" in c for c in calls)


def test_missing_token_fail_closed(monkeypatch, capsys):
    mod = _load()
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT)])
    assert mod.main() == 1
    assert "fail-closed" in capsys.readouterr().err


def test_visibility_check_failure_falls_back_to_billing(m, monkeypatch):
    """visibility API ব্যর্থ → None → পুরনো billing পথ চলে (আচরণ-আটকানো নয়)।"""
    calls = _fake_urlopen(
        monkeypatch,
        {
            "match": lambda url: (
                RuntimeError("visibility endpoint down") if "/repos/" in url
                else {"usageItems": [{"product": "actions", "unitType": "Minutes", "quantity": 100.0}]}
            )
        },
    )
    rc = m.main()
    assert rc == 0  # 100/2000 = 5% — alert নয়
    assert any("billing/usage" in c for c in calls)
