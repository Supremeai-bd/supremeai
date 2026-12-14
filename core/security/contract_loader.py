"""Load canonical public-mirror contracts or exact runtime-vendored copies.

The Core image uses a ``core/`` build context and the gateway image copies
``core/`` without ``public-mirror/``. In those layouts only, use the two
explicitly vendored contract files shipped inside ``core/security``. Repository
checkouts retain the existing canonical source. Parity tests require identical
bytes; absence, invalid JSON, or a partial canonical directory never falls back.
"""
from __future__ import annotations

import json
from pathlib import Path

_CONTRACTS_ROOT = (
    Path(__file__).resolve().parents[2] / "public-mirror" / "packages" / "contracts"
)
_VENDORED_ROOT = Path(__file__).resolve().parent / "contract_data"
_VENDORED_FILES = frozenset({"network-policy.json", "pii-policy.json"})


def load_contract_json(relative_path: str) -> dict:
    """Load the checkout's contract, or its exact copy in standalone images.

    Only a wholly absent canonical directory enables fallback. An existing but
    incomplete or invalid canonical directory must raise, not silently use a
    potentially stale copy. No unknown file is eligible for image fallback.
    """
    try:
        _CONTRACTS_ROOT.stat()
    except FileNotFoundError:
        if relative_path not in _VENDORED_FILES:
            raise FileNotFoundError(f"no vendored contract for {relative_path!r}") from None
        path = _VENDORED_ROOT / relative_path
    else:
        path = _CONTRACTS_ROOT / relative_path
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)
