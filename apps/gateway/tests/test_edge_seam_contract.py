# বাংলা মন্তব্য: EDGE ↔ BACKEND SEAM CONTRACT — gateway (এই পাশ) assert
# (Task 9 Phase 1, issue #1872)। এক ফাইল (config/edge-backend-seam-contract.json)
# দুই পাশের সত্য-সূত্র: edge-টেস্ট যা পাঠায় তা assert করে
# (infrastructure/edge-gateway/src/seamContract.test.ts), এই টেস্ট আশা করা
# আচরণ assert করে। হপ-চুক্তি বদলালে ঠিক একটি পাশ লাল হয়।

from __future__ import annotations

import json
from pathlib import Path

from starlette.requests import Request

from gateway.service.auth_verification import (
    _client_ip,
    _extract_token,
    _verify_client_auth,
)

SEAM_CONTRACT = json.loads(
    (Path(__file__).resolve().parents[2] / "config" / "edge-backend-seam-contract.json").read_text(
        encoding="utf-8"
    )
)


def _request(headers: dict[str, str]) -> Request:
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/v1/models",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
    }
    return Request(scope)


# ---------------------------------------------------------------------------
# Matrix agreement: config/edge-backend-seam-contract.json সত্য-সূত্র
# ---------------------------------------------------------------------------


def test_seam_contract_declares_the_consumed_auth_surface():
    """Given the seam-contract JSON
    When its gateway_consumes surface is read
    Then it pins the same auth channels this gateway actually consumes
    (X-SupremeAI-Key primary, Bearer secondary, guest cookie, admin token)."""
    consumes = SEAM_CONTRACT["gateway_consumes"]
    assert consumes["auth_primary"] == "x-supremeai-key"
    assert consumes["auth_bearer"].startswith("authorization")
    assert "x-supremeai-key wins" in consumes["auth_precedence"]
    assert "supremeai_guest" in consumes["guest_session"]
    assert consumes["admin_surfaces"] == "x-admin-token"


def test_seam_contract_allowlist_matches_edge_forward_list():
    """Given the seam-contract JSON allowlist + stripped group
    When compared with the edge's FORWARDED_REQUEST_HEADERS source
    Then both sides name exactly the same transit header set
    (guard: edgeRuntime.ts ও ম্যাট্রিক্স যেন একসাথে না বদলায়; x-turnstile-token
    ট্রানজিটে থাকে কিন্তু enforceAuthCaptcha অ-শর্তভাবে স্ট্রিপ করে — #787)।"""
    edge_src = (
        Path(__file__).resolve().parents[2]
        / "infrastructure"
        / "edge-gateway"
        / "src"
        / "lib"
        / "edgeRuntime.ts"
    ).read_text(encoding="utf-8")
    block = edge_src.split("FORWARDED_REQUEST_HEADERS = [", 1)[1].split("] as const", 1)[0]
    edge_names = {line.strip().strip("',\"") for line in block.splitlines() if line.strip().startswith("'")}
    matrix_allow = set(SEAM_CONTRACT["hops"]["edge_to_gateway"]["forward_allowlist"])
    matrix_stripped = {
        entry.split(" ", 1)[0]
        for entry in SEAM_CONTRACT["hops"]["edge_to_gateway"]["stripped_before_upstream"]
    }
    assert edge_names == matrix_allow | matrix_stripped
    assert matrix_stripped == {"x-turnstile-token"}


# ---------------------------------------------------------------------------
# Behavior: গেটওয়ে যা consume করে তা ম্যাট্রিক্স-মতো আচরণ করে
# ---------------------------------------------------------------------------


def test_extract_token_precedence_matches_matrix():
    """Given একটি রিকোয়েস্টে X-SupremeAI-Key ও Bearer দুটোই আছে
    When টোকেন বের করা হয়
    Then X-SupremeAI-Key জেতে (matrix auth_precedence); একা Bearer-ও চলে।"""
    both = _request({"x-supremeai-key": "key-1", "authorization": "Bearer tok-1"})
    assert _extract_token(both, "key-1") == "key-1"
    bearer_only = _request({"authorization": "Bearer tok-1"})
    assert _extract_token(bearer_only, None) == "tok-1"
    none = _request({})
    assert _extract_token(none, None) is None


def test_client_ip_resolution_matches_matrix():
    """Given cf-connecting-ip ও বহু-হপ X-Forwarded-For
    When ক্লায়েন্ট IP নির্ধারিত হয়
    Then cf-connecting-ip জেতে, নাহলে XFF-এর LAST হপ (spoof-hardening)।"""
    cf_first = _request({"cf-connecting-ip": "9.9.9.9", "x-forwarded-for": "1.1.1.1, 2.2.2.2"})
    assert _client_ip(cf_first) == "9.9.9.9"
    xff_only = _request({"x-forwarded-for": "1.1.1.1, 2.2.2.2"})
    assert _client_ip(xff_only) == "2.2.2.2"


def test_verify_client_auth_accepts_each_matrix_channel(monkeypatch):
    """Given একটি কনফিগারড API key (env)
    When তা X-SupremeAI-Key হেডারে বা Bearer টোকেনে আসে
    Then দুটো চ্যানেলই অথেন্টিকেটেড — ম্যাট্রিক্সের auth surface সচল।"""
    monkeypatch.setenv("SUPREMEAI_API_KEY", "sk-seam-test")
    monkeypatch.delenv("SUPREMEAI_API_KEYS", raising=False)
    key_req = _request({"x-supremeai-key": "sk-seam-test"})
    assert _verify_client_auth(key_req, "sk-seam-test") is True
    bearer_req = _request({"authorization": "Bearer sk-seam-test"})
    assert _verify_client_auth(bearer_req, None) is True
    forged_req = _request({"x-supremeai-key": "forged", "authorization": "Bearer forged"})
    assert _verify_client_auth(forged_req, "forged") is False
