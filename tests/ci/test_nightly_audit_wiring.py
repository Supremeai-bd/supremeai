"""#2469/#2470 + #2474 — nightly deep-audit wiring contract.

১. GITHUB_TOKEN resolution (env-প্রথম, vault fallback): পুরনো কোড টোকেন নিত
   শুধু vault `kv` থেকে — workflow-এর valid `github.token` env অপড়ে থাকতও
   পড়ত না, ফলে vault কী খালি/স্টেল হলে rate-limit ও mirror-freshness probe
   unauthenticated 401 পেত (#2469/#2470)।
২. Feature Parity Sentinel wire: এই রিপোতে frontend নেই (UI =
   supremeai-public-এর `src/`) — না-মাপা অবস্থায় sentinel exit 3 (NOT_MEASURED)
   দিত, যা কখনো pass হত না (#2474, auto-close অসম্ভব)। workflow-এ এখন
   public sparse-clone + `FE_PARITY_ROOT` wiring বাধ্যতামূলক।
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
AUDIT_SCRIPT = ROOT / ".github" / "scripts" / "platform_deep_audit.py"
NIGHTLY_WF = ROOT / ".github" / "workflows" / "_nightly-audits.yml"


@pytest.fixture(scope="module")
def audit_mod():
    """platform_deep_audit.py import-করি — স্ক্রিপ্টটি stdlib-only ও
    import-সময় কোনো সাইড-ইফেক্ট চালায় না (docstring-এর design note)।"""
    spec = importlib.util.spec_from_file_location("platform_deep_audit_under_test", AUDIT_SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_github_token_env_wins_over_stale_vault(audit_mod, monkeypatch):
    """Actions-এ env (github.token) সবসময় valid — stale vault কীকে টিকে থাকতে দেয় না।"""
    monkeypatch.setenv("GITHUB_TOKEN", "env-valid-token")
    assert audit_mod.resolve_github_token({"GITHUB_TOKEN": "stale-vault-token"}) == "env-valid-token"


def test_github_token_vault_fallback_when_env_absent(audit_mod, monkeypatch):
    """লোকাল রান (env নেই) — vault টোকেন টিকে থাকে।"""
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert audit_mod.resolve_github_token({"GITHUB_TOKEN": "vault-token"}) == "vault-token"


def test_github_token_empty_when_both_missing(audit_mod, monkeypatch):
    """দুই যাই না থাকলে '' — probe তখনই 401 পাবে, কিন্তু সেটা সৎ ফল (কী নেই)।"""
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert audit_mod.resolve_github_token({}) == ""


def test_github_token_strips_whitespace(audit_mod, monkeypatch):
    """ভল্ট/secret-file থেকে আসা প্যাডিং Bearer header নষ্ট করত না।"""
    monkeypatch.setenv("GITHUB_TOKEN", "  padded-token \n")
    assert audit_mod.resolve_github_token({}) == "padded-token"


def test_nightly_workflow_wires_public_frontend_parity_root():
    """#2474 contract: public UI sparse-clone হয়, sentinel-এর আগে declare হয়,
    আর sentinel `FE_PARITY_ROOT` step-output দিয়ে পায় (hardcoded studio/ নয়)।"""
    text = NIGHTLY_WF.read_text(encoding="utf-8")
    assert "supremeai-public.git" in text, "public frontend clone step missing"
    assert "sparse-checkout set src functions/api" in text, (
        "public UI and Pages API source trees must both be checked out"
    )
    expected_root = "${{ steps.parity_frontend.outputs.root }}"
    assert f"FE_PARITY_ROOT: {expected_root}" in text, (
        "sentinel must consume FE_PARITY_ROOT from the clone step output"
    )
    assert f"API_PARITY_ROOT: {expected_root}" in text, (
        "sentinel must compare UI calls against mounted Public API sources"
    )
    assert text.index("id: parity_frontend") < text.index("id: parity_sentinel"), (
        "frontend clone must be declared before the sentinel step"
    )
