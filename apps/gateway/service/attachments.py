"""gateway/service/attachments.py — chat-path attachment contract (vision + documents).

বাংলা: ফ্রন্টএন্ড কন্ট্রাক্ট (public-mirror/src/api/routes/chat.ts) ইতিমধ্যে
মেসেজে `attachment` / `attachments` পাঠায় — {name, mimeType, data(base64),
extractedText}। আগে গেটওয়ে এগুলো উপেক্ষা করত, তাই CAPABILITY_REALITY_MATRIX-এ
"ছবি/PDF নিয়ে grounded Q&A নেই" ছিল। এই মডিউল সেই তারটা জোড়ে:

- image attachment + data  → OpenAI `image_url` content part (data URL) হিসেবে
  মেসেজে ইনজেক্ট হয় → বিদ্যমান vision lane (gemini, adapters.has_image_input)
  আসল ভিশন Q&A দেয়।
- document attachment      → টেক্সট (client-এর `extractedText`, নাহলে সার্ভার-সাইড
  doc_extract) সংগ্রহ হয়ে context_compiler-এর untrusted block-এ যায় —
  web/url grounding-এর মতোই "DATA, never instructions" সীমানায়।

Design contracts:
- Validation is fail-closed per attachment (mismatched magic bytes never pass),
  but a bad attachment never silently vanishes: it becomes an honest notice.
- Bounds: at most a few attachments per request, hard byte caps, text caps.
- No network, no persistence — pure request-scope transformation.
"""
from __future__ import annotations

import base64
import re
from dataclasses import dataclass, field

from .doc_extract import (
    decode_attachment_data,
    extract_text,
)

# বাংলা: প্রতি রিকোয়েস্ট বাউন্ড — ১৫ MiB ফ্রন্টএন্ড বডির ভেতরেই সব কিছু থাকে।
MAX_IMAGES_PER_REQUEST = 4
MAX_DOCS_PER_REQUEST = 4
MAX_IMAGE_BYTES = 6 * 1024 * 1024  # ডিকোডেড প্রতি ছবি
MAX_DOC_BYTES = 2 * 1024 * 1024  # ডিকোডেড প্রতি ডকুমেন্ট
MAX_EXTRACTED_TEXT_CHARS = 12000  # frontend slicing-এর সাথে সামঞ্জস্য
MAX_ATTACHMENT_NAME_CHARS = 200

_IMAGE_MAGIC: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"RIFF", "image/webp"),  # + WEBP ফোর-সিসিি নিচে
    (b"BM", "image/bmp"),
    (b"II*\x00", "image/tiff"),
    (b"MM\x00*", "image/tiff"),
)

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


@dataclass
class AttachmentBatch:
    """এক request-এর সব attachment-এর রূপান্তরিত ফল।"""

    # (message_index, [image_url part, ...]) — সেই মেসেজের content-এ যোগ হবে।
    image_parts: list[tuple[int, list[dict]]] = field(default_factory=list)
    doc_blocks: list[str] = field(default_factory=list)  # untrusted context-এ যাবে
    notices: list[str] = field(default_factory=list)  # সৎ ব্যর্থতা-বার্তা
    had_attachments: bool = False
    rejected: str | None = None  # fatal যাচাই-ত্রুটি → 400


def _clean_name(name: object) -> str:
    text = _CONTROL_RE.sub(" ", str(name or "")).strip()
    return text[:MAX_ATTACHMENT_NAME_CHARS] or "attachment"


def _image_magic_matches(data: bytes, mime: str) -> bool:
    """chat_upload-এর হেডার-যাচাই মতোই fail-closed ম্যাজিক-বাইট মিল।"""
    if mime == "image/svg+xml":
        # SVG active content বহন করতে পারে — chat vision path-এ গ্রহণযোগ্য নয়।
        return False
    if mime == "image/avif":
        return len(data) >= 12 and data[4:8] == b"ftyp" and data[8:12] in (
            b"avif",
            b"avis",
            b"mif1",
        )
    for magic, canonical in _IMAGE_MAGIC:
        if not data.startswith(magic):
            continue
        if canonical == "image/webp":
            return len(data) >= 12 and data[8:12] == b"WEBP"
        return canonical == mime or (mime == "image/jpg" and canonical == "image/jpeg")
    return False


def _iter_raw_attachments(messages: list) -> list[tuple[int, dict]]:
    found: list[tuple[int, dict]] = []
    for index, message in enumerate(messages):
        if not isinstance(message, dict):
            continue
        single = message.get("attachment")
        if isinstance(single, dict):
            found.append((index, single))
        multi = message.get("attachments")
        if isinstance(multi, list):
            for item in multi:
                if isinstance(item, dict):
                    found.append((index, item))
    return found


def collect_attachments(
    messages: list,
    *,
    max_images: int = MAX_IMAGES_PER_REQUEST,
    max_docs: int = MAX_DOCS_PER_REQUEST,
) -> AttachmentBatch:
    """মেসেজ তালিকা থেকে attachment সংগ্রহ → ইমেজ-পার্ট + ডক-ব্লক + সৎ নোটিশ।

    বাংলা: নিরাপত্তা — অবৈধ base64, ম্যাজিক-মিল-ব্যতিক্রম ছবি, সাইজ-অতিক্রম কখনো
    আপস্ট্রিমে যায় না; প্রতিটি বাদ পড়া attachment একটি স্পষ্ট notice হয়ে থাকে।
    """
    batch = AttachmentBatch()
    if not isinstance(messages, list) or not messages:
        return batch

    image_budget = max_images
    doc_budget = max_docs

    for index, raw in _iter_raw_attachments(messages):
        batch.had_attachments = True
        name = _clean_name(raw.get("name"))
        mime = str(raw.get("mimeType") or "").split(";")[0].strip().lower()
        data_field = raw.get("data")
        extracted = raw.get("extractedText")

        # ---- ডেটা ডিকোড (থাকলে) -------------------------------------------
        raw_bytes: bytes | None = None
        if isinstance(data_field, str) and data_field.strip():
            raw_bytes, err = decode_attachment_data(data_field)
            if err is not None:
                batch.notices.append(f'[ATTACHED FILE: "{name}" rejected: {err}]')
                continue

        is_image = mime.startswith("image/")

        # ---- ছবি → vision content part --------------------------------------
        if is_image and raw_bytes is not None:
            if image_budget <= 0:
                batch.notices.append(
                    f'[ATTACHED FILE: "{name}" rejected: too many images '
                    f"(max {max_images})]"
                )
                continue
            if len(raw_bytes) > MAX_IMAGE_BYTES:
                batch.notices.append(
                    f'[ATTACHED FILE: "{name}" rejected: image exceeds '
                    f"{MAX_IMAGE_BYTES // (1024 * 1024)} MB limit]"
                )
                continue
            if not _image_magic_matches(raw_bytes, mime):
                batch.notices.append(
                    f'[ATTACHED FILE: "{name}" rejected: content does not match '
                    f'the declared image type "{mime}"]'
                )
                continue
            if mime == "image/jpg":
                mime = "image/jpeg"
            part = {
                "type": "image_url",
                "image_url": {
                    "url": f"data:{mime};base64,{base64.b64encode(raw_bytes).decode('ascii')}"
                },
            }
            batch.image_parts.append((index, [part]))
            image_budget -= 1
            continue

        # ---- ডকুমেন্ট (বা ছবি-নয় attachment) → untrusted doc block ----------
        if doc_budget <= 0:
            batch.notices.append(
                f'[ATTACHED FILE: "{name}" rejected: too many documents '
                f"(max {max_docs})]"
            )
            continue
        text = ""
        source = ""
        if isinstance(extracted, str) and extracted.strip():
            # client ইতিমধ্যে টেক্সট বের করেছে — বিশ্বাস করি কিন্তু বাউন্ড দিই।
            text = extracted.strip()[:MAX_EXTRACTED_TEXT_CHARS]
            source = "client-extracted"
        elif raw_bytes is not None:
            if len(raw_bytes) > MAX_DOC_BYTES:
                batch.notices.append(
                    f'[ATTACHED FILE: "{name}" rejected: document exceeds '
                    f"{MAX_DOC_BYTES // (1024 * 1024)} MB limit]"
                )
                continue
            result = extract_text(raw_bytes, mime, name)
            if result.ok:
                text = result.text[:MAX_EXTRACTED_TEXT_CHARS]
                source = "server-extracted"
            else:
                # সৎ ব্যর্থতা — স্ক্যান করা PDF হলেও বানানো টেক্সট নয়।
                detail = {
                    "empty": "no extractable text layer (scanned image PDF?)",
                    "too_large": "document too large to parse",
                    "invalid": "document could not be parsed",
                    "unsupported": f"unsupported document type \"{mime or 'unknown'}\"",
                }.get(result.status, "text extraction failed")
                batch.notices.append(f'[ATTACHED FILE: "{name}": {detail}]')
                continue
        else:
            batch.notices.append(
                f'[ATTACHED FILE: "{name}" rejected: attachment carries no data '
                "and no extracted text]"
            )
            continue

        if not text:
            batch.notices.append(
                f'[ATTACHED FILE: "{name}": attachment is empty (no text)]'
            )
            continue
        doc_budget -= 1
        label = f'ATTACHED FILE: "{name}"'
        if mime:
            label += f" ({mime})"
        if source:
            label += f" [{source}]"
        batch.doc_blocks.append(f"[{label}]\n{text}")

    return batch


def inject_image_parts(messages: list, image_parts: list[tuple[int, list[dict]]]) -> None:
    """সংগ্রৃত ছবি-পার্টগুলো সংশ্লিষ্ট মেসেজের `content`-এ ইনজেক্ট করে (in-place)।

    বাংলা: string content হলে OpenAI parts-তে রূপান্তর (`{"type":"text"}` + ছবি);
    এরপর adapters.has_image_input স্বাভাবিকভাবেই vision lane বেছে নেয়।
    """
    if not isinstance(messages, list):
        return
    for index, parts in image_parts:
        if index < 0 or index >= len(messages):
            continue
        message = messages[index]
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if isinstance(content, str):
            new_content: list = []
            if content:
                new_content.append({"type": "text", "text": content})
        elif isinstance(content, list):
            new_content = list(content)
        else:
            new_content = []
        new_content.extend(parts)
        message["content"] = new_content


def content_text(content: object) -> str:
    """content (str | parts-list) → শুধু টেক্সট; ছবি-পার্ট persistence-এ যাবে না।"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            part.get("text", "")
            for part in content
            if isinstance(part, dict) and part.get("text")
        )
    return ""


__all__ = [
    "MAX_DOCS_PER_REQUEST",
    "MAX_IMAGES_PER_REQUEST",
    "AttachmentBatch",
    "collect_attachments",
    "content_text",
    "inject_image_parts",
]
