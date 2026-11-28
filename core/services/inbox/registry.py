"""core/services/inbox/registry.py — honest multi-channel registry (T4).

বাংলা (প্ল্যান §৩: Universal Inbox): প্রতিটি চ্যানেলের স্ট্যাটাস = বাস্তব
config-presence থেকে (env/secret)। চুক্তি:

* ``live``          — চ্যানেলটি কাজ করে (send/read surface আছে);
* ``not_configured``— env/secret অনুপস্থিত — সৎ অবস্থা, ভান নেই;
* ``apk_bridge``    — personal channel; web-এ official API নেই, দরজা =
                      Android APK (NotificationListenerService + RemoteInput,
                      OA-007) — unofficial scraping কখনোই নয়।

কোনো mutation, কোনো network probe — pure env reading।
"""
from __future__ import annotations

import os
from typing import Any


#: চ্যানেল-বর্ণনা ধারক — সৎ ফিল্ডসহ।
def _channel(
    channel_id: str,
    label: str,
    status: str,
    *,
    configured: bool,
    storage: bool,
    send: bool,
    note: str,
) -> dict[str, Any]:
    return {
        "id": channel_id,
        "label": label,
        "status": status,
        "configured": configured,
        "has_storage": storage,
        "can_send": send,
        "note": note,
    }


def _telegram_configured() -> bool:
    return bool(
        os.getenv("TELEGRAM_BOT_TOKEN", "").strip() and os.getenv("ADMIN_TELEGRAM_CHAT_ID", "").strip()
    )


def _email_configured() -> bool:
    return bool(os.getenv("RESEND_API_KEY", "").strip())


def list_channels() -> list[dict[str, Any]]:
    """সব registry-চ্যানেল + সৎ স্ট্যাটাস (প্রতিবার বাস্তব config পড়ে)।"""
    telegram_on = _telegram_configured()
    email_on = _email_configured()
    return [
        _channel(
            "ai_chat",
            "AI Chat (web + voice)",
            "live",
            configured=True,
            storage=True,
            send=False,
            note="Conversations persist via the ai_memory projection.",
        ),
        _channel(
            "telegram",
            "Telegram",
            "live" if telegram_on else "not_configured",
            configured=telegram_on,
            storage=False,
            send=telegram_on,
            note="Set TELEGRAM_BOT_TOKEN + ADMIN_TELEGRAM_CHAT_ID; threads are not stored in the inbox projection yet.",
        ),
        _channel(
            "email",
            "Email (Resend)",
            "live" if email_on else "not_configured",
            configured=email_on,
            storage=False,
            send=email_on,
            note="Set RESEND_API_KEY (+ RESEND_FROM_EMAIL); threads are not stored in the inbox projection yet.",
        ),
        _channel(
            "whatsapp",
            "WhatsApp",
            "apk_bridge",
            configured=False,
            storage=False,
            send=False,
            note="Personal channel — connects only via the Android APK door (NotificationListenerService + RemoteInput, OA-007). No unofficial API/scraping.",
        ),
        _channel(
            "messenger",
            "Messenger",
            "apk_bridge",
            configured=False,
            storage=False,
            send=False,
            note="Personal channel — connects only via the Android APK door (OA-007).",
        ),
        _channel(
            "instagram",
            "Instagram",
            "apk_bridge",
            configured=False,
            storage=False,
            send=False,
            note="Personal channel — connects only via the Android APK door (OA-007).",
        ),
        _channel(
            "phone",
            "Phone / SMS",
            "apk_bridge",
            configured=False,
            storage=False,
            send=False,
            note="Call/SMS deep-links are produced by the T3 send bridge after R2 approval; real dialing happens on the device (web tel:/wa.me or APK dialer).",
        ),
    ]


def channels_with_storage() -> list[str]:
    """বর্তমানে inbox aggregation-এ যাদের thread-storage আছে — আজ কেবল ai_chat।"""
    return [c["id"] for c in list_channels() if c["has_storage"]]


def summarize() -> dict[str, Any]:
    """এক-কল summary — routes দুটির মাঝামাঝি payload।"""
    channels = list_channels()
    return {
        "channels": channels,
        "storage_coverage": channels_with_storage(),
        "live_count": sum(1 for c in channels if c["status"] == "live"),
        "note": (
            "Statuses are read from real configuration every call — an absent "
            "env var is reported honestly as not_configured, never faked."
        ),
    }
