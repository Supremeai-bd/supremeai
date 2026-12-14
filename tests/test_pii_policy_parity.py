"""বাংলা মন্তব্য (#2226 A9): PII sanitizer contract-এর তিন-লেখক parity test।

`packages/contracts/pii-policy.json` একটাই সত্য-সূত্র:
- core `ssot_adapter.strip_pii` → `core/memory/pii_sanitizer.py` (contract পড়ে),
- memory sidecar `_strip_pii` → container-এ contract file নেই বলে inline pattern
  (সমতুল্য রাখা হয় — এখানে সরাসরি pattern equality + contract testVectors দিয়ে
  drift ধরা পড়ে),
- edge `userMemories.stripMemoryPii` → একই JSON import (TS পাশের টেস্ট
  `infrastructure/edge-gateway/src/lib/piiPolicyParity.test.ts`)।
"""

import importlib.util
import json
import sys
from pathlib import Path

from core.memory.pii_sanitizer import load_pii_policy, strip_pii
from core.memory.ssot_adapter import strip_pii as ssot_strip_pii

ROOT = Path(__file__).resolve().parents[1]
SIDECAR = ROOT / "infrastructure" / "mcp-control-plane" / "sidecars" / "memory" / "mcp_server.py"


def _load_sidecar():
    sys.path.insert(0, str(SIDECAR.parent))
    try:
        spec = importlib.util.spec_from_file_location("memory_sidecar_mcp_server", SIDECAR)
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.pop(0)


def test_contract_vectors_hold_for_ssot_sanitizer():
    policy = load_pii_policy()
    for vector in policy["testVectors"]:
        assert strip_pii(vector["input"]) == vector["expected"], vector
        assert ssot_strip_pii(vector["input"]) == vector["expected"], vector


def test_sidecar_inline_patterns_match_contract_exactly():
    policy = load_pii_policy()
    sidecar = _load_sidecar()
    assert sidecar._PII_EMAIL.pattern == policy["patterns"]["email"]
    assert sidecar._PII_PHONE.pattern == policy["patterns"]["phone"]
    assert sidecar._PII_CARD.pattern == policy["patterns"]["card"]


def test_sidecar_sanitizer_holds_contract_vectors():
    policy = load_pii_policy()
    sidecar = _load_sidecar()
    for vector in policy["testVectors"]:
        assert sidecar._strip_pii(vector["input"]) == vector["expected"], vector


def test_contract_file_is_the_single_source():
    spec_path = ROOT / "public-mirror" / "packages" / "contracts" / "pii-policy.json"
    with spec_path.open(encoding="utf-8") as fh:
        on_disk = json.load(fh)
    assert on_disk == load_pii_policy()
    assert on_disk["schemaVersion"] == "1.0.0"
    assert set(on_disk["patterns"]) == {"email", "phone", "card"}
