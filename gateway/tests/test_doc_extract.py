"""gateway/tests/test_doc_extract.py — dependency-free extraction unit tests.

বাংলা: doc_extract-এর প্রতিটি সৎ অবস্থা পিন করা — ok/empty/invalid/
unsupported/too_large। DOCX/PDF ফিক্সচার টেস্টেই তৈরি (কোনো বাইনারি ফাইল নেই)।
"""
from __future__ import annotations

import base64
import io
import zipfile
import zlib

from gateway.service.doc_extract import (
    MAX_INPUT_BYTES,
    decode_attachment_data,
    extract_text,
    sniff_mime,
)


def _make_docx(paragraphs: list[str]) -> bytes:
    body = "".join(
        f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>" for text in paragraphs
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    ).encode()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("word/document.xml", xml)
    return buffer.getvalue()


def _make_pdf(content_stream: bytes, compress: bool = False) -> bytes:
    if compress:
        stream_data = zlib.compress(content_stream)
        filter_line = b"/Filter /FlateDecode "
    else:
        stream_data = content_stream
        filter_line = b""
    objects = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /Contents 4 0 R >> endobj\n",
        b"4 0 obj << /Length "
        + str(len(stream_data)).encode()
        + b" "
        + filter_line
        + b">> stream\n"
        + stream_data
        + b"\nendstream endobj\n",
    ]
    header = b"%PDF-1.4\n"
    body = b"".join(objects)
    return header + body + b"trailer << /Root 1 0 R >>\n%%EOF\n"


class TestTextAndSniff:
    def test_plain_text_ok(self):
        result = extract_text(b"Hello\nworld", "text/plain", "a.txt")
        assert result.status == "ok"
        assert result.text == "Hello\nworld"

    def test_empty_bytes_is_empty_status(self):
        assert extract_text(b"", "text/plain", "a.txt").status == "empty"

    def test_control_chars_are_stripped(self):
        result = extract_text(b"ab\x00c\x07d", "text/plain", "a.txt")
        assert result.status == "ok"
        assert "\x00" not in result.text and "\x07" not in result.text

    def test_oversized_input_is_too_large(self):
        data = b"x" * (MAX_INPUT_BYTES + 1)
        assert extract_text(data, "text/plain", "big.txt").status == "too_large"

    def test_sniff_prefers_magic(self):
        assert sniff_mime(b"%PDF-1.7 rest", "text/plain", "x.txt") == "application/pdf"
        assert sniff_mime(b"plain", "", "notes.md") == "text/markdown"


class TestDocx:
    def test_docx_paragraphs_extracted(self):
        data = _make_docx(["First paragraph", "Second &amp; escaped"])
        result = extract_text(data, "", "report.docx")
        assert result.status == "ok"
        assert "First paragraph" in result.text
        assert "Second & escaped" in result.text  # entity unescape

    def test_docx_missing_document_xml_is_invalid(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as zf:
            zf.writestr("[Content_Types].xml", "<Types/>")
        result = extract_text(buffer.getvalue(), "", "bad.docx")
        assert result.status == "invalid"

    def test_docx_non_zip_is_invalid(self):
        assert extract_text(b"PK\x03\x04not-a-zip", "", "bad.docx").status == "invalid"


class TestPdf:
    def test_pdf_literal_string_text(self):
        stream = b"BT /F1 12 Tf (Hello PDF world) Tj ET"
        result = extract_text(_make_pdf(stream), "", "doc.pdf")
        assert result.status == "ok"
        assert "Hello PDF world" in result.text

    def test_pdf_flate_compressed_text(self):
        stream = b"BT (Compressed line one) Tj ( and two) Tj ET"
        result = extract_text(_make_pdf(stream, compress=True), "", "doc.pdf")
        assert result.status == "ok"
        assert "Compressed line one" in result.text
        assert "and two" in result.text

    def test_pdf_tj_array_kerning(self):
        stream = b"BT [(Array) -120 (text)] TJ ET"
        result = extract_text(_make_pdf(stream), "", "doc.pdf")
        assert result.status == "ok"
        assert "Array" in result.text and "text" in result.text

    def test_pdf_scanned_without_text_layer_is_honest_empty(self):
        stream = b"BT /F1 12 Tf 0 0 Td ET"  # no text-showing ops
        result = extract_text(_make_pdf(stream), "", "scan.pdf")
        assert result.status == "empty"
        assert result.text == ""

    def test_pdf_escapes_survive(self):
        stream = b"BT (Line\\nbreak \\(paren\\)) Tj ET"
        result = extract_text(_make_pdf(stream), "", "doc.pdf")
        assert result.status == "ok"
        assert "Line\nbreak (paren)" in result.text


class TestDecodeAttachmentData:
    def test_plain_base64(self):
        raw, err = decode_attachment_data(base64.b64encode(b"abc").decode())
        assert err is None and raw == b"abc"

    def test_data_url_form(self):
        payload = "data:text/plain;base64," + base64.b64encode(b"xyz").decode()
        raw, err = decode_attachment_data(payload)
        assert err is None and raw == b"xyz"

    def test_whitespace_wrapped_base64(self):
        payload = base64.b64encode(b"abcdef").decode()
        payload = "\n".join(payload[i : i + 4] for i in range(0, len(payload), 4))
        raw, err = decode_attachment_data(payload)
        assert err is None and raw == b"abcdef"

    def test_invalid_base64_reports_error(self):
        raw, err = decode_attachment_data("!!!not-base64!!!")
        assert raw is None and err is not None

    def test_empty_reports_error(self):
        raw, err = decode_attachment_data("   ")
        assert raw is None and err is not None


class TestUnsupported:
    def test_binary_blob_is_unsupported(self):
        result = extract_text(b"\x00\x01\x02\x03", "application/octet-stream", "x.bin")
        assert result.status == "unsupported"
