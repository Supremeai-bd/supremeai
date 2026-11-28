"""core/services/contacts/store.py — JSON-file contact store (T1).

বাংলা: শূন্য-নতুন-ইনফ্রা কন্টাক্ট স্টোর — data-path env convention অনুসারে
(``SUPREMEAI_CONTACTS_PATH``, fallback ``data/contacts.json``; ফাইল-ভিত্তিক
path env-গুলো canonical registry-র বাইরে — ``SUPREMEAI_DATA_DIR`` প্রথা)।

T1-এ শুধু read পৃষ্ঠ (tool = lookup); mutation T-পরবর্তী ধাপে HITL-সাপেক্ষে।
``save_contacts`` তখনই কাজে লাগবে — atomic write (temp + os.replace)।
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

DEFAULT_STORE_FILENAME = "contacts.json"


def store_path() -> Path:
    """কনফিগারযোগ্য path: explicit env → SUPREMEAI_DATA_DIR → repo data/।"""
    explicit = os.getenv("SUPREMEAI_CONTACTS_PATH", "").strip()
    if explicit:
        return Path(explicit)
    data_dir = os.getenv("SUPREMEAI_DATA_DIR", "").strip()
    if data_dir:
        return Path(data_dir) / DEFAULT_STORE_FILENAME
    return Path.cwd() / "data" / DEFAULT_STORE_FILENAME


def load_contacts(path: Path | None = None) -> list[dict[str, Any]]:
    """সব কন্টাক্ট পড়া; ফাইল না থাকলে/ভাঙা হলে [] (fail-open, সৎ শূন্যতা)।"""
    p = Path(path) if path is not None else store_path()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except Exception:  # noqa: BLE001 — ভাঙা স্টোর চ্যাট-ফল ভাঙবে না; শূন্য মানে "কেউ নেই"
        return []
    if isinstance(raw, dict):
        raw = raw.get("contacts") or []
    if not isinstance(raw, list):
        return []
    return [c for c in raw if isinstance(c, dict)]


def contacts_for_owner(owner_user_id: str, path: Path | None = None) -> list[dict[str, Any]]:
    """Owner-scoped পড়া — owner_user_id খালি হলে সব (single-owner deploy প্রথা)।"""
    contacts = load_contacts(path)
    if not owner_user_id:
        return contacts
    return [c for c in contacts if str(c.get("owner_user_id") or "") == owner_user_id]


def save_contacts(contacts: list[dict[str, Any]], path: Path | None = None) -> int:
    """Atomic লেখা — T-mutation ধাপের জন্য; ফেরত দেয় সংরক্ষিত সংখ্যা।"""
    p = Path(path) if path is not None else store_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"contacts": list(contacts or [])}, ensure_ascii=False, indent=2)
    fd, tmp_name = tempfile.mkstemp(dir=str(p.parent), prefix=".contacts-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        os.replace(tmp_name, p)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return len(contacts or [])
