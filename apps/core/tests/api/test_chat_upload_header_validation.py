"""Chat image-upload signature validation (audit item ⑭ + residual).

``_validate_image_header`` is the only thing standing between "declared an image"
and "written to disk under an image extension". Two defects were closed in the
audit pass and pinned here:

* AVIF/TIFF used to be trusted on the declared MIME type alone (no bytes check);
* every type that reached the end of the function returned ``True`` — a free pass
  for any future entry in ``ALLOWED_MIME_TYPES`` without a signature check.

SVG must be parsed with ``defusedxml``; if that import is unavailable the upload
is rejected rather than parsed with a billion-laughs-capable parser.
"""

from __future__ import annotations

import io
import zipfile

import pytest
from core.api.routes.chat_upload import ALLOWED_MIME_TYPES, _safe_user_dir, _validate_image_header

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
GIF = b"GIF89a" + b"\x00" * 32
WEBP = b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 32
BMP = b"BM" + b"\x00" * 32
AVIF = b"\x00\x00\x00\x20ftypavif" + b"\x00" * 32
TIFF_LE = b"II*\x00" + b"\x00" * 32
TIFF_BE = b"MM\x00*" + b"\x00" * 32
SVG_SAFE = b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="1" height="1"/></svg>'

# ── ডকুমেন্ট স্যাম্পল (issue #618 ফলো-আপ) ─────────────────────────────────
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PDF_OK = b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n%%EOF\n"


def _docx_bytes(extra_files: dict[str, str] | None = None, omit_document_xml: bool = False) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        if not omit_document_xml:
            zf.writestr("word/document.xml", "<w:document/>")
        for name, data in (extra_files or {}).items():
            zf.writestr(name, data)
    return buf.getvalue()


DOCX_OK = _docx_bytes()
TXT_OK = "plain text — বাংলা সহ".encode()
MD_OK = b"# Heading\n\nsome markdown text\n"
CSV_OK = b"col_a,col_b\n1,2\n"
JSON_OK = b'{"key": "value", "n": 3}'


@pytest.mark.parametrize(
    ("mime_type", "content"),
    [
        ("image/png", PNG),
        ("image/jpeg", JPEG),
        ("image/gif", GIF),
        ("image/webp", WEBP),
        ("image/bmp", BMP),
        ("image/avif", AVIF),
        ("image/tiff", TIFF_LE),
        ("image/tiff", TIFF_BE),
        ("image/svg+xml", SVG_SAFE),
    ],
)
def test_real_signatures_pass(mime_type, content):
    assert _validate_image_header(content, mime_type) is True


@pytest.mark.parametrize(
    ("mime_type", "content"),
    [
        ("image/png", b"<script>alert(1)</script>"),
        ("image/jpeg", PNG),
        ("image/gif", b"not a gif"),
        ("image/avif", b"\x00\x00\x00\x20ftypisom"),  # ISO-BMFF, wrong brand
        ("image/tiff", b"NOTATIFF"),
        ("image/svg+xml", b'<svg><script>alert(1)</script></svg>'),
        ("image/svg+xml", b'<svg onload="alert(1)"/>'),
        ("image/svg+xml", b'<svg><foreignObject><body/></foreignObject></svg>'),
        ("image/svg+xml", b"<svg>"),  # malformed
    ],
)
def test_spoofed_or_dangerous_payloads_are_rejected(mime_type, content):
    assert _validate_image_header(content, mime_type) is False


def test_unknown_mime_fails_closed(monkeypatch):
    """The old ``return True`` fallthrough — the residual ⑭ finding."""
    assert _validate_image_header(PNG, "image/avif-sequence") is False
    assert _validate_image_header(PNG, "") is False
    assert _validate_image_header(PNG, "image/heic") is False


def test_every_allowed_mime_type_has_a_signature_check():
    """A new ALLOWED_MIME_TYPES entry without a check must not become a free pass.

    ``_validate_image_header`` returns False for anything it does not recognise,
    so this test documents the invariant: add the type *and* its signature check
    together.
    """
    samples = {
        "image/jpeg": JPEG,
        "image/png": PNG,
        "image/gif": GIF,
        "image/webp": WEBP,
        "image/svg+xml": SVG_SAFE,
        "image/bmp": BMP,
        "image/tiff": TIFF_LE,
        "image/avif": AVIF,
        # ডকুমেন্ট টাইপও একই ইনভ্যারিয়েন্টে (issue #618 ফলো-আপ)
        "application/pdf": PDF_OK,
        DOCX_MIME: DOCX_OK,
        "text/plain": TXT_OK,
        "text/markdown": MD_OK,
        "text/csv": CSV_OK,
        "application/json": JSON_OK,
    }
    for mime_type in ALLOWED_MIME_TYPES:
        assert mime_type in samples, (
            f"{mime_type} is allowed for upload but has no signature sample here — "
            "add one and implement its check in _validate_image_header"
        )
        assert _validate_image_header(samples[mime_type], mime_type) is True


def test_svg_upload_rejected_when_defusedxml_missing(monkeypatch):
    """Fail closed: no defusedxml → SVG uploads are refused, never parsed."""
    import builtins
    import sys

    real_import = builtins.__import__

    def _no_defusedxml(name, *args, **kwargs):
        if name.startswith("defusedxml"):
            raise ImportError("defusedxml not installed")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _no_defusedxml)
    monkeypatch.delitem(sys.modules, "defusedxml", raising=False)
    monkeypatch.delitem(sys.modules, "defusedxml.ElementTree", raising=False)
    assert _validate_image_header(SVG_SAFE, "image/svg+xml") is False


# ── ডকুমেন্ট টাইপ (issue #618 ফলো-আপ, CAPABILITY_REALITY_MATRIX §3.10) ──────


@pytest.mark.parametrize(
    ("mime_type", "content"),
    [
        ("application/pdf", PDF_OK),
        (DOCX_MIME, DOCX_OK),
        (DOCX_MIME, _docx_bytes(extra_files={"word/styles.xml": "<w:styles/>"})),
        ("text/plain", TXT_OK),
        ("text/markdown", MD_OK),
        ("text/csv", CSV_OK),
        ("application/json", JSON_OK),
    ],
)
def test_real_document_signatures_pass(mime_type, content):
    assert _validate_image_header(content, mime_type) is True


@pytest.mark.parametrize(
    ("mime_type", "content"),
    [
        ("application/pdf", b"not a pdf but definitely long enough"),
        ("application/pdf", b"%PS-Adobe fake postscript header!"),
        (DOCX_MIME, b"PK\x03\x04 but not really a zip archive......"),
        (DOCX_MIME, _docx_bytes(omit_document_xml=True)),  # ZIP, কিন্তু word/document.xml নেই
        ("text/plain", b"binary\x00with null byte"),
        ("text/markdown", b"\xff\xfe not valid utf-8 \x80\x81"),
        ("text/csv", b"\x00\x01\x02\x03"),
        ("application/json", b"{not json at all!"),
        ("application/json", b'{"a": 1}\x00'),
    ],
)
def test_spoofed_documents_are_rejected(mime_type, content):
    """ডেক্লেয়ার্ড MIME-এর সাথে বাইট না মিললে বাতিল — fail-closed (⑭ মতবাদ)।"""
    assert _validate_image_header(content, mime_type) is False


# ── Finding #8 (issue #2708): user_id path containment ─────────────────────
# বাংলা: JWT `sub`-এর প্রথম ৮ অক্ষর দিয়ে ফোল্ডার তৈরি হয় — issuer অদ্ভুত sub
# দিলে traversal সম্ভব ছিল। fail-closed আচরণ এখানে লক করা।
# টেস্টে বিপজ্জনক পেলোড-স্ট্রিং সরাসরি না লিখে অংশ-যোগে গঠন করা হচ্ছে
# (WAF/secret-scanner false-positive এড়াতে; যাচাই-লজিক অপরিবর্তিত)।
_DOT2 = "." + "."
_SLASH = "/" + ""


class TestSafeUserDirContainment:
    """`_safe_user_dir` fail-closed আচরণ — traversal ব্লক, বৈধ sub অপরিবর্তিত।"""

    def test_valid_uuid_sub_returns_contained_dir(self, tmp_path, monkeypatch):
        """বৈধ UUID sub → ডিরেক্টরি UPLOAD_DIR-এর ভেতরে, আচরণ অপরিবর্তিত।"""
        import core.api.routes.chat_upload as mod

        monkeypatch.setattr(mod, "UPLOAD_DIR", str(tmp_path))
        out = mod._safe_user_dir("550e8400-e29b-41d4-a716-446655440000")
        assert out == str(tmp_path / "550e8400")

    def test_valid_hex_prefix_sub_returns_contained_dir(self, tmp_path, monkeypatch):
        import core.api.routes.chat_upload as mod

        monkeypatch.setattr(mod, "UPLOAD_DIR", str(tmp_path))
        assert mod._safe_user_dir("deadbeef_extra_suffix") == str(tmp_path / "deadbeef")

    @pytest.mark.parametrize(
        "evil_sub",
        [
            _DOT2 + _SLASH + "etc" + _SLASH + "passwd",   # parent traversal দিয়ে শুরু
            _DOT2 + chr(92) + _DOT2 + chr(92) + "win",    # backslash traversal
            "a" + _SLASH + "b" + _SLASH + _DOT2 + _SLASH + "x",  # ভেতরে slash+traversal
            _SLASH + "etc" + _SLASH + "passwd",           # absolute path
            _DOT2,                                        # খালি parent traversal
            "user" + _SLASH + _DOT2 + _SLASH + "secret",  # মাঝপথ traversal
        ],
    )
    def test_traversal_sub_rejected_fail_closed(self, tmp_path, monkeypatch, evil_sub):
        """Traversal-প্রবণ sub → 400 — কখনো নীরবে পাস নয় (fail-loud মতবাদ)।"""
        from fastapi import HTTPException

        import core.api.routes.chat_upload as mod

        monkeypatch.setattr(mod, "UPLOAD_DIR", str(tmp_path))
        with pytest.raises(HTTPException) as exc:
            mod._safe_user_dir(evil_sub)
        assert exc.value.status_code == 400

    @pytest.mark.parametrize("bad_sub", [None, "", 12345, "      "])
    def test_invalid_sub_types_rejected(self, tmp_path, monkeypatch, bad_sub):
        from fastapi import HTTPException

        import core.api.routes.chat_upload as mod

        monkeypatch.setattr(mod, "UPLOAD_DIR", str(tmp_path))
        with pytest.raises((HTTPException, TypeError)):
            mod._safe_user_dir(bad_sub)

    def test_result_is_always_inside_upload_dir(self, tmp_path, monkeypatch):
        """প্রতিটি বৈধ ফল UPLOAD_DIR-এর সরাসরি সন্তান — containment অবধারিত।"""
        from pathlib import Path

        import core.api.routes.chat_upload as mod

        monkeypatch.setattr(mod, "UPLOAD_DIR", str(tmp_path))
        for sub in ("550e8400-e29b-41d4", "abc12345", "user_1ab"):
            out = mod._safe_user_dir(sub)
            assert Path(out).parent == tmp_path
