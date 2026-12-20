"""core/services/contacts/hitl_bridge.py — HITL choice-card bridge (T2).

বাংলা (প্ল্যান ধাপ ৩+৪, docs/STATEFUL_ACTIONS_PLAN_2026-11-28.md):
T1-এর deterministic gate যখন বলে ``choices`` দরকার, তখন এই সেতুটি বিদ্যমান
HITL অবকাঠামো দিয়ে **ইচ্ছাকৃত দ্বিধাকে নিরাপদ মানব-সিদ্ধান্তে** পরিণত করে:

* ``request_recipient_choice`` — ambiguous resolve-ফলে ``suspend_for_approval``
  (fail-closed: কেবল ambiguous ফল ঝুলতে পারে; resolved/not_found ঝুলবে না) +
  **মাল্টি-দরজা one-time resume token** (চ্যাট/টেলিগ্রাম/ইমেইল —
  ``core.services.hitl.resume_token``-এর "one-bridge-many-doors");
* ``submit_choice`` — টোকেন খরচ (replay-proof) → প্রার্থী-যাচাই → রেকর্ডে
  ``chosen`` স্থাপন → ``engine.approve`` → ``contacts/`` executor একবারই
  নির্বাহ (CAS) — deterministic রেকর্ডিং, কোনো বাহ্যিক পাঠানো নয় (টা T3);

প্রতিটি অবস্থা সৎ: টোকেন ভুয়া/ব্যবহৃত/মেয়াদোত্তীর্ণ হলে লাউড ব্যর্থতা,
ড্যাশবোর্ড-দরজা থেকে ``chosen`` ছাড়া approve হলে executor fail-closed।
"""
from __future__ import annotations

from typing import Any
from uuid import uuid4

from core.monitoring.logging_config import logger
from core.services.hitl.resume_token import (
    consume_resume_token,
    issue_resume_token,
)

#: suspend target_resource-এর prefix — dispatch table-এ ``contacts/`` executor
#: (``core.services.hitl.dispatch.execute_recipient_choice``) এর সাথে মিলতে হবে।
TARGET_PREFIX = "contacts/"

#: মেয়াদ: ২৪ ঘণ্টা (HITL default-এর সাথে সমতা — explicit রাখা, পড়ার জন্য)。
CHOICE_TTL_SECONDS = 24 * 3600


class ChoiceBridgeError(ValueError):
    """সৎ ব্যর্থতা: দ্বিধা ছাড়া ফল ঝুলানো, অজানা প্রার্থী, অসম্পূর্ণ payload।"""


def build_choice_card(resolve_result: dict[str, Any], *, action_label: str = "send") -> dict[str, Any]:
    """Ambiguous resolve-ফল → ইউজারের জন্য choice-card payload (pure)।

    কোনো গেস নেই: candidates-এর endpoints ঠিক T1 resolver যা দিয়েছে তা-ই।
    """
    status = str((resolve_result or {}).get("status") or "")
    if status != "ambiguous":
        raise ChoiceBridgeError(
            f"choice card is only for ambiguous resolutions, got status={status!r}"
        )
    candidates = (resolve_result or {}).get("candidates") or []
    if not candidates:
        raise ChoiceBridgeError("ambiguous resolution without candidates is malformed")
    return {
        "type": "recipient_choice",
        "action_label": str(action_label or "send"),
        "query": str((resolve_result or {}).get("query") or ""),
        "kind": str((resolve_result or {}).get("kind") or "any"),
        "candidates": candidates,
        "question": (
            f"কোন প্রার্থীর মাধ্যমে {action_label} করবো? / Which recipient should be used?"
        ),
    }


#: Test-only seam: offline tests inject a fake-store engine here (patched
#: per-test); production code never touches this — _resolve_engine prefers an
#: explicit engine argument, then this override, then the real store.
_ENGINE_OVERRIDE: Any = None


def set_engine_override(engine: Any | None) -> None:
    """Set/clear the test-only engine override (production must not call this)."""
    global _ENGINE_OVERRIDE
    _ENGINE_OVERRIDE = engine


def _resolve_engine(engine: Any | None) -> Any:
    """স্পষ্ট engine → override (শুধু test) → production store (fail-closed)。"""
    if engine is not None:
        return engine
    if _ENGINE_OVERRIDE is not None:
        return _ENGINE_OVERRIDE

    class _ClientShim:
        def __init__(self, client: Any) -> None:
            self.client = client

        def collection(self, name: str) -> Any:
            return self.client.collection(name)

    from core.services.hitl.engine import HITLEngine

    try:
        from services.storage.gcp_firestore import get_firestore_client

        client = get_firestore_client()
    except Exception as exc:  # noqa: BLE001 — লাউড fail-closed, নীরব [] নয়
        raise RuntimeError(f"HITL store unavailable ({type(exc).__name__})") from exc
    if client is None:
        raise RuntimeError("HITL store unavailable (Firestore client not configured).")
    return HITLEngine(db=_ClientShim(client))


def request_recipient_choice(
    resolve_result: dict[str, Any],
    *,
    actor_id: str,
    tenant_id: str | None = None,
    action_label: str = "send",
    ttl_seconds: int | None = None,
    engine: Any | None = None,
) -> dict[str, Any]:
    """Ambiguous ফল → HITL suspension + one-time resume token + choice card।

    ফেরত: ``{record_id, resume_token, card, expires_in}`` — raw টোকেন কেবল
    এখানেই বিদ্যমান (রেকর্ডে শুধু sha256 হ্যাশ, resume_token মডিউলের চুক্তি)।
    """
    if not str(actor_id or "").strip():
        raise ChoiceBridgeError("actor_id is required to request a recipient choice.")
    card = build_choice_card(resolve_result, action_label=action_label)
    hitl = _resolve_engine(engine)

    record_id = f"{TARGET_PREFIX}choice:{uuid4().hex[:12]}"
    payload = dict(card)
    payload["chosen"] = None  # fail-closed: সিদ্ধান্ত না হওয়া পর্যন্ত executor চলবে না
    hitl.suspend_for_approval(
        record_id,
        payload,
        ttl_seconds=ttl_seconds if ttl_seconds is not None else CHOICE_TTL_SECONDS,
        tenant_id=tenant_id,
    )
    token = issue_resume_token(hitl, record_id, str(actor_id), ttl_seconds=ttl_seconds)
    logger.info(f"[contacts-hitl] choice card suspended: {record_id} (kind={card['kind']})")
    return {
        "record_id": record_id,
        "resume_token": token,
        "card": card,
        "needs_choices": True,
    }


def submit_choice(
    record_id: str,
    token: str,
    candidate_id: str,
    *,
    engine: Any | None = None,
) -> dict[str, Any]:
    """ইউজারের পছন্দ → টোকেন খরচ → রেকর্ডে chosen → approve (একবারই নির্বাহ)।

    ক্রম নিরাপত্তা-সচেতন: প্রার্থী-যাচাই **আগে** (ভুল পছন্দে টোকেন নষ্ট নয়),
    টোকেন-খরচ তারপর (replay-proof), তারপর payload-আপডেট ও approve।
    """
    hitl = _resolve_engine(engine)
    record = hitl.get_pending_approval(str(record_id or ""))
    if not record:
        raise ChoiceBridgeError(f"pending choice record {record_id!r} not found (or expired).")

    payload = record.get("payload") or {}
    candidates = payload.get("candidates") or []
    chosen = next(
        (c for c in candidates if str(c.get("id") or "") == str(candidate_id or "")),
        None,
    )
    if chosen is None:
        raise ChoiceBridgeError(
            f"candidate {candidate_id!r} is not one of the offered choices "
            f"({[str(c.get('id')) for c in candidates]}) — refusing to guess."
        )

    actor_id = consume_resume_token(hitl, str(record_id), str(token or ""))

    # Re-read after the burn (minimize the validate→approve race) and replace
    # the WHOLE payload field — dotted paths are store-specific, a full replace
    # is identical on Firestore and the offline fakes.
    chosen_endpoint = next(iter(chosen.get("endpoints") or []), None)
    return _inject_chosen_and_approve(
        hitl,
        str(record_id),
        actor_id,
        {
            "id": str(chosen.get("id") or ""),
            "name": str(chosen.get("name") or ""),
            "endpoint": chosen_endpoint,
        },
        record.get("tenant_id"),
    )

def _inject_chosen_and_approve(
    hitl: Any,
    record_id: str,
    actor_id: str,
    chosen: dict[str, Any],
    tenant_id: Any,
) -> dict[str, Any]:
    """Shared tail of both submit doors (anti-duplication refactor): re-read
    the record after the token burn, replace the WHOLE payload with the chosen
    candidate stamped (store-neutral full replace — dotted paths are
    store-specific), approve via CAS, and shape the honest result."""
    fresh = hitl.get_pending_approval(str(record_id))
    if not fresh:
        raise ChoiceBridgeError(f"record {record_id!r} vanished before submission.")
    payload = dict(fresh.get("payload") or {})
    payload["chosen"] = chosen
    payload["chosen_by"] = actor_id
    doc_ref = hitl.db.client.collection(hitl.collection_name).document(str(record_id))
    doc_ref.update({"payload": payload})

    result = hitl.approve(actor_id, str(record_id), tenant_id=tenant_id)
    logger.info(f"[contacts-hitl] choice recorded for {record_id} via actor {actor_id[:8]}…")
    return {
        "record_id": str(record_id),
        "execution_status": str(result.get("execution_status") or ""),
        "chosen": result.get("execution_result") if isinstance(result.get("execution_result"), dict) else None,
        "actor_id": actor_id,
    }

def request_send_approval(
    resolve_result: dict[str, Any],
    *,
    action: str,
    message: str = "",
    actor_id: str,
    tenant_id: str | None = None,
    ttl_seconds: int | None = None,
    engine: Any | None = None,
) -> dict[str, Any]:
    """Single-HIGH resolve-ফল → send-preview suspension (R2, T3)।

    চুক্তি: কেবল ``resolved`` (এক HIGH প্রার্থী) গ্রহণ করে — ambiguous হলে
    কলার T2-র ``request_recipient_choice`` পথে যাবে (contacts_send টুল ঠিক
    তেমন route করে)। payload = preview (chosen endpoint + deep-link + message)
    — মানুষ ঠিক যা approve করবেন তা-ই রেকর্ডে থাকে।
    """
    if not str(actor_id or "").strip():
        raise ChoiceBridgeError("actor_id is required to request send approval.")
    if str((resolve_result or {}).get("status") or "") != "resolved":
        raise ChoiceBridgeError(
            "send approval is only for a resolved (single HIGH) candidate — "
            "ambiguous results must go through request_recipient_choice."
        )
    chosen = ((resolve_result or {}).get("candidates") or [{}])[0]
    from core.services.contacts.send_bridge import build_send_preview

    preview = build_send_preview(action, chosen, message)
    hitl = _resolve_engine(engine)

    record_id = f"{TARGET_PREFIX}send:{uuid4().hex[:12]}"
    payload = dict(preview)
    payload["chosen"] = None  # fail-closed seed — preview approve-ও chosen ছাড়া চলবে না
    hitl.suspend_for_approval(
        record_id,
        payload,
        ttl_seconds=ttl_seconds if ttl_seconds is not None else CHOICE_TTL_SECONDS,
        tenant_id=tenant_id,
    )
    token = issue_resume_token(hitl, record_id, str(actor_id), ttl_seconds=ttl_seconds)
    logger.info(f"[contacts-hitl] send preview suspended: {record_id} (action={preview['action']})")
    return {
        "record_id": record_id,
        "resume_token": token,
        "preview": preview,
        "needs_choices": False,
    }


def submit_send_approval(
    record_id: str,
    token: str,
    *,
    engine: Any | None = None,
) -> dict[str, Any]:
    """Preview-অনুমোদন → টোকেন-খরচ → approve → contacts/send: executor (deep-link)।

    প্রার্থী-যাচাইয়ের প্রশ্ন এখানে নেই (preview-তে প্রার্থী একজনই, T1 নির্ধারিত) —
    টোকেন খরচ করে সরাসরি approve; executor fail-closed যাচাই করে chosen আছে
    কি না। সৎ ফল: ``{record_id, execution_status, chosen(deep-link), actor_id}``।
    """
    hitl = _resolve_engine(engine)
    actor_id = consume_resume_token(hitl, str(record_id or ""), str(token or ""))

    fresh = hitl.get_pending_approval(str(record_id))
    if not fresh:
        raise ChoiceBridgeError(f"send approval record {record_id!r} vanished before submission.")
    recipient = dict((fresh.get("payload") or {}).get("recipient") or {})
    return _inject_chosen_and_approve(
        hitl,
        str(record_id),
        actor_id,
        {
            "id": str(recipient.get("id") or ""),
            "name": str(recipient.get("name") or ""),
            "endpoint": dict(recipient.get("endpoint") or {}),
        },
        fresh.get("tenant_id"),
    )
