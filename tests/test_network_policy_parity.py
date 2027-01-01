"""বাংলা মন্তব্য (#2226 A4/A7): network-policy contract-এর Python-side parity test।

একটাই contract (`packages/contracts/network-policy.json`) — edge (TS), Studio
server (TS) ও Python (mcp_security + url_open) সেটিই পড়ে। এখানে যাচাই হয়:
Python reader ঠিক contract-এর মতোই enforce করে (restricted নাম/suffix, port,
https) এবং url_open-এর IP classifier edge `ipClassifier.ts`-এর আচরণ-সমতুল্য।
"""

import json
from pathlib import Path

from core.plugins.mcp_security import MCPSecurityGuard, load_network_policy
from gateway.service.url_open import _looks_internal

SPEC_PATH = (
    Path(__file__).resolve().parents[1]
    / "public-mirror"
    / "packages"
    / "contracts"
    / "network-policy.json"
)


def _spec() -> dict:
    with SPEC_PATH.open(encoding="utf-8") as fh:
        return json.load(fh)


def test_python_reader_loads_the_same_contract_file():
    spec = _spec()
    assert load_network_policy() == spec
    assert spec["schemaVersion"] == "1.0.0"


def test_mcp_security_enforces_contract_restricted_names_and_suffixes():
    policy = _spec()["trustedHost"]
    for name in policy["restrictedNames"]:
        assert MCPSecurityGuard.is_safe_url(f"https://{name}/mcp") is False, name
    for suffix in policy["restrictedSuffixes"]:
        assert MCPSecurityGuard.is_safe_url(f"https://host{suffix}/mcp") is False, suffix
    # contract-এর বাইরের সাধারণ পাবলিক হোস্ট চলবে (allowlist নয়, SSRF-guard কেবল)
    assert MCPSecurityGuard.is_safe_url("https://example.com/mcp") is True


def test_mcp_security_enforces_contract_ports_and_https():
    policy = _spec()["trustedHost"]
    allowed = set(policy["allowedPorts"])
    assert policy["requireHttps"] is True
    for port in allowed:
        assert MCPSecurityGuard.is_safe_url(f"https://example.com:{port}/mcp") is True, port
    assert MCPSecurityGuard.is_safe_url("https://example.com:8443/mcp") is False
    assert MCPSecurityGuard.is_safe_url("http://example.com/mcp", enforce_https=True) is False


def test_url_open_internal_classifier_matches_contract_and_edge_samples():
    policy = _spec()["trustedHost"]
    for name in policy["restrictedNames"]:
        assert _looks_internal(name) is True, name
    for suffix in policy["restrictedSuffixes"]:
        assert _looks_internal(f"host{suffix}") is True, suffix
    # edge ipClassifier-এর সমতুল্য নমুনা (restricted → True, public → False)
    restricted_samples = [
        "127.0.0.1",
        "10.1.2.3",
        "192.168.1.1",
        "169.254.169.254",
        "100.64.0.1",  # CGNAT
        "0.0.0.0",
        "172.31.0.1",
        "192.0.2.5",  # TEST-NET-1
        "fd00::1",
        "fe80::1",
        "::1",
        "0x7f000001",  # hex loopback literal → fail-closed
    ]
    public_samples = ["8.8.8.8", "1.1.1.1", "93.184.216.34", "2606:4700:4700::1111", "evil.com"]
    for host in restricted_samples:
        assert _looks_internal(host) is True, host
    for host in public_samples:
        assert _looks_internal(host) is False, host


def test_cors_contract_sections_present_for_ts_readers():
    cors = _spec()["cors"]
    assert "https://supremeai-studio.pages.dev" in cors["allowedOrigins"]
    assert "https://app.supremeai.bd" in cors["allowedOrigins"]  # private-origin union
    assert set(cors["wsAllowedOrigins"]).issubset(set(cors["allowedOrigins"]))
    assert "X-Admin-StepUp-Token" in cors["allowedHeaders"]
    assert cors["maxAgeSeconds"] == 86400
    assert cors["preflightApplySecurityHeaders"] is True


def test_standalone_image_contract_copies_are_byte_identical():
    """Runtime-vendored policies must track the authoritative mirror exactly."""
    # বাংলা মন্তব্য (#2297 DEC-2): isolated image-এর vendored কপি canonical ফাইল থেকে drift করতে পারবে না।
    root = Path(__file__).resolve().parents[1]
    # বাংলা মন্তব্য (#3262): agent-capability-receipts.json-ও এখন vendored সেটে।
    for name in ("network-policy.json", "pii-policy.json", "agent-capability-receipts.json"):
        assert (root / "apps/core/security/contract_data" / name).read_bytes() == (
            root / "public-mirror/packages/contracts" / name
        ).read_bytes(), f"{name}: update the runtime vendored copy with the canonical contract"
