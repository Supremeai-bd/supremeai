"""core/services/devices/registry.py — device-session registry + sync contract (T5).

বাংলা (প্ল্যান §T5, owner runbook ধাপ ৩): APK bridge ↔ core sync contract।
সৎ ও fail-closed নীতি:

* ``register_device`` → ``pending_pairing`` + pairing code (ফ্রন্টএন্ড/ইউজার
  নিশ্চিত করলেই ``active`` — নিজে থেকে কেউ active হয় না);
* ``record_sync`` শুধু **active, owned** device গ্রহণ করে; ইভেন্ট-চ্যানেল
  বৈধতা একমাত্র উৎস inbox registry-র ``apk_bridge`` সেট (ai_chat/telegram/
  email server-side চ্যানেল — device দিয়ে আসে না);
* বাউন্ডেড সবকিছু: ব্যাচ ≤ 50 ইভেন্ট, টেক্সট ≤ 2000 chars, প্রতি device
  retained ≤ 200 ইভেন্ট (সৎ cap — অসীম কিছু নেই);
* storage = Firestore ``device_sessions`` collection; client inject-প্রাপ্ত —
  routes fail-closed 503 (hitl_admin-এর সেইম প্যাটার্ন), কোনো বানানো তথ্য নয়।
"""
from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timezone
from typing import Any

from core.services.inbox.registry import list_channels

DEVICE_COLLECTION = "device_sessions"

#: সৎ বাউন্ড — নীতিগতভাবে গুরুত্বপূর্ণ (DoS/অসীম-বৃদ্ধি প্রতিরোধ)।
MAX_EVENTS_PER_SYNC = 50
MAX_EVENT_TEXT_CHARS = 2000
MAX_EVENTS_RETAINED = 200

VALID_KINDS = ("notification", "reply")


class DeviceRegistryError(ValueError):
    """লাউড ব্যর্থতা — কলার সৎ বার্তা পায়, কোনো ভান নয়।"""


def _now() -> str:
    return datetime.now(UTC).isoformat()


def apk_bridge_channels() -> list[str]:
    """APK দরজা দিয়ে আসতে পারা চ্যানেল — একমাত্র উৎস inbox registry।"""
    return [c["id"] for c in list_channels() if c["status"] == "apk_bridge"]


def _device_id(user_id: str, platform: str, identity: str) -> str:
    digest = hashlib.sha256(f"{user_id}|{platform}|{identity}".encode()).hexdigest()
    return digest[:12]


def _doc(db: Any, device_id: str) -> Any:
    return db.collection(DEVICE_COLLECTION).document(device_id)


def register_device(
    db: Any,
    user_id: str,
    *,
    platform: str,
    label: str = "",
    app_version: str = "",
    public_key: str = "",
) -> dict[str, Any]:
    """ডিভাইস নিবন্ধন → pending_pairing + pairing code (সৎ অবস্থা)।

    একই user+platform+identity আবার নিলে deterministic device_id একই থাকে —
    app_version/label রিফ্রেশ হয়, নতুন pairing code জারি হয়, আগের status
    বজায় থাকে (downgrade নেই)।
    """
    clean_platform = str(platform or "").strip().lower()
    if clean_platform not in ("android",):
        raise DeviceRegistryError(
            f"unsupported platform {clean_platform!r} — the APK bridge is Android-only (OA-007)."
        )
    identity = str(public_key or "").strip() or str(label or "").strip() or clean_platform
    did = _device_id(str(user_id), clean_platform, identity)
    ref = _doc(db, did)
    existing = ref.get()
    prev = existing.to_dict() if getattr(existing, "exists", False) else None
    code = f"{secrets.randbelow(900000) + 100000}"
    doc: dict[str, Any] = {
        "device_id": did,
        "user_id": str(user_id),
        "platform": clean_platform,
        "label": str(label or "").strip(),
        "app_version": str(app_version or "").strip(),
        "public_key": str(public_key or "").strip(),
        "status": (prev or {}).get("status") or "pending_pairing",
        "pairing_code": code,
        "created_at": (prev or {}).get("created_at") or _now(),
        "updated_at": _now(),
        "last_sync": (prev or {}).get("last_sync"),
        "events": list((prev or {}).get("events") or []),
    }
    ref.set(doc)
    return {"device_id": did, "status": doc["status"], "pairing_code": code}


def _load_owned(db: Any, user_id: str, device_id: str) -> dict[str, Any]:
    snap = _doc(db, str(device_id)).get()
    data = snap.to_dict() if getattr(snap, "exists", False) else None
    if not data:
        raise DeviceRegistryError(f"device {device_id!r} not found.")
    if data.get("user_id") != str(user_id):
        raise DeviceRegistryError("device does not belong to the caller.")
    return data


def confirm_device(db: Any, user_id: str, device_id: str, *, code: str) -> dict[str, Any]:
    """ইউজার-নিশ্চিত pairing — সঠিক code ছাড়া কোনো ডিভাইস active হয় না।"""
    data = _load_owned(db, user_id, device_id)
    if str(data.get("pairing_code") or "") != str(code or "").strip():
        raise DeviceRegistryError("pairing code does not match — device stays pending_pairing.")
    if data.get("status") != "active":
        data["status"] = "active"
        data["updated_at"] = _now()
        _doc(db, str(device_id)).set(data)
    return {"device_id": str(device_id), "status": data["status"]}


def record_sync(db: Any, user_id: str, device_id: str, *, events: list[dict[str, Any]]) -> dict[str, Any]:
    """APK bridge ইভেন্ট-ব্যাচ গ্রহণ — fail-closed যাচাই + সৎ বাউন্ড।"""
    data = _load_owned(db, user_id, device_id)
    if data.get("status") != "active":
        raise DeviceRegistryError(
            "device is not active — complete user pairing (confirm) before syncing."
        )
    allowed = set(apk_bridge_channels())
    stored = list(data.get("events") or [])
    accepted = 0
    rejected: list[str] = []
    for ev in list(events or [])[:MAX_EVENTS_PER_SYNC]:
        channel = str((ev or {}).get("channel") or "").strip().lower()
        kind = str((ev or {}).get("kind") or "").strip().lower()
        text = str((ev or {}).get("text") or "")
        if channel not in allowed:
            rejected.append(f"channel {channel!r} is not an apk_bridge channel")
            continue
        if kind not in VALID_KINDS:
            rejected.append(f"kind {kind!r} invalid (expected notification|reply)")
            continue
        stored.append(
            {
                "channel": channel,
                "kind": kind,
                "text": text[:MAX_EVENT_TEXT_CHARS],
                "occurred_at": str((ev or {}).get("occurred_at") or ""),
                "received_at": _now(),
            }
        )
        accepted += 1
    stored = stored[-MAX_EVENTS_RETAINED:]
    data["events"] = stored
    data["last_sync"] = _now()
    data["updated_at"] = _now()
    _doc(db, str(device_id)).set(data)
    return {
        "accepted": accepted,
        "rejected": len(rejected),
        "reject_reasons": rejected[:10],
        "stored_total": len(stored),
        "channels": sorted({e["channel"] for e in stored}),
    }


def list_devices(db: Any, user_id: str) -> list[dict[str, Any]]:
    """কলারের ডিভাইসগুলো + সৎ status/last_sync (কোনো ভান নয়)।"""
    owned: list[dict[str, Any]] = []
    for snap in db.collection(DEVICE_COLLECTION).where("user_id", "==", str(user_id)).stream():
        data = snap.to_dict() if hasattr(snap, "to_dict") else dict(snap)
        if data.get("user_id") == str(user_id):
            owned.append(
                {
                    "device_id": data.get("device_id") or "",
                    "platform": data.get("platform") or "",
                    "label": data.get("label") or "",
                    "app_version": data.get("app_version") or "",
                    "status": data.get("status") or "pending_pairing",
                    "created_at": data.get("created_at") or "",
                    "last_sync": data.get("last_sync"),
                    "events_count": len(data.get("events") or []),
                }
            )
    owned.sort(key=lambda d: d.get("created_at") or "")
    return owned


def get_events(db: Any, user_id: str, device_id: str, *, limit: int = MAX_EVENTS_RETAINED) -> list[dict[str, Any]]:
    """নির্দিষ্ট ডিভাইসের সিঙ্ক-হওয়া ইভেন্ট — T4 inbox aggregation-এর পাঠপথ।"""
    data = _load_owned(db, user_id, device_id)
    return list((data.get("events") or [])[-max(1, min(int(limit), MAX_EVENTS_RETAINED)) :])
