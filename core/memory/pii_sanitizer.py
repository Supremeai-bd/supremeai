"""বাংলা মন্তব্য (#2226 A9): public.memories-এর canonical PII sanitizer (Python)।

`packages/contracts/pii-policy.json` একটাই সত্য-সূত্র (patterns + placeholders +
testVectors)। এই মডিউল সেটি পড়ে compile করে — `core.memory.ssot_adapter` এখান
থেকেই `strip_pii` পায়। Memory sidecar (`mcp-control-plane/sidecars/memory`)
container-এ repo files পায় না, তাই সে একই patterns inline রাখে এবং
`tests/test_pii_policy_parity.py` contract-এর সাথে মিলিয়ে দেখে (drift = CI red)।
Edge (`userMemories.ts`) একই JSON import করে একই নীতি প্রয়োগ করে।
"""

import json
import re
from pathlib import Path

_POLICY_CACHE: dict | None = None
_COMPILED_CACHE: list[tuple[re.Pattern[str], str]] | None = None


def load_pii_policy() -> dict:
    """Contract JSON লোড করে cache সহ ফেরত দেয় (প্রথম কলে একবার I/O)।"""
    global _POLICY_CACHE
    if _POLICY_CACHE is None:
        spec_path = (
            Path(__file__).resolve().parents[2]
            / "public-mirror"
            / "packages"
            / "contracts"
            / "pii-policy.json"
        )
        with spec_path.open(encoding="utf-8") as fh:
            _POLICY_CACHE = json.load(fh)
    return _POLICY_CACHE


def _compiled() -> list[tuple[re.Pattern[str], str]]:
    global _COMPILED_CACHE
    if _COMPILED_CACHE is None:
        policy = load_pii_policy()
        compiled: list[tuple[re.Pattern[str], str]] = []
        for key in policy["applyOrder"]:
            compiled.append(
                (re.compile(policy["patterns"][key]), policy["placeholders"][key])
            )
        _COMPILED_CACHE = compiled
    return _COMPILED_CACHE


def strip_pii(text: str) -> str:
    """Best-effort PII redaction before SSOT insert (training/PII policy)."""
    out = text
    for pattern, placeholder in _compiled():
        out = pattern.sub(placeholder, out)
    return out
