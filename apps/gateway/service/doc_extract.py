"""gateway/service/doc_extract.py — dependency-free document text extraction (chat path).

বাংলা: চ্যাট-সংযুক্তি (attachment) থেকে টেক্সট বের করার ছোট, নির্ভরতা-শূন্য
এক্সট্র্যাক্টর। গেটওয়ে ইমেজে শুধু fastapi/uvicorn/httpx থাকে — তাই PDF/DOCX
পার্সিং এখানে stdlib দিয়েই (zlib/zipfile/re)। সততা-মতবাদ: স্ক্যান করা PDF
(টেক্সট লেয়ার ছাড়া) বা ভাঙা ফাইল পেলে কখনো বানানো টেক্সট নয় — স্পষ্ট
status সহ খালি ফলাফল।

Design contracts:
- Pure stdlib, deterministic, offline-testable (fixtures are built in-test).
- Every input is size-capped BEFORE parsing (zip-bomb / decompression safety);
  decompressed streams are capped too.
- Extraction failure is DATA: callers surface an honest notice, never silence.
"""
from __future__ import annotations

import base64
import binascii
import html
import io
import re
import zipfile
import zlib
from dataclasses import dataclass

# বাংলা: পার্সিং-পূর্ব হার্ড ক্যাপ — কোনো ফাইল এর বেশি হলে আগেই প্রত্যাখ্যাত।
MAX_INPUT_BYTES = 2 * 1024 * 1024
# প্রতি ডকুমেন্ট থেকে সর্বোচ্চ টেক্সট (frontend contract-ও 12k দেয়; এটা
# সার্ভার-সাইড বাউন্ড — কনটেক্সট উইন্ডো সুরক্ষা)।
MAX_TEXT_CHARS = 24000
# decompress-পরবর্তী স্ট্রিম বাউন্ড (zip-bomb / pdf bomb সুরক্ষা)।
MAX_STREAM_BYTES = 8 * 1024 * 1024

DOC_MIME_TEXT = frozenset(
    {
        "text/plain",
        "text/markdown",
        "text/x-markdown",
        "text/csv",
        "text/html",
        "application/json",
        "application/xml",
        "text/xml",
    }
)
DOC_MIME_DOCX = frozenset(
    {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    }
)
DOC_MIME_PDF = frozenset({"application/pdf"})

SUPPORTED_DOC_MIMES = DOC_MIME_TEXT | DOC_MIME_DOCX | DOC_MIME_PDF

_NAME_EXT_MIME = {
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".csv": "text/csv",
    ".json": "application/json",
    ".html": "text/html",
    ".htm": "text/html",
    ".xml": "text/xml",
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


@dataclass(frozen=True)
class ExtractResult:
    """একটি এক্সট্র্যাকশনের সৎ ফলাফল — টেক্সট + অবস্থা, কখনো বানানো সাফল্য নয়।"""

    text: str
    status: str  # "ok" | "empty" | "unsupported" | "too_large" | "invalid"
    mime: str

    @property
    def ok(self) -> bool:
        return self.status == "ok" and bool(self.text)


def _failure(status: str, mime: str, text: str = "") -> ExtractResult:
    return ExtractResult(text=text[:MAX_TEXT_CHARS], status=status, mime=mime)


def sniff_mime(data: bytes, declared: str = "", name: str = "") -> str:
    """ডিক্লেয়ার্ড MIME-এর উপর আস্থা না রেখে magic bytes/extension থেকে মিল দেখে।"""
    declared = (declared or "").split(";")[0].strip().lower()
    if data.startswith(b"%PDF"):
        return "application/pdf"
    if data.startswith(b"PK\x03\x04"):
        # docx = ZIP container; নাম-ভিত্তিক নিশ্চিতকরণ নিচে।
        if declared in DOC_MIME_DOCX:
            return declared
        lowered = (name or "").lower()
        if lowered.endswith(".docx"):
            return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        return declared or "application/zip"
    if declared in SUPPORTED_DOC_MIMES:
        return declared
    lowered = (name or "").lower()
    for ext, mime in _NAME_EXT_MIME.items():
        if lowered.endswith(ext):
            return mime
    return declared or "application/octet-stream"


def _clean_text(text: str) -> str:
    text = _CONTROL_RE.sub(" ", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # অতিরিক্ত ফাঁকা লাইন সংকুচিত করি — কিন্তু লেখা কখনো বদলাই না।
    # বাংলা (CodeQL py/polynomial-redos, 2026-12-07): `[ \t]+\n` regex বড়
    # ইনপুটে quadratic — প্রতি লাইনের rstrip (linear) একই ফল দেয়।
    text = "\n".join(line.rstrip(" \t") for line in text.split("\n"))
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()[:MAX_TEXT_CHARS]


# --------------------------------------------------------------------------- #
# Plain text family
# --------------------------------------------------------------------------- #
def _extract_text_like(data: bytes) -> ExtractResult:
    for encoding in ("utf-8-sig", "utf-8", "utf-16", "latin-1"):
        try:
            decoded = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:  # pragma: no cover - latin-1 never raises
        return _failure("invalid", "text/plain")
    text = _clean_text(decoded)
    return ExtractResult(text=text, status="ok" if text else "empty", mime="text/plain")


# --------------------------------------------------------------------------- #
# DOCX — parser-free <w:t> extraction (XML পার্সার এড়ায়; entity-expansion ঝুঁকি নেই)
# --------------------------------------------------------------------------- #
_WT_RE = re.compile(rb"<w:t[^>]*>(.*?)</w:t>", re.DOTALL)
_WP_CLOSE_RE = re.compile(rb"</w:p>")


def _extract_docx(data: bytes) -> ExtractResult:
    mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    if len(data) > MAX_INPUT_BYTES:
        return _failure("too_large", mime)
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            # zip-bomb সুরক্ষা: ডিক্লেয়ার্ড uncompressed সাইজ আগে যাচাই।
            for info in zf.infolist():
                if info.file_size > MAX_STREAM_BYTES:
                    return _failure("too_large", mime)
            try:
                xml_bytes = zf.read("word/document.xml")
            except KeyError:
                return _failure("invalid", mime)
    except zipfile.BadZipFile:
        return _failure("invalid", mime)
    if len(xml_bytes) > MAX_STREAM_BYTES:
        return _failure("too_large", mime)

    pieces: list[str] = []
    pos = 0
    for m in _WT_RE.finditer(xml_bytes):
        # অনুচ্ছেদ বিরতি: </w:p> যা টেক্সট-টোকেনের মাঝে পড়ে।
        gap = xml_bytes[pos : m.start()]
        if _WP_CLOSE_RE.search(gap):
            pieces.append("\n")
        raw = m.group(1)
        # XML entity unescape (amp/lt/gt/quot/apos + numeric) — টেক্সট-অংশেই।
        pieces.append(html.unescape(raw.decode("utf-8", errors="replace")))
        pos = m.end()
    text = _clean_text("".join(pieces))
    return ExtractResult(text=text, status="ok" if text else "empty", mime=mime)


# --------------------------------------------------------------------------- #
# PDF — minimal content-stream text operator scanner (Tj / TJ / ' / ")
# --------------------------------------------------------------------------- #
def _try_inflate(raw: bytes) -> bytes | None:
    for wbits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
        try:
            out = zlib.decompressobj(wbits).decompress(raw, MAX_STREAM_BYTES)
        except zlib.error:
            continue
        if out and len(out) <= MAX_STREAM_BYTES:
            return out
    return None


def _pdf_unescape(raw: bytes) -> bytes:
    r"""PDF literal string escapes (\n \t \ddd \( \) \\ …) → কাঁচা বাইট।"""
    out = bytearray()
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if ch != 0x5C:  # backslash
            out.append(ch)
            i += 1
            continue
        i += 1
        if i >= n:
            break
        esc = raw[i]
        simple = {0x6E: 0x0A, 0x72: 0x0D, 0x74: 0x09, 0x62: 0x08, 0x66: 0x0C}
        if esc in simple:
            out.append(simple[esc])
            i += 1
        elif esc in (0x28, 0x29, 0x5C):  # ( ) \
            out.append(esc)
            i += 1
        elif 0x30 <= esc <= 0x37:  # octal \ddd
            j = i
            while j < min(i + 3, n) and 0x30 <= raw[j] <= 0x37:
                j += 1
            try:
                out.append(int(raw[i:j], 8) & 0xFF)
            except ValueError:
                out.append(esc)
            i = j
        elif esc in (0x0A, 0x0D):  # line continuation
            i += 1
        else:
            out.append(esc)
            i += 1
    return bytes(out)


def _decode_pdf_string(raw: bytes) -> str:
    """PDF স্ট্রিং → টেক্সট; UTF-16BE (BOM) হলে সেভাবে, নাহলে latin-1/WinAnsi-সদৃশ।"""
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", errors="replace")
    if raw.startswith(b"\xff\xfe"):
        return raw[2:].decode("utf-16-le", errors="replace")
    # Identity-H CID ফন্টের hex-কোড এখানে অর্থহীন হতে পারে — replace দিয়ে সৎ থাকি।
    if b"\x00" in raw:
        return raw.decode("utf-16-be", errors="replace")
    return raw.decode("latin-1", errors="replace")


def _pdf_literal_at(stream: bytes, i: int) -> tuple[str, int] | None:
    """`(` থেকে শুরু হওয়া literal string পড়ে (nested parens সহ); (text, next_index)।"""
    if i >= len(stream) or stream[i] != 0x28:
        return None
    depth = 0
    j = i
    n = len(stream)
    while j < n:
        ch = stream[j]
        if ch == 0x5C and j + 1 < n:
            j += 2
            continue
        if ch == 0x28:
            depth += 1
        elif ch == 0x29:
            depth -= 1
            if depth == 0:
                inner = stream[i + 1 : j]
                return _decode_pdf_string(_pdf_unescape(inner)), j + 1
        j += 1
    return None


def _pdf_hex_at(stream: bytes, i: int) -> tuple[str, int] | None:
    if i >= len(stream) or stream[i] != 0x3C:  # '<'
        return None
    j = stream.find(b">", i + 1)
    if j < 0:
        return None
    hexdigits = re.sub(rb"[^0-9A-Fa-f]", b"", stream[i + 1 : j])
    if len(hexdigits) % 2 == 1:
        hexdigits += b"0"
    try:
        raw = binascii.unhexlify(hexdigits)
    except binascii.Error:  # pragma: no cover - hexdigits pre-filtered
        return None
    return _decode_pdf_string(raw), j + 1


def _pdf_stream_text(content: bytes) -> str:
    """একটি ডিকম্প্রেসড content stream থেকে শুধু text-showing operator-এর স্ট্রিং।"""
    pieces: list[str] = []
    pending: list[str] = []
    i = 0
    n = len(content)
    while i < n:
        ch = content[i]
        if ch == 0x28:  # (
            got = _pdf_literal_at(content, i)
            if got is None:
                i += 1
                continue
            text, i = got
            pending.append(text)
            continue
        if ch == 0x3C and i + 1 < n and content[i + 1] != 0x3C:  # <hex> but not <<
            got = _pdf_hex_at(content, i)
            if got is None:
                i += 1
                continue
            text, i = got
            pending.append(text)
            continue
        if ch == 0x5B:  # '[' array — TJ argument; স্ট্রিংগুলো pending-এ জমতে থাকে
            i += 1
            continue
        # operator token
        if (0x41 <= ch <= 0x5A) or (0x61 <= ch <= 0x7A):  # A-Z a-z
            j = i
            while j < n and ((0x41 <= content[j] <= 0x5A) or (0x61 <= content[j] <= 0x7A)):
                j += 1
            op = content[i:j]
            i = j
            if op in (b"Tj", b"TJ", b"'", b'"') and pending:
                pieces.append("".join(pending))
                pending = []
            continue
        if ch in (0x27, 0x22):  # ' ও " operators (দুটোই preceding string দেখায়)
            i += 1
            if pending:
                pieces.append("".join(pending))
                pending = []
            continue
        i += 1
    return " ".join(p for p in pieces if p)


def _extract_pdf(data: bytes) -> ExtractResult:
    mime = "application/pdf"
    if len(data) > MAX_INPUT_BYTES:
        return _failure("too_large", mime)
    pieces: list[str] = []
    # বাংলা (CodeQL py/polynomial-redos, 2026-12-07): lazy-regex
    # `stream\r?\n(.*?)\r?\nendstream` বড়/শত্রুতাপূর্ণ ইনপুটে quadratic
    # backtracking করত। নিচের find-loop একই ডিলিমিটার মানে (`stream` + \r?\n
    # … \r?\n + `endstream`) কিন্তু linear: endstream না থাকলে পরে কোনো
    # সম্পূর্ণ স্ট্রিম থাকতে পারে না — loop থেমে যায়।
    search = 0
    while True:
        start = data.find(b"stream", search)
        if start == -1:
            break
        body_start = start + len(b"stream")
        if data[body_start : body_start + 2] == b"\r\n":
            body_start += 2
        elif data[body_start : body_start + 1] == b"\n":
            body_start += 1
        else:
            search = start + 1  # "…endstream"-এর ভেতরের ভুল মিল — পরেরটা দেখি
            continue
        end = data.find(b"endstream", body_start)
        if end == -1:
            break  # অসমাপ্ত স্ট্রিম — বাকি কোনো স্ট্রিমই সম্পূর্ণ হতে পারবে না
        if data[end - 1 : end] != b"\n":
            search = end + 1  # ডিলিমিটার নয় — পরের endstream দেখি
            continue
        cut = 2 if data[end - 2 : end] == b"\r\n" else 1
        raw = data[body_start : end - cut]
        if len(raw) > MAX_STREAM_BYTES:
            search = end + len(b"endstream")
            continue
        # FlateDecode স্ট্রিম আগে inflate; নাহলে কাঁচা (uncompressed) ধরি।
        # একই stream কখনো দুইবার স্ক্যান হয় না।
        candidate = _try_inflate(raw) or raw
        text = _pdf_stream_text(candidate)
        if text.strip():
            pieces.append(text)
        search = end + len(b"endstream")
    text = _clean_text("\n".join(pieces))
    if not text:
        # স্ক্যান করা PDF (টেক্সট লেয়ার ছাড়া) — বানানো টেক্সট নয়, স্পষ্ট অবস্থা।
        return ExtractResult(
            text="",
            status="empty",
            mime=mime,
        )
    return ExtractResult(text=text, status="ok", mime=mime)


# --------------------------------------------------------------------------- #
# Public entry
# --------------------------------------------------------------------------- #
def extract_text(data: bytes, mime: str = "", name: str = "") -> ExtractResult:
    """ফাইলের বাইট + ডিক্লেয়ার্ড mime → সৎ ExtractResult (কখনো exception নয়)।"""
    if not isinstance(data, (bytes, bytearray)):
        return _failure("invalid", str(mime or ""))
    data = bytes(data)
    if not data:
        return _failure("empty", str(mime or ""))
    if len(data) > MAX_INPUT_BYTES:
        return _failure("too_large", str(mime or ""))

    resolved = sniff_mime(data, mime, name)
    try:
        if resolved in DOC_MIME_TEXT:
            return _extract_text_like(data)
        if resolved in DOC_MIME_DOCX:
            return _extract_docx(data)
        if resolved in DOC_MIME_PDF:
            return _extract_pdf(data)
    except Exception:  # noqa: BLE001 - এক্সট্র্যাকশন কখনো রিকোয়েস্ট ভাঙবে না
        return _failure("invalid", resolved)
    return _failure("unsupported", resolved)


def decode_attachment_data(data: str) -> tuple[bytes | None, str | None]:
    """base64 (অথবা data URL) → বাইট; অবৈধ হলে (None, সততা-বার্তা)।

    বাংলা: frontend contract `data` ফিল্ডে plain base64 পাঠায়; কিছু ক্লায়েন্ট
    data URL পাঠায় — দুটোই গ্রহণযোগ্য। whitespace আগে সরাই (বেসলাইন ৭৬-কলাম)।
    """
    if not isinstance(data, str) or not data.strip():
        return None, "attachment data is empty"
    payload = data.strip()
    if payload.startswith("data:"):
        comma = payload.find(",")
        if comma < 0:
            return None, "malformed data URL in attachment"
        payload = payload[comma + 1 :]
    payload = re.sub(r"\s+", "", payload)
    try:
        raw = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError):
        return None, "attachment data is not valid base64"
    return raw, None
