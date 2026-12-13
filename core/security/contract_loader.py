"""#2226 বাংলা: public-mirror contract-JSON লোডার (একক উৎস)।

বাংলা মন্তব্য (#2230): `pii_sanitizer` ও `mcp_security` একই প্যাটার্নে
contract পড়ছিল (jscpd duplicate) — এখন দুইজনই এই helper ব্যবহার করে,
cache বাইরে (caller-এর global) থাকে।
"""

from __future__ import annotations

import json
from pathlib import Path

_CONTRACTS_ROOT = (
    Path(__file__).resolve().parents[2] / "public-mirror" / "packages" / "contracts"
)


def load_contract_json(relative_path: str) -> dict:
    """`public-mirror/packages/contracts/<relative_path>` পড়ে dict ফেরত দেয় (no cache)."""
    with (_CONTRACTS_ROOT / relative_path).open(encoding="utf-8") as fh:
        return json.load(fh)
