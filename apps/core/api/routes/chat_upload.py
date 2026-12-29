import asyncio
import io
import json
import os
import re
import uuid
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from api.deps import get_current_user_token
from core.monitoring.logging_config import logger
from database.supabase_client import get_db

router = APIRouter(
    prefix="/api/chat/upload",
    tags=["Chat Upload"],
    dependencies=[Depends(get_current_user_token)],
)

# Upload directory — relative to the backend root
UPLOAD_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)

# বাংলা মন্তব্য (issue #2708 Finding #8): user_id JWT-এর `sub` claim থেকে আসে —
# issuer অদ্ভুত sub দিলে (যেমন `../` দিয়ে শুরু) পুরনো
# `os.path.join(UPLOAD_DIR, user_id[:8])` পাথে path traversal সম্ভব ছিল।
# এই fail-closed helper একক SSOT: (১) sub-এর প্রথম ৮ অক্ষর hex/UUID-প্যাটার্ন
# যাচাই, (২) traversal-ক্যারেক্টার (`/`, `\`, `.`) নিষিদ্ধ, (৩) resolve
# containment গেট — UPLOAD_DIR-এর বাইরে গেলে 400। বৈধ UUID sub-এর আচরণ
# অপরিবর্তিত (backward-compatible); কখনো নীরবে পাস করে না (fail-loud মতবাদ)।
_DIR_SEGMENT_RE = re.compile(r"^[0-9a-fA-F]{8}$")
_SAFE_SUB_RE = re.compile(r"^[A-Za-z0-9_-]{1,8}$")


def _safe_user_dir(user_id: str) -> str:
    """UPLOAD_DIR/<sub[:8]> ফোল্ডার ফেরত দেয়; বৈধ না হলে fail-closed 400.

    বাংলা: sub-এর প্রথম ৮ অক্ষর হয় hex/UUID-প্যাটার্নে হতে হবে নয়তো শুধু
    path-safe অক্ষরে ([A-Za-z0-9_-]); তারপর resolve-containment যাচাই —
    UPLOAD_DIR-এর বাইরে গেলে 400। symlink/aliasing-এও দ্বিতীয় স্তর হিসেবে কাজ করে।
    """
    if not isinstance(user_id, str) or not user_id:
        raise HTTPException(status_code=400, detail="Invalid subject claim")
    segment = user_id[:8]
    if not (_DIR_SEGMENT_RE.match(segment) or _SAFE_SUB_RE.match(segment)):
        raise HTTPException(status_code=400, detail="Invalid subject claim")
    base_str = os.path.realpath(UPLOAD_DIR)
    fullpath = os.path.normpath(os.path.join(base_str, segment))
    if not fullpath.startswith(base_str + os.sep):
        raise HTTPException(status_code=400, detail="Invalid subject claim")
    return fullpath

# Allowed MIME types and their file extensions
# বাংলা (issue #618 ফলো-আপ, CAPABILITY_REALITY_MATRIX §3.10): ছবির পাশাপাশি
# ডকুমেন্ট (PDF/DOCX/text) — প্রতিটি টাইপের fail-closed সিগনেচার-চেক আছে
# (guards: core/tests/api/test_chat_upload_header_validation.py)।
ALLOWED_MIME_TYPES: dict[str, str] = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/svg+xml": ".svg",
    "image/bmp": ".bmp",
    "image/tiff": ".tiff",
    "image/avif": ".avif",
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "text/plain": ".txt",
    "text/markdown": ".md",
    "text/csv": ".csv",
    "application/json": ".json",
}

MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MB — বড় ডকুমেন্টের জন্য যথেষ্ট

# In-memory registry of uploaded files (attachment_id -> metadata)
# Audit B-10 fix (2026-09-17): bounded — entries are removed via explicit
# DELETE, but the dict itself used to grow without limit per process.
# Sidecar metadata files persist on disk regardless, so eviction here only
# drops the in-memory mirror of the oldest entries.
_MAX_UPLOAD_ENTRIES = 500
_uploads: dict[str, dict] = {}


def _prune_uploads() -> None:
    while len(_uploads) > _MAX_UPLOAD_ENTRIES:
        oldest = next(iter(_uploads))
        _uploads.pop(oldest, None)


# ---------- Pydantic Schemas ----------


class AttachmentResponse(BaseModel):
    attachment_id: str
    url: str
    name: str
    size: int
    mime_type: str


# ---------- Helpers ----------


def _mime_to_ext(mime: str) -> str | None:
    """Return the canonical file extension for a MIME type, or None."""
    return ALLOWED_MIME_TYPES.get(mime)


def _get_attachment_url(attachment_id: str) -> str:
    """Return the API URL to serve the uploaded file."""
    return f"/api/chat/upload/{attachment_id}"


def _validate_image_header(content: bytes, mime_type: str) -> bool:
    """Fail-closed header validation for every allowed upload type.

    বাংলা: ছবি = ম্যাজিক বাইট, ডকুমেন্ট = PDF-সিগনেচার / ZIP-স্ট্রাকচার /
    UTF-8-ডিকোডেবিলিটি — ঘোষিত MIME-এর সাথে বাইট না মিললে বাতিল। কোনো
    অজানা টাইপ কখনো ``True`` ফেরত দেয় না (audit item ⑭ অবশিষ্টাংশ)।
    """
    if len(content) < 4:
        return False
    header = content[:8]
    if mime_type == "image/png" and header[:4] == b"\x89PNG":
        return True
    if mime_type == "image/jpeg" and header[:2] == b"\xff\xd8":
        return True
    if mime_type == "image/gif" and header[:6] in (b"GIF87a", b"GIF89a"):
        return True
    if mime_type == "image/webp" and header[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return True
    if mime_type == "image/svg+xml":
        try:
            import defusedxml.ElementTree as ET
        except ImportError:
            # Fail closed: never validate SVG with a billion-laughs-capable
            # parser. If defusedxml is missing, SVG uploads are rejected.
            return False

        try:
            tree = ET.fromstring(content)
        except Exception:
            logger.debug("_validate_image_header: exception suppressed", exc_info=True)
            return False
        for elem in list(tree.iter()):
            tag_name = elem.tag.split("}")[-1].lower() if "}" in elem.tag else elem.tag.lower()
            if tag_name in ("script", "foreignobject"):
                return False
            for attr in list(elem.attrib.keys()):
                attr_name = attr.split("}")[-1].lower() if "}" in attr else attr.lower()
                if attr_name.startswith("on"):
                    return False
        return True
    # BMP starts with "BM"
    if mime_type == "image/bmp" and header[:2] == b"BM":
        return True
    # AVIF is ISO-BMFF: a 4-byte box size, then the 'ftyp' box type, then the major brand.
    if mime_type == "image/avif" and len(content) >= 12 and content[4:8] == b"ftyp":
        brand = content[8:12]
        return brand in (b"avif", b"avis", b"mif1")
    # TIFF: little-endian "II*\x00" or big-endian "MM\x00*".
    if mime_type == "image/tiff":
        return header[:4] in (b"II*\x00", b"MM\x00*")

    # ── ডকুমেন্ট (issue #618 ফলো-আপ) — fail-closed সিগনেচার-চেক ──────────────
    # PDF: "%PDF-" ম্যাজিক বাইট
    if mime_type == "application/pdf":
        return content[:5] == b"%PDF-"
    # DOCX: ZIP কন্টেইনার, ভেতরে word/document.xml থাকতেই হবে
    if mime_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
        if content[:4] != b"PK\x03\x04":
            return False
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as zf:
                names = zf.namelist()
        except zipfile.BadZipFile:
            return False
        return "word/document.xml" in names
    # টেক্সট-ভিত্তিক: NUL-মুক্ত + বৈধ UTF-8 (বাইনারি ছদ্মবেশ বন্ধ)
    if mime_type in ("text/plain", "text/markdown", "text/csv"):
        if b"\x00" in content:
            return False
        try:
            content.decode("utf-8")
        except UnicodeDecodeError:
            return False
        return True
    # JSON: NUL-মুক্ত + সত্যিকারের JSON পার্স হতে হবে
    if mime_type == "application/json":
        if b"\x00" in content:
            return False
        try:
            json.loads(content)
        except (ValueError, UnicodeDecodeError):
            return False
        return True

    # Fail closed (audit item ⑭ residual, 2026-11-24): an unknown/unhandled MIME
    # type used to fall through to ``return True`` ("some formats vary"), which
    # made every type outside the branches above a free pass — the exact class of
    # bug the header checks exist to stop. A type that reaches this line is
    # either newly added to ALLOWED_MIME_TYPES without a signature check or is
    # simply unsupported; both must be rejected until a check is written.
    logger.warning(
        "Rejecting chat upload: no header validation implemented for MIME type %r",
        mime_type,
    )
    return False


# ---------- Routes ----------


@router.post("/", response_model=AttachmentResponse)
async def upload_chat_image(
    file: UploadFile = File(..., description="Chat file to upload — image or document (max 10MB)"),
    user: dict = Depends(get_current_user_token),
):
    """Upload a chat attachment (image or document) for use in chat messages.

    বাংলা: ছবি (vision Q&A) ও ডকুমেন্ট (PDF/DOCX/text — grounding) — দুই ধরনের
    ফাইলই গ্রহণ করা হয়; প্রতিটির fail-closed সিগনেচার-চেক আছে। ভ্যালিডেশন,
    ডিস্ক-স্টোর ও মেটাডেটা রিটার্ন হয় chat message payload-এ ব্যবহারের জন্য।
    """
    user_id = user.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid token")

    # Validate MIME type
    mime_type = file.content_type or ""
    ext = _mime_to_ext(mime_type)
    if ext is None:
        raise HTTPException(
            status_code=415,
            detail=f"Unsupported file type: {mime_type}. Allowed: {', '.join(sorted(ALLOWED_MIME_TYPES.keys()))}",
        )

    # Read and validate size
    content = await file.read()
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=413,
            detail=f"File too large ({len(content)} bytes). Maximum allowed: {MAX_FILE_SIZE} bytes (10MB).",
        )

    if len(content) == 0:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    # Validate image header to catch disguised files
    if not _validate_image_header(content, mime_type):
        raise HTTPException(
            status_code=400,
            detail="File content does not match the declared MIME type.",
        )

    # Generate a unique ID and filename
    attachment_id = uuid.uuid4().hex
    original_name = file.filename or f"upload{ext}"
    safe_name = f"{attachment_id}{ext}"
    user_dir = _safe_user_dir(user_id)  # বাংলা মন্তব্য (#2708): fail-closed containment গেট
    os.makedirs(user_dir, exist_ok=True)
    file_path = os.path.join(user_dir, safe_name)

    # Write file to disk
    try:
        import asyncio

        def _write_content():
            with open(file_path, "wb") as f:
                f.write(content)

        await asyncio.to_thread(_write_content)
    except OSError as e:
        logger.error(f"Failed to write upload file: {e}")
        raise HTTPException(status_code=500, detail="Failed to save uploaded file") from e

    # ERR-B02 (defect register 2026-09-15): persist original metadata next to the
    # file so the /files explorer's LIST endpoint survives process restarts (the
    # in-memory `_uploads` registry does not). Sidecar: <attachment_id>.meta.json
    try:
        import asyncio

        def _write_meta():
            with open(os.path.join(user_dir, f"{attachment_id}.meta.json"), "w") as meta_fh:
                json.dump(
                    {
                        "name": original_name,
                        "mime_type": mime_type,
                        "size": len(content),
                        "user_id": user_id,
                        "created_at": datetime.now(UTC).isoformat(),
                    },
                    meta_fh,
                )

        await asyncio.to_thread(_write_meta)
    except OSError as meta_err:
        logger.warning(f"Sidecar metadata write failed (non-critical): {meta_err}")

    url = _get_attachment_url(attachment_id)

    metadata = {
        "attachment_id": attachment_id,
        "url": url,
        "name": original_name,
        "size": len(content),
        "mime_type": mime_type,
        "file_path": file_path,
        "user_id": user_id,
        "created_at": datetime.now(UTC).isoformat(),
    }

    _uploads[attachment_id] = metadata
    _prune_uploads()

    # Persist reference in DB
    try:
        db = get_db()
        await asyncio.to_thread(
            lambda: (
                db.client.table("chat_attachments")
                .insert(
                    {
                        "id": attachment_id,
                        "user_id": user_id,
                        "file_name": original_name,
                        "file_path": file_path,
                        "mime_type": mime_type,
                        "file_size": len(content),
                    }
                )
                .execute()
            )
        )
    except Exception as db_err:
        logger.warning(f"DB insert for attachment failed (non-critical): {db_err}")

    # Optionally run vision analysis — শুধু ছবি-টাইপে (ডকুমেন্টে চলে না)
    if mime_type.startswith("image/"):
        try:
            from services.vision_service import VisionService

            vision_svc = VisionService()
            analysis = await vision_svc.analyze_image(content, query="Describe this image briefly")
            metadata["vision_analysis"] = analysis
        except Exception as vision_err:
            logger.debug(f"Vision analysis skipped: {vision_err}")

    logger.info(f"Chat upload stored: {attachment_id} ({mime_type}, {len(content)} bytes)")

    return AttachmentResponse(
        attachment_id=attachment_id,
        url=url,
        name=original_name,
        size=len(content),
        mime_type=mime_type,
    )


# Reverse MIME map for disk-derived listing fallback
_EXT_TO_MIME = {v: k for k, v in ALLOWED_MIME_TYPES.items()}


@router.get("")
async def list_uploads(user: dict = Depends(get_current_user_token)):
    """ERR-B02: list the current user's uploaded files for the /files explorer.

    বাংলা: ডিস্ক থেকে user-এর ডিরেক্টরি স্ক্যান করে লিস্ট — প্রসেস রিস্টার্টেও
    ফাইল এক্সপ্লোরার ঠিক থাকে। মেটাডেটা priority: in-memory registry →
    sidecar .meta.json → disk-derived (stat + ext→mime)।
    """
    user_id = user.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid token")

    user_dir = _safe_user_dir(user_id)  # বাংলা মন্তব্য (#2708): fail-closed containment গেট
    items: list[dict] = []
    if os.path.isdir(user_dir):
        for fname in sorted(os.listdir(user_dir)):
            if fname.endswith(".meta.json"):
                continue  # sidecar, not a real attachment
            fpath = os.path.join(user_dir, fname)
            if not os.path.isfile(fpath):
                continue
            attachment_id = os.path.splitext(fname)[0]
            meta = _uploads.get(attachment_id) or {}
            if not meta:
                sidecar_path = os.path.join(user_dir, f"{attachment_id}.meta.json")
                if os.path.isfile(sidecar_path):
                    try:
                        with open(sidecar_path) as meta_fh:
                            meta = json.load(meta_fh)
                    except (OSError, ValueError):
                        meta = {}
            ext = os.path.splitext(fname)[1]
            try:
                stat = os.stat(fpath)
            except OSError:
                logger.debug(
                    "attachment vanished before stat; skipping in listing: %s", fpath
                )
                continue
            items.append(
                {
                    "attachment_id": attachment_id,
                    "url": _get_attachment_url(attachment_id),
                    "name": meta.get("name") or meta.get("file_name") or fname,
                    "size": meta.get("size", stat.st_size),
                    "mime_type": meta.get("mime_type")
                    or _EXT_TO_MIME.get(ext, "application/octet-stream"),
                    "created_at": meta.get("created_at")
                    or datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(),
                }
            )
    items.sort(key=lambda item: item["created_at"] or "", reverse=True)
    return {"items": items, "total": len(items)}


async def _resolve_attachment_metadata(
    attachment_id: str, cache_on_load: bool = False
) -> dict | None:
    metadata = _uploads.get(attachment_id)
    if metadata is not None:
        return metadata

    try:
        db = get_db()
        resp = await asyncio.to_thread(
            lambda: (
                db.client.table("chat_attachments").select("*").eq("id", attachment_id).execute()
            )
        )
        if resp.data:
            metadata = resp.data[0]
            if cache_on_load:
                _uploads[attachment_id] = metadata
            return metadata
    except asyncio.CancelledError:
        raise
    except Exception as e:
        import logging

        logging.getLogger(__name__).exception(f"Silenced error: {e}")
    return None


@router.get("/{attachment_id}")
async def serve_upload(
    attachment_id: str,
    user: dict = Depends(get_current_user_token),
):
    """Serve an uploaded file by its attachment ID.

    Returns the file with the appropriate Content-Type header.
    """
    user_id = user.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid token")

    metadata = await _resolve_attachment_metadata(attachment_id, cache_on_load=True)
    if metadata is None:
        raise HTTPException(status_code=404, detail="Attachment not found")

    # AUD-2.5 (object-level authorization): the GET route previously served any
    # attachment by ID alone, letting any authenticated user download another
    # user's uploads. Enforce ownership now (404, mirroring the DELETE route).
    if metadata.get("user_id") != user_id:
        raise HTTPException(status_code=404, detail="Attachment not found")

    file_path = metadata["file_path"]
    if not os.path.isfile(file_path):
        raise HTTPException(status_code=404, detail="Attachment file not found on disk")

    mime_type = metadata.get("mime_type", "application/octet-stream")
    file_name = metadata.get("file_name", "download")

    headers = {
        "Cache-Control": "private, max-age=86400",
        # Stored-upload defense-in-depth: never let the browser sniff a
        # mis-typed upload into an active content type.
        "X-Content-Type-Options": "nosniff",
    }
    if mime_type == "image/svg+xml":
        # SVG can carry active content; served inline it must not execute.
        headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'"
    return FileResponse(
        path=file_path,
        media_type=mime_type,
        filename=file_name,
        headers=headers,
    )


@router.delete("/{attachment_id}")
async def delete_upload(
    attachment_id: str,
    user: dict = Depends(get_current_user_token),
):
    """Delete an uploaded attachment.

    Only the owner can delete their own attachments.
    """
    user_id = user.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid token")

    metadata = await _resolve_attachment_metadata(attachment_id, cache_on_load=False)
    if metadata is None:
        raise HTTPException(status_code=404, detail="Attachment not found")

    if metadata.get("user_id") != user_id:
        raise HTTPException(status_code=403, detail="You do not own this attachment")

    # Delete from disk (file + sidecar metadata)
    file_path = metadata.get("file_path", "")
    if file_path and os.path.isfile(file_path):
        try:
            os.remove(file_path)
        except OSError as e:
            logger.warning(f"Failed to delete file from disk: {e}")
    try:
        sidecar_path = os.path.join(_safe_user_dir(user_id), f"{attachment_id}.meta.json")  # বাংলা মন্তব্য (#2708)
        if os.path.isfile(sidecar_path):
            os.remove(sidecar_path)
    except OSError as sidecar_err:
        logger.warning(f"Failed to delete sidecar metadata: {sidecar_err}")

    # Delete from DB
    try:
        db = get_db()
        await asyncio.to_thread(
            lambda: db.client.table("chat_attachments").delete().eq("id", attachment_id).execute()
        )
    except Exception as db_err:
        logger.warning(f"Failed to delete attachment from DB: {db_err}")

    # Remove from memory
    _uploads.pop(attachment_id, None)

    return {"status": "deleted", "attachment_id": attachment_id}
