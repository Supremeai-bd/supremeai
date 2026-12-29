"""Durable content-addressed attachment store (dsh `attachment/`-এর ধারণা)।

একই content = একই id (sha256), dedup স্বয়ংক্রিয়। Integrity যাচাই: পড়ার সময়
hash মিলিয়ে দেখা। Spill storage-এর file backend-ও এখানেই বসতে পারে।

SupremeAI-এ বাস্তব জায়গা: core/storage/ (spill-এর স্থায়ী backing হিসেবে)।
"""

from __future__ import annotations

# --- SupremeAI feature-flag pattern (agent_tool_policy-এর মতো: surface-এ flag চেক। ২০২৬-১২-২৯ audit P1 triage: default ON — শুধু explicit "0/false/no/off" বন্ধ করে) ---
import os as _os

FEATURE_FLAG = "SUPREMEAI_ATTACHMENTS_ENABLED"


def _feature_enabled() -> bool:
    return _os.environ.get(FEATURE_FLAG, "").strip().lower() not in ("0", "false", "no", "off")

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path


@dataclass
class AttachmentMeta:
    attachment_id: str
    mime_type: str
    size_bytes: int
    deduplicated: bool = False


class IntegrityError(RuntimeError):
    pass


class FileAttachmentStore:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _paths(self, attachment_id: str) -> tuple[Path, Path]:
        # id থেকে তৈরি path — path traversal অসম্ভব (id শুধু hex)
        safe = "".join(c for c in attachment_id if c in "0123456789abcdef")
        return self.root / "blobs" / safe[:2] / safe, self.root / "meta" / f"{safe}.json"

    def put(self, content: bytes, mime_type: str = "application/octet-stream") -> AttachmentMeta:
        aid = hashlib.sha256(content).hexdigest()
        blob, meta_path = self._paths(aid)
        if blob.exists():
            return AttachmentMeta(aid, mime_type, len(content), deduplicated=True)
        blob.parent.mkdir(parents=True, exist_ok=True)
        meta_path.parent.mkdir(parents=True, exist_ok=True)
        blob.write_bytes(content)
        meta_path.write_text(json.dumps(
            {"id": aid, "mime_type": mime_type, "size_bytes": len(content)}, ensure_ascii=False),
            encoding="utf-8")
        return AttachmentMeta(aid, mime_type, len(content))

    def get(self, attachment_id: str) -> bytes:
        blob, _ = self._paths(attachment_id)
        data = blob.read_bytes()  # না থাকলে FileNotFoundError propagate হয়
        actual = hashlib.sha256(data).hexdigest()
        if actual != "".join(c for c in attachment_id if c in "0123456789abcdef"):
            raise IntegrityError(f"attachment {attachment_id} corrupt: hash mismatch")
        return data

    def meta(self, attachment_id: str) -> dict:
        _, meta_path = self._paths(attachment_id)
        return json.loads(meta_path.read_text(encoding="utf-8"))

    def exists(self, attachment_id: str) -> bool:
        blob, _ = self._paths(attachment_id)
        return blob.exists()
