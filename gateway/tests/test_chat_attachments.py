"""gateway/tests/test_chat_attachments.py — attachment contract wiring tests.

বাংলা: frontend-এর message-level attachment/attachments → vision content-part
ইনজেকশন ও untrusted doc-block — প্রতিটি সুরক্ষা-সীমা ও সৎ ব্যর্থতা-নোটিশ পিন করা।
"""
from __future__ import annotations

import base64

from gateway.service.attachments import (
    collect_attachments,
    content_text,
    inject_image_parts,
)
from gateway.service.providers.adapters import has_image_input

# ১x১ PNG (minimal valid) — magic bytes-ভিত্তিক যাচাই পাস করে।
_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n"
    + b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00"
    + b"\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01"
    + b"\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _png_attachment(name="shot.png", mime="image/png"):
    return {
        "name": name,
        "mimeType": mime,
        "data": base64.b64encode(_PNG_BYTES).decode(),
    }


class TestImageInjection:
    def test_image_attachment_becomes_vision_part(self):
        messages = [
            {"role": "user", "content": "এই ছবিতে কী আছে?", "attachments": [_png_attachment()]}
        ]
        batch = collect_attachments(messages)
        assert batch.had_attachments
        assert len(batch.image_parts) == 1
        index, parts = batch.image_parts[0]
        assert index == 0
        assert parts[0]["type"] == "image_url"
        assert parts[0]["image_url"]["url"].startswith("data:image/png;base64,")

        inject_image_parts(messages, batch.image_parts)
        assert has_image_input({"messages": messages})  # vision lane trigger
        content = messages[0]["content"]
        assert content[0] == {"type": "text", "text": "এই ছবিতে কী আছে?"}
        assert content[1]["type"] == "image_url"

    def test_mismatched_magic_bytes_never_pass(self):
        bad = {
            "name": "fake.png",
            "mimeType": "image/png",
            "data": base64.b64encode(b"not-a-png").decode(),
        }
        batch = collect_attachments([{"role": "user", "content": "hi", "attachments": [bad]}])
        assert batch.image_parts == []
        assert any("does not match" in n for n in batch.notices)

    def test_svg_is_rejected(self):
        svg = {
            "name": "x.svg",
            "mimeType": "image/svg+xml",
            "data": base64.b64encode(b"<svg onload=alert(1)/>").decode(),
        }
        batch = collect_attachments([{"role": "user", "content": "hi", "attachments": [svg]}])
        assert batch.image_parts == []
        assert batch.notices

    def test_invalid_base64_produces_honest_notice(self):
        att = {"name": "broken.png", "mimeType": "image/png", "data": "!!!"}
        batch = collect_attachments([{"role": "user", "content": "hi", "attachments": [att]}])
        assert batch.image_parts == []
        assert any("base64" in n for n in batch.notices)

    def test_image_budget_capped(self):
        atts = [_png_attachment(name=f"i{i}.png") for i in range(6)]
        batch = collect_attachments([{"role": "user", "content": "hi", "attachments": atts}])
        assert len(batch.image_parts) == 4
        assert any("too many images" in n for n in batch.notices)


class TestDocumentGrounding:
    def test_client_extracted_text_is_used(self):
        att = {
            "name": "q3 report.pdf",
            "mimeType": "application/pdf",
            "extractedText": "Revenue grew 42% in Q3.",
        }
        batch = collect_attachments(
            [{"role": "user", "content": "summarize", "attachment": att}]
        )
        assert len(batch.doc_blocks) == 1
        block = batch.doc_blocks[0]
        assert "q3 report.pdf" in block and "Revenue grew 42%" in block
        assert "client-extracted" in block

    def test_server_side_docx_extraction(self):
        import io
        import zipfile

        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as zf:
            zf.writestr(
                "word/document.xml",
                '<w:document xmlns:w="x"><w:body><w:p><w:r><w:t>Docx body text</w:t>'
                "</w:r></w:p></w:body></w:document>",
            )
        att = {
            "name": "notes.docx",
            "mimeType": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "data": base64.b64encode(buffer.getvalue()).decode(),
        }
        batch = collect_attachments([{"role": "user", "content": "read", "attachments": [att]}])
        assert len(batch.doc_blocks) == 1
        assert "Docx body text" in batch.doc_blocks[0]
        assert "server-extracted" in batch.doc_blocks[0]

    def test_scanned_pdf_gives_honest_notice_not_fake_text(self):
        att = {
            "name": "scan.pdf",
            "mimeType": "application/pdf",
            "data": base64.b64encode(b"%PDF-1.4 no text layer at all").decode(),
        }
        batch = collect_attachments([{"role": "user", "content": "read", "attachments": [att]}])
        assert batch.doc_blocks == []
        assert any("no extractable text" in n for n in batch.notices)

    def test_no_data_no_text_is_notice(self):
        att = {"name": "empty.md", "mimeType": "text/markdown"}
        batch = collect_attachments([{"role": "user", "content": "read", "attachments": [att]}])
        assert batch.doc_blocks == []
        assert any("no data" in n for n in batch.notices)

    def test_extracted_text_is_bounded(self):
        att = {
            "name": "big.txt",
            "mimeType": "text/plain",
            "extractedText": "x" * 50000,
        }
        batch = collect_attachments([{"role": "user", "content": "read", "attachments": [att]}])
        assert len(batch.doc_blocks) == 1
        assert len(batch.doc_blocks[0]) < 13000


class TestHelpers:
    def test_content_text_joins_parts_only(self):
        content = [
            {"type": "text", "text": "hello"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAA"}},
        ]
        assert content_text(content) == "hello"
        assert content_text("plain") == "plain"
        assert content_text(None) == ""

    def test_mixed_attachment_and_plain_message_had_flag(self):
        batch = collect_attachments(
            [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "ok"}]
        )
        assert not batch.had_attachments
        assert batch.image_parts == [] and batch.doc_blocks == []
