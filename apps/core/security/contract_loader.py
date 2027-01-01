"""Load canonical public-mirror contracts or exact runtime-vendored copies.

বাংলা মন্তব্য (#2226/#2297 DEC-2): Core image (`core/` context) ও Gateway image
`public-mirror/` ছাড়াই `core/` কপি করে। কেবল তখনই (`_CONTRACTS_ROOT` সম্পূর্ণ
অনুপস্থিত হলে) `core/security/contract_data/`-এর অনুমোদিত দুটি vendored কপি
ব্যবহৃত হয়; অসম্পূর্ণ ডিরেক্টরি বা অবৈধ JSON-এ কখনো নীরব fallback হবে না।
"""

from __future__ import annotations

import json
from pathlib import Path

_CONTRACTS_ROOT = (
    Path(__file__).resolve().parents[3] / "public-mirror" / "packages" / "contracts"
)
_VENDORED_ROOT = Path(__file__).resolve().parent / "contract_data"
# বাংলা মন্তব্য (#3262): agent-capability-receipts.json যোগ — চ্যাট-টুল-লুপ মডিউল-import-এই এটি পড়ে,
# তাই standalone গেটওয়ে ইমেজে vendored কপি ছাড়া প্রতিটি চ্যাট ৫০০ হতো।
_VENDORED_FILES = frozenset(
    {"network-policy.json", "pii-policy.json", "agent-capability-receipts.json"}
)


def load_contract_json(relative_path: str) -> dict:
    """Load the checkout's contract, or its exact copy in standalone images.

    Only a wholly absent canonical directory enables fallback. An existing but
    incomplete or invalid canonical directory must raise, not silently use a
    potentially stale copy. No unknown file is eligible for image fallback.
    """
    try:
        _CONTRACTS_ROOT.stat()
    except FileNotFoundError:
        # বাংলা মন্তব্য: কেবল allowlist-ভুক্ত দুটি contract ফাইলই fallback-যোগ্য (fail-closed)।
        if relative_path not in _VENDORED_FILES:
            raise FileNotFoundError(f"no vendored contract for {relative_path!r}") from None
        path = _VENDORED_ROOT / relative_path
    else:
        path = _CONTRACTS_ROOT / relative_path
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)
