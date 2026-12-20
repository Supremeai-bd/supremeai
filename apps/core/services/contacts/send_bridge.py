"""core/services/contacts/send_bridge.py — deterministic send/call bridge (T3).

বাংলা (প্ল্যান §T3): চূড়ান্ত send/call = **irreversible → R2** (preview +
মানব-অনুমোদন বাধ্যতামূলক)। নির্বাহ-অর্ধ হলো **deterministic deep-link
নির্মাণ** — Web/PWA শূন্য-সেটআপ দরজা (`tel:`, `https://wa.me/…`, `mailto:`),
APK হলে native dialer ওই লিংকই খোলে। ব্যাকএন্ড কখনো নিজে ডায়াল/পাঠায় না —
সেটাই সৎ সীমা (0% ব্যান-রিস্ক, কোনো unofficial API নয়)।

চুক্তি: pure function — কোনো network, কোনো LLM; ভাঙা endpoint/message হলে
সৎ ValueError, গেস নয়।
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

#: সমর্থিত action → endpoint type ম্যাপ।
SUPPORTED_ACTIONS = ("call", "whatsapp", "mail")

_DIGITS_RE = re.compile(r"\D+")


def _clean_phone(value: str) -> str:
    digits = _DIGITS_RE.sub("", str(value or ""))
    if not 7 <= len(digits) <= 15:
        raise ValueError(
            f"phone endpoint must contain 7–15 digits after normalization, got {str(value or '')!r}"
        )
    return digits


def _clean_mail(value: str) -> str:
    mail = str(value or "").strip()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", mail):
        raise ValueError(f"mail endpoint is not a valid address: {mail!r}")
    return mail


def build_deep_link(action: str, endpoint: dict[str, Any], message: str = "") -> dict[str, Any]:
    """action + endpoint → deterministic deep-link payload (preview + dispatch দুটোতেই ব্যবহৃত)।

    ফেরত: ``{url, scheme, action, honest_note}``। অচেনা action বা ভাঙা
    endpoint = সৎ ValueError — কোনো best-effort বানানো লিংক নয়।
    """
    clean_action = str(action or "").strip().lower()
    if clean_action not in SUPPORTED_ACTIONS:
        raise ValueError(f"action must be one of {SUPPORTED_ACTIONS}, got {action!r}")
    etype = str((endpoint or {}).get("type") or "").strip().lower()
    evalue = str((endpoint or {}).get("value") or "").strip()

    if clean_action in ("call", "whatsapp"):
        if etype != "phone":
            raise ValueError(f"{clean_action} needs a phone endpoint, got type={etype!r}")
        digits = _clean_phone(evalue)
        if clean_action == "call":
            url = f"tel:+{digits}"
            scheme = "tel"
        else:
            wa_message = f"?text={quote(str(message or ''), safe='')}" if str(message or "").strip() else ""
            url = f"https://wa.me/{digits}{wa_message}"
            scheme = "wa.me"
    else:  # mail
        if etype != "mail":
            raise ValueError(f"mail action needs a mail endpoint, got type={etype!r}")
        address = _clean_mail(evalue)
        subject = quote("SupremeAI", safe="")
        body = quote(str(message or ""), safe="")
        url = f"mailto:{address}?subject={subject}&body={body}"
        scheme = "mailto"

    return {
        "url": url,
        "scheme": scheme,
        "action": clean_action,
        "honest_note": (
            "deep-link only — the client device opens it (web: tel/wa.me/mailto; "
            "APK: native dialer). The backend never dials or sends by itself."
        ),
    }


def build_send_preview(
    action: str,
    chosen: dict[str, Any],
    message: str = "",
) -> dict[str, Any]:
    """অনুমোদনের জন্য preview payload — chosen endpoint + deep-link + message।

    R2-চুক্তি: মানুষ যা approve করবেন তা-ই ঠিক এখানে দেখা যাবে (গেস নেই)।
    প্রার্থী দুই রূপই গ্রহণ করে: resolver-এর ফল (``endpoints`` তালিকা → প্রথমটি)
    অথবা T2-র chosen রূপ (``endpoint`` একক dict)।
    """
    endpoint = (chosen or {}).get("endpoint")
    if not isinstance(endpoint, dict) or not endpoint:
        endpoint = next(iter((chosen or {}).get("endpoints") or []), {})
    link = build_deep_link(action, endpoint, message)
    return {
        "type": "send_preview",
        "action": link["action"],
        "recipient": {
            "id": str((chosen or {}).get("id") or ""),
            "name": str((chosen or {}).get("name") or ""),
            "endpoint": dict(endpoint),
        },
        "message": str(message or ""),
        "deep_link": link,
    }
