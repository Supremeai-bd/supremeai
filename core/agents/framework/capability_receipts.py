"""core.agents.framework.capability_receipts — honest capability receipts (issue #2165).

বাংলা মন্তব্য: এজ রুট আগে ক্লায়েন্টের হাতে যাওয়া কাজকেও ``done``/``completed`` বলত।
এই মডিউল সেই সত্যটি মাপার একক শব্দভাণ্ডার দেয়: কোন সক্ষমতা অনুরোধ হয়েছে, কে চালানোর
কথা ছিল, জীবনচক্রে কতদূর গেছে, আর সেটি আসলেই শেষ হয়েছে কি না।

শব্দভাণ্ডারের একক উৎস (SSOT) হলো
``public-mirror/packages/contracts/agent-capability-receipts.json`` — এখানে কোনো
নকল কনস্ট্যান্ট নেই; সব ``CONTRACT`` থেকে পড়া হয়। TypeScript দিক
(``infrastructure/edge-gateway/src/lib/agentCapabilityReceipts.ts``) একই JSON-এর
সাথে ``agentCapabilityReceipts.test.ts`` ও ``tests/test_agent_capability_receipts_parity.py``-এ
মিলিয়ে দেখা হয়।

নিয়ম (সংক্ষেপে):
- ``completed`` কেবল তখনই, যখন executor কাজটি চালিয়ে ফল যাচাই করেছে।
- অন্য executor-এর হাতে যাওয়া কাজ ``queued`` — কখনো ``done``/``completed`` নয়।
- ``blocked`` = কিছুই চেষ্টা হয়নি (policy gate, allowlist, validation, executor নেই)।
- ``failed`` = executor চলেছে কিন্তু যাচাইযোগ্য ফল নেই।
- ``partial`` শুধু সমষ্টিতে বসে, একক রসিদে নয়।
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

CONTRACT_PATH = (
    Path(__file__).resolve().parents[3]
    / "public-mirror"
    / "packages"
    / "contracts"
    / "agent-capability-receipts.json"
)


def load_contract() -> dict[str, Any]:
    """SSOT JSON পড়ে। ফাইল না থাকলে স্পষ্ট FileNotFoundError — নীরব fallback নেই।"""
    return json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))


CONTRACT: dict[str, Any] = load_contract()

LIFECYCLE: tuple[str, ...] = tuple(CONTRACT["lifecycle"])
STATUSES: tuple[str, ...] = tuple(CONTRACT["statuses"])
AGGREGATE_ONLY_STATUSES: tuple[str, ...] = tuple(CONTRACT["aggregateOnlyStatuses"])
EXECUTORS: tuple[str, ...] = tuple(CONTRACT["executors"])
STAGE_BY_STATUS: dict[str, dict[str, Any]] = {
    status: {"allowed": tuple(rule["allowed"]), "default": rule["default"]}
    for status, rule in CONTRACT["stageByStatus"].items()
}
AGGREGATION: dict[str, Any] = dict(CONTRACT["aggregation"])

#: একক রসিদে বসতে পারে এমন স্ট্যাটাস (``partial`` বাদ)।
RECEIPT_STATUSES: tuple[str, ...] = tuple(s for s in STATUSES if s not in AGGREGATE_ONLY_STATUSES)


def make_receipt(
    capability: str,
    status: str,
    *,
    executor: str,
    stage: str | None = None,
    action_id: str | None = None,
    detail: str | None = None,
) -> dict[str, Any]:
    """একটি রসিদ তৈরি করে; ভুল status/stage জোড়া বা অজানা executor হলে ValueError।

    ভুল রসিদ কখনো নীরবে তৈরি হয় না (fail-closed) — মিথ্যা ``completed`` এড়ানোই মূল উদ্দেশ্য।
    """
    name = str(capability or "").strip()
    if not name:
        raise ValueError("capability name is required for a receipt")
    if executor not in EXECUTORS:
        raise ValueError(f"unknown capability executor: {executor!r}")
    if status not in RECEIPT_STATUSES:
        raise ValueError(f"unknown or aggregate-only capability status: {status!r}")
    rule = STAGE_BY_STATUS[status]
    resolved_stage = stage if stage is not None else rule["default"]
    if resolved_stage not in rule["allowed"]:
        raise ValueError(f"stage {resolved_stage!r} is not allowed for status {status!r}")
    receipt: dict[str, Any] = {
        "capability": name,
        "executor": executor,
        "stage": resolved_stage,
        "status": status,
    }
    if action_id:
        receipt["actionId"] = action_id
    if detail:
        receipt["detail"] = detail
    return receipt


def validate_receipt(receipt: Mapping[str, Any]) -> list[str]:
    """রসিদটি চুক্তি মেনে চলে কি না — সমস্যার তালিকা ফেরত (খালি = ঠিক আছে)।"""
    problems: list[str] = []
    if not str(receipt.get("capability") or "").strip():
        problems.append("capability is required")
    if receipt.get("executor") not in EXECUTORS:
        problems.append(f"unknown executor: {receipt.get('executor')!r}")
    status = receipt.get("status")
    if status not in RECEIPT_STATUSES:
        problems.append(f"unknown or aggregate-only status: {status!r}")
    else:
        allowed = STAGE_BY_STATUS[status]["allowed"]
        if receipt.get("stage") not in allowed:
            problems.append(f"stage {receipt.get('stage')!r} is not allowed for status {status!r}")
    if receipt.get("stage") not in LIFECYCLE:
        problems.append(f"stage is not in the lifecycle: {receipt.get('stage')!r}")
    return problems


def aggregate_status(receipts: Iterable[Mapping[str, Any]]) -> str:
    """রসিদগুলোর সমষ্টি স্ট্যাটাস (চুক্তির ``aggregation`` নিয়ম):

    1) কোনো রসিদ না থাকলে ``completed`` (কিছু অনুরোধই হয়নি, কিছু বাকিও নেই);
    2) একটিও ``needs_approval`` থাকলে ``needs_approval``;
    3) সব রসিদ একই স্ট্যাটাসে হলে সেই স্ট্যাটাস;
    4) নাহলে ``partial``।
    """
    items = list(receipts)
    for receipt in items:
        problems = validate_receipt(receipt)
        if problems:
            raise ValueError(f"invalid capability receipt: {'; '.join(problems)}")
    if not items:
        return str(AGGREGATION["noReceipts"])
    first_match = str(AGGREGATION["firstMatch"])
    if any(receipt["status"] == first_match for receipt in items):
        return first_match
    first = items[0]["status"]
    if all(receipt["status"] == first for receipt in items):
        return first
    return str(AGGREGATION["mixed"])


__all__ = [
    "AGGREGATE_ONLY_STATUSES",
    "AGGREGATION",
    "CONTRACT",
    "CONTRACT_PATH",
    "EXECUTORS",
    "LIFECYCLE",
    "RECEIPT_STATUSES",
    "STAGE_BY_STATUS",
    "STATUSES",
    "aggregate_status",
    "load_contract",
    "make_receipt",
    "validate_receipt",
]
