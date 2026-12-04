"""#1595 follow-up — the three credential probes must agree on what "invalid" means.

`infrastructure/mcp-control-plane/src/lib/key_probe.ts` (Tower `infisical.verify_keys`),
`.github/scripts/platform_agent_check.py` (nightly platform sweep) and
`scripts/ops/daily_key_verifier.py` (nightly user-key sweep) each classify HTTP
statuses on their own. They drifted: the user-key sweep treated 403 as invalid and
flipped valid user keys to `invalid` on CI-egress WAF blocks (CF-1010, #2625).

Contract pinned here: only an explicit auth rejection is "invalid" (401; gemini also
400 API_KEY_INVALID); 403 is never "invalid"; a gemini key never sits in a URL.
"""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.ops import daily_key_verifier as dkv

ROOT = Path(__file__).resolve().parents[2]
KEY_PROBE_TS = ROOT / "infrastructure/mcp-control-plane/src/lib/key_probe.ts"
PLATFORM_SWEEP = ROOT / ".github/scripts/platform_agent_check.py"


def _load_platform_sweep():
    spec = importlib.util.spec_from_file_location("platform_agent_check_parity", PLATFORM_SWEEP)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ── user-key sweep (behaviour) ───────────────────────────────────────────────
@pytest.mark.parametrize("provider,status,expected", [
    ("groq", 200, True), ("groq", 401, False), ("groq", 403, None), ("groq", 400, None),
    ("gemini", 400, False), ("gemini", 401, False), ("gemini", 403, None), ("cerebras", 429, None),
])
def test_user_key_sweep_classification(provider, status, expected):
    assert dkv._status_result(status, provider) is expected


# ── Tower key_probe.ts (source contract) ─────────────────────────────────────
def test_tower_probe_treats_403_as_unknown_and_gemini_400_as_invalid():
    src = KEY_PROBE_TS.read_text(encoding="utf-8")
    assert 'if (status === 403) return { result: "unknown"' in src
    assert re.search(r"\(spec\.invalid \?\? \[401\]\)", src), "default invalid set must stay [401]"
    gemini = src[src.index("GEMINI_API_KEY: {"):]
    gemini = gemini[:gemini.index("},\n", gemini.index("invalid:")) ]
    assert "invalid: [400, 401]" in gemini
    build = next(line for line in gemini.splitlines() if "build:" in line)
    assert "x-goog-api-key" in build and "key=" not in build.split("headers")[0]


# ── platform sweep (behaviour, network stubbed) ──────────────────────────────
@pytest.mark.parametrize("status,ok", [(401, None), (403, None)])
def test_platform_sweep_never_fails_a_key_on_403_or_401(status, ok):
    mod = _load_platform_sweep()
    calls: list[tuple] = []
    with patch.object(mod, "http", lambda *a, **k: (status, "Forbidden", {})), \
         patch.object(mod, "record", lambda *a, **k: calls.append(a)):
        mod.probe_ai_providers({"GROQ_API_KEY": "gsk_test"})
    groq = [c for c in calls if c[0] == "groq"]
    assert groq and groq[0][2] is ok


def test_platform_sweep_gemini_key_only_in_header():
    mod = _load_platform_sweep()
    seen: list[tuple[str, dict]] = []

    def fake_http(method, url, *, headers=None, **_):
        seen.append((url, headers or {}))
        return 200, '{"models": []}', {}

    with patch.object(mod, "http", fake_http), patch.object(mod, "record", lambda *a, **k: None):
        mod.probe_ai_providers({"GEMINI_API_KEY": "AIza-parity-test"})
    gem = [(u, h) for u, h in seen if "generativelanguage" in u]
    assert gem, "gemini probe must run"
    url, headers = gem[0]
    assert "AIza-parity-test" not in url
    assert headers.get("x-goog-api-key") == "AIza-parity-test"


def test_user_key_sweep_gemini_url_carries_no_key():
    src = Path(dkv.__file__).read_text(encoding="utf-8")
    assert "?key=" not in src and "key={api_key}" not in src
