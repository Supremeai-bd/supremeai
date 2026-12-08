"""CWE-209 exception-surface hardening guard (issue #1840).

বাংলা মন্তব্য: gateway সোর্সে exception-বার্তা → HTTP response-body প্রবাহ স্থায়ীভাবে
বন্ধ — `detail=str(exc)` / `"detail": str(exc)` / `detail=f"...{exc...}"` প্যাটার্ন
আর কোডবেসে ফিরে আসতে পারবে না। body-তে যাবে কেবল whitelist-বদ্ধ ফিক্সড contract
literal; আসল exception (type + বার্তা) শুধু লগে যায়।

স্কোপ নোট: `chat_tool_loop.py`-এর `{"error": str(exc)}` মডেল-ফেসিং টুল-ফলাফল
(HTTP body নয়) এবং raise-সাইটগুলো ইচ্ছাকৃত ফিক্সড literal — তাই guard-স্কোপের
বাইরে। বিস্তারিত: PR/issue #1840-এর decision record।
"""
from __future__ import annotations

import re
from pathlib import Path

from gateway.service.app import _contract_detail
from gateway.service.preference_store import PreferenceValidationError

_GATEWAY_ROOT = Path(__file__).resolve().parents[1]

_GATEWAY_SOURCE_FILES = (
    _GATEWAY_ROOT / "main.py",
    *sorted((_GATEWAY_ROOT / "service").glob("*.py")),
)

_FORBIDDEN_PATTERNS = (
    # HTTPException(detail=...) ও JSONResponse content-এ গতিশীল exception টেক্সট
    re.compile(r"detail=str\(exc"),
    re.compile(r'"detail"\s*:\s*str\(exc'),
    # f-string detail-এ exception interpolation
    re.compile(r'detail=f"(?:[^"\\]|\\.)*\{exc'),
    re.compile(r"'detail=f\"(?:[^\"\\\\]|\\\\.)*\\{exc"),
)


def test_no_dynamic_exception_detail_flows_into_response_body():
    # বাংলা মন্তব্য: Reflection-guard — ভবিষ্যতে str(exc)/f-string-of-exc body-তে গেলে
    # এই টেস্ট লাল হবে; ফিক্স = whitelist-বদ্ধ ফিক্সড literal + লগ (app.py::_contract_detail)।
    offenders: list[str] = []
    for path in _GATEWAY_SOURCE_FILES:
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            for pattern in _FORBIDDEN_PATTERNS:
                if pattern.search(line):
                    offenders.append(f"{path.relative_to(_GATEWAY_ROOT.parent)}:{lineno}: {line.strip()}")
    assert offenders == [], "CWE-209 regression (issue #1840):\n" + "\n".join(offenders)


def test_contract_detail_returns_whitelisted_literal_only():
    # বাংলা মন্তব্য: whitelist-এর ভেতরের বার্তা অপরিবর্তিত থাকে (UX contract)।
    allowed = ("Email already registered",)
    assert (
        _contract_detail(ValueError("Email already registered"), allowed, "Generic fallback")
        == "Email already registered"
    )


def test_contract_detail_fallback_hides_unknown_exception_text():
    # বাংলা মন্তব্য: whitelist-বহির্ভূত যেকোনো গতিশীল/সংবেদনশীল টেক্সট fallback-এ বদলে যায়।
    allowed = ("Email already registered",)
    dynamic = "connection refused at 10.0.0.7:5432 via postgres://user:secret@db.internal"
    result = _contract_detail(ValueError(dynamic), allowed, "Registration could not be completed")
    assert result == "Registration could not be completed"
    assert dynamic not in result
    assert "postgres" not in result


def test_preference_validation_error_client_message_is_fixed_literal():
    # বাংলা মন্তব্য: handler body-তে যা পাঠায় সেটা ফিক্সড literal — str(exc) নয়।
    default = PreferenceValidationError("log-only message")
    assert default.client_message == "Invalid preference payload."
    explicit = PreferenceValidationError("log-only message", client_message="Invalid language code.")
    assert explicit.client_message == "Invalid language code."
    # str(exc) আজও লগ-বার্তা বহন করে, কিন্তু handler আর সেটা body-তে পাঠায় না।
    assert str(explicit) == "log-only message"


def test_embedding_provider_error_has_fixed_client_message():
    # বাংলা মন্তব্য: 502 body-তে আর upstream-সহ গতিশীল বার্তা যায় না — ফিক্সড literal।
    from gateway.service.embeddings import EmbeddingProviderError

    err = EmbeddingProviderError(f"semantic embedding call failed: {RuntimeError('internal upstream detail')}")
    assert err.client_message == "Semantic embedding provider is temporarily unavailable"
    assert "internal upstream detail" not in err.client_message
