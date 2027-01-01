"""core.agents.framework.capability_receipts — honest capability receipts (issue #2165).

বাংলা মন্তব্য: এজ রুট আগে ক্লায়েন্টের হাতে যাওয়া কাজকেও ``done``/``completed`` বলত।
এই মডিউল সেই সত্যটি মাপার একক শব্দভাণ্ডার দেয়: কোন সক্ষমতা অনুরোধ হয়েছে, কে চালানোর
কথা ছিল, জীবনচক্রে কতদূর গেছে, আর সেটি আসলেই শেষ হয়েছে কি না।

শব্দভাণ্ডারের একক উৎস (SSOT) হলো
``public-mirror/packages/contracts/agent-capability-receipts.json`` — এখানে কোনো
নকল কনস্ট্যান্ট নেই; সব ``CONTRACT`` থেকে পড়া হয়। TypeScript দিক
(``infra/edge-gateway/src/lib/agentCapabilityReceipts.ts``) একই JSON-এর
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

import hashlib
import hmac
import json
import re
import secrets
import time
from collections.abc import Iterable, Mapping
from typing import Any

from core.security.contract_loader import load_contract_json

# বাংলা মন্তব্য (#3262): আগে এখানে `Path(__file__).resolve().parents[4] / "public-mirror" / …`
# দিয়ে SSOT JSON পড়া হতো — সেটি শুধু repo-root চেকআউটে খাটে; গেটওয়ে ডকার-ইমেজ flat
# (`/app/core/…`, `public-mirror/` নেই), ফলে মডিউল-import-এই FileNotFoundError → প্রতিটি চ্যাট ৫০০।
# এখন সিস্টেমের একক চুক্তি-লোডার (`contract_loader`, #2226/#2297 DEC-2): checkout-এ canonical
# ফাইল, standalone ইমেজে `core/security/contract_data/`-এর allowlisted byte-exact কপি — fail-closed।
CONTRACT_FILENAME = "agent-capability-receipts.json"


def load_contract() -> dict[str, Any]:
    """SSOT JSON পড়ে (checkout বা vendored কপি)। না পেলে স্পষ্ট FileNotFoundError — নীরব fallback নেই।"""
    return load_contract_json(CONTRACT_FILENAME)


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
    evidence: str | None = None,
) -> dict[str, Any]:
    """একটি রসিদ তৈরি করে; ভুল status/stage জোড়া বা অজানা executor হলে ValueError।

    ভুল রসিদ কখনো নীরবে তৈরি হয় না (fail-closed) — মিথ্যা ``completed`` এড়ানোই মূল উদ্দেশ্য।
    ``completed`` রসিদে একটি বৈধ ``evidence`` টোকেন (যাচাইকারী বা post-condition digest)
    বাধ্যতামূলক; না থাকলে ValueError। দেখুন :func:`evidence_digest`।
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
    if status == "completed" and not evidence:
        raise ValueError("completed receipt requires evidence (verifier or post-condition digest)")
    if evidence is not None and not is_valid_evidence(evidence):
        raise ValueError(f"malformed evidence token: {evidence!r}")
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
    if evidence:
        receipt["evidence"] = evidence
    return receipt


#: বৈধ evidence টোকেন: ``verifier:<name>`` অথবা ``postcondition:sha256:<64 hex>``।
_EVIDENCE_RE = re.compile(r"^(verifier:[a-z0-9_.\-]{1,64}|postcondition:sha256:[0-9a-f]{64})$")


def is_valid_evidence(token: Any) -> bool:
    """evidence টোকেনের আকার যাচাই (শুধু আকার; সত্যতা নয়)।"""
    return isinstance(token, str) and _EVIDENCE_RE.match(token) is not None


def evidence_digest(output: Any) -> str:
    """চালানো কাজের ফলাফল থেকে নির্ধারক post-condition digest বানায়।

    ফলাফল canonical JSON হিসেবে hash হয়, তাই একই ফলাফল সবসময় একই টোকেন দেয়।
    """
    canonical = json.dumps(output, sort_keys=True, ensure_ascii=False, default=str, separators=(",", ":"))
    return "postcondition:sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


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
    if status == "completed" and not is_valid_evidence(receipt.get("evidence")):
        problems.append("completed receipt requires a valid evidence token")
    elif receipt.get("evidence") is not None and not is_valid_evidence(receipt.get("evidence")):
        problems.append(f"malformed evidence token: {receipt.get('evidence')!r}")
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


class ReceiptSignatureError(ValueError):
    """Raised when a sealed capability-receipt envelope fails verification.

    Covers tampering, wrong/expired secret, tenant mismatch, and timeout.
    """


def _canonical(payload: Mapping[str, Any]) -> str:
    """Deterministic JSON for signing — sorted keys, compact separators.

    Nested receipt dicts are emitted with the same canonical form on both the
    sign and verify sides, so a signature is reproducible across processes.
    """
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sign_receipt(
    receipt: Mapping[str, Any],
    secret: str,
    *,
    tenant: str | None = None,
    ttl_seconds: int = 300,
    nonce: str | None = None,
    issued_at: int | None = None,
) -> dict[str, Any]:
    """Seal a capability receipt so another layer (Core/Edge/Gateway) can read
    it back and verify it without trusting the transport.

    Fail-closed: a missing/empty secret or an invalid receipt is never sealed,
    so a forged ``completed`` receipt cannot be produced by this path.

    Returns an envelope::

        {"v": 1, "receipt": {...}, "tenant": ..., "iat": int, "exp": int,
         "nonce": str, "sig": "<hmac-sha256 hex>"}

    The envelope is tenant-bound and time-limited (``ttl_seconds``); callers
    enforce replay policy via the ``nonce``.
    """
    if not secret:
        raise ValueError("a non-empty signing secret is required to seal a receipt")
    problems = validate_receipt(receipt)
    if problems:
        raise ValueError("refusing to seal an invalid receipt: " + "; ".join(problems))
    iat = int(issued_at if issued_at is not None else time.time())
    nonce = nonce or secrets.token_hex(16)
    exp = iat + int(ttl_seconds)
    envelope: dict[str, Any] = {
        "v": 1,
        "receipt": dict(receipt),
        "tenant": tenant,
        "iat": iat,
        "exp": exp,
        "nonce": nonce,
    }
    envelope["sig"] = hmac.new(
        secret.encode("utf-8"),
        _canonical(envelope).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return envelope


def verify_receipt_signature(
    envelope: Mapping[str, Any],
    secret: str,
    *,
    expected_tenant: str | None = None,
    now: int | None = None,
    max_skew_seconds: int = 0,
) -> dict[str, Any]:
    """Verify a sealed envelope and return the inner receipt (the read-back).

    Raises :class:`ReceiptSignatureError` on any of:

    * a missing envelope field or unsupported version,
    * a signature mismatch (tampering or wrong secret),
    * a tenant mismatch,
    * an issue time in the future (beyond ``max_skew_seconds``), or
    * expiry (timeout: ``now > exp``).

    Stateless by design — callers enforce replay policy via the ``nonce``.
    """
    if not isinstance(envelope, Mapping):
        raise ReceiptSignatureError("envelope must be a mapping")
    if secret is None:
        raise ReceiptSignatureError("a signing secret is required to verify")
    for field in ("v", "receipt", "tenant", "iat", "exp", "nonce", "sig"):
        if field not in envelope:
            raise ReceiptSignatureError(f"envelope missing field: {field}")
    if envelope["v"] != 1:
        raise ReceiptSignatureError(f"unsupported envelope version: {envelope.get('v')!r}")
    if expected_tenant is not None and envelope["tenant"] != expected_tenant:
        raise ReceiptSignatureError("tenant mismatch")
    candidate = {
        "v": envelope["v"],
        "receipt": envelope["receipt"],
        "tenant": envelope["tenant"],
        "iat": envelope["iat"],
        "exp": envelope["exp"],
        "nonce": envelope["nonce"],
    }
    expected_sig = hmac.new(
        secret.encode("utf-8"),
        _canonical(candidate).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected_sig, str(envelope["sig"])):
        raise ReceiptSignatureError("signature mismatch (tampered or wrong secret)")
    now = int(now if now is not None else time.time())
    if now + int(max_skew_seconds) < int(envelope["iat"]):
        raise ReceiptSignatureError("envelope issued in the future")
    if now > int(envelope["exp"]):
        raise ReceiptSignatureError("envelope expired (timeout)")
    if validate_receipt(envelope["receipt"]):
        raise ReceiptSignatureError("inner receipt failed structural validation")
    return dict(envelope["receipt"])


__all__ = [
    "AGGREGATE_ONLY_STATUSES",
    "AGGREGATION",
    "CONTRACT",
    "CONTRACT_FILENAME",
    "EXECUTORS",
    "LIFECYCLE",
    "RECEIPT_STATUSES",
    "ReceiptSignatureError",
    "STAGE_BY_STATUS",
    "STATUSES",
    "aggregate_status",
    "load_contract",
    "make_receipt",
    "sign_receipt",
    "validate_receipt",
    "verify_receipt_signature",
]
