#!/usr/bin/env python3
"""TelDrive (Telegram Bot API) archive uploader — shared by CI log cleanup and git-bundle backups.

বাংলা মন্তব্য:
  GitHub থেকে কিছু মোছার আগে (workflow logs) বা history squash-এর আগে (git bundle) আর্কাইভটি
  TelDrive চ্যানেলে আপলোড হয়। আপলোড নিশ্চিত (Telegram `ok: true` + message_id) হলেই কেবল কলার
  ডিলিট/স্কোয়াশ করতে পারে — fail-closed। শুধু stdlib (urllib) — CI-তে অতিরিক্ত dependency নেই।
  Bot API-এর ৫০ MB সীমার জন্য বড় ফাইল ৪৫ MB পার্টে ভাগ হয় (`.part01`…); লোকাল Bot API সার্ভার
  থাকলে TELEGRAM_API_BASE দিয়ে বড় সীমা ব্যবহার করা যায়। TELDRIVE_ENCRYPTION_KEY থাকলে
  (এবং `cryptography` ইনস্টল থাকলে) Fernet দিয়ে এনক্রিপ্ট করে `.enc` যোগ হয়।

Env: TELDRIVE_BOT_TOKEN | TELEGRAM_BOT_TOKEN, TELDRIVE_CHAT_ID | TELEGRAM_CHAT_ID,
     TELEGRAM_API_BASE (default https://api.telegram.org), TELDRIVE_ENCRYPTION_KEY (optional).
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from pathlib import Path

PART_BYTES = 45 * 1024 * 1024
Sender = Callable[[str, bytes, str], dict]


class TelDriveError(RuntimeError):
    """আপলোড নিশ্চিত হয়নি — কলার কিছুই মুছবে না।"""


def _env(*names: str) -> str:
    for name in names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return ""


def is_configured() -> bool:
    """বাংলা: আর্কাইভ লেখা সম্ভব কি না — *এবং* এনক্রিপশন কী থাকলে লাইব্রেরিও লাগবে।

    আগে শুধু token+chat_id দেখা হতো, ফলে `TELDRIVE_ENCRYPTION_KEY` সেট থাকলেও
    `cryptography` ইনস্টল না থাকলে janitor "configured" ভেবে এগোত, তারপর
    `maybe_encrypt` ব্যর্থ হয়ে fail-closed-এ আটকে যেত — কিন্তু ততক্ষণে স্ক্যানের
    পুরো খরচ হয়ে গেছে। এখন এখানেই আগেভাগে ধরা পড়ে।
    """
    if not (_env("TELDRIVE_BOT_TOKEN", "TELEGRAM_BOT_TOKEN")
            and _env("TELDRIVE_CHAT_ID", "TELEGRAM_CHAT_ID")):
        return False
    if _env("TELDRIVE_ENCRYPTION_KEY"):
        try:
            import cryptography.fernet  # noqa: F401 — উপস্থিতি যাচাই
        except ImportError:
            return False
    return True


def maybe_encrypt(data: bytes) -> tuple[bytes, str]:
    """বাংলা: কী থাকলে Fernet এনক্রিপশন; কী থাকলেও লাইব্রেরি না থাকলে fail-closed (প্লেইন আপলোড নয়)।"""
    key = _env("TELDRIVE_ENCRYPTION_KEY")
    if not key:
        return data, ""
    try:
        from cryptography.fernet import Fernet
    except ImportError as exc:
        raise TelDriveError("TELDRIVE_ENCRYPTION_KEY set but `cryptography` is not installed") from exc
    fernet = Fernet(base64.urlsafe_b64encode(hashlib.sha256(key.encode()).digest()))
    return fernet.encrypt(data), ".enc"


def _multipart(fields: dict[str, str], filename: str, payload: bytes) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    parts: list[bytes] = []
    for name, value in fields.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
        )
    parts.append(
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="document"; filename="{filename}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        ).encode()
        + payload
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def telegram_send_document(filename: str, payload: bytes, caption: str) -> dict:
    token = _env("TELDRIVE_BOT_TOKEN", "TELEGRAM_BOT_TOKEN")
    chat_id = _env("TELDRIVE_CHAT_ID", "TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        raise TelDriveError("TelDrive not configured (TELDRIVE_/TELEGRAM_ BOT_TOKEN + CHAT_ID)")
    base = _env("TELEGRAM_API_BASE") or "https://api.telegram.org"
    body, ctype = _multipart({"chat_id": chat_id, "caption": caption[:1000]}, filename, payload)
    target_url = f"{base}/bot{token}/sendDocument"
    if not target_url.startswith(("https://", "http://")):
        raise TelDriveError("Invalid Telegram API URL scheme")
    req = urllib.request.Request(
        target_url, data=body, method="POST", headers={"Content-Type": ctype}
    )
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:  # nosec B310 - scheme validated above
            result = json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        # বাংলা: টোকেন URL-এ থাকে — এরর মেসেজে URL/টোকেন কখনো ছাপা হয় না।
        raise TelDriveError(f"Telegram sendDocument HTTP {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise TelDriveError(f"Telegram sendDocument failed: {type(exc).__name__}") from None
    if not result.get("ok") or not (result.get("result") or {}).get("message_id"):
        raise TelDriveError(f"Telegram rejected upload: {result.get('description', 'unknown')}")
    return result["result"]


def upload_bytes(
    data: bytes,
    filename: str,
    caption: str,
    *,
    sender: Sender | None = None,
    part_bytes: int = PART_BYTES,
) -> list[dict]:
    """বাংলা: (ঐচ্ছিক এনক্রিপশনের পর) ডেটা পার্টে ভাগ করে আপলোড; প্রতিটি পার্টের রসিদ ফেরত দেয়।"""
    send = sender or telegram_send_document
    blob, suffix = maybe_encrypt(data)
    digest = hashlib.sha256(blob).hexdigest()
    chunks = [blob[i : i + part_bytes] for i in range(0, len(blob), part_bytes)] or [b""]
    receipts: list[dict] = []
    for idx, chunk in enumerate(chunks, start=1):
        name = f"{filename}{suffix}" + (f".part{idx:02d}" if len(chunks) > 1 else "")
        note = f"{caption}\nsha256={digest} part={idx}/{len(chunks)} bytes={len(blob)}"
        result = send(name, chunk, note)
        receipts.append({"file": name, "message_id": result.get("message_id"), "sha256": digest})
    return receipts


def upload_file(path: str | Path, caption: str, *, sender: Sender | None = None) -> list[dict]:
    file_path = Path(path)
    return upload_bytes(file_path.read_bytes(), file_path.name, caption, sender=sender)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("path")
    parser.add_argument("--caption", default="SupremeAI TelDrive archive")
    args = parser.parse_args(argv)
    try:
        receipts = upload_file(args.path, args.caption)
    except TelDriveError as exc:
        print(f"::error::TelDrive upload failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(receipts, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
