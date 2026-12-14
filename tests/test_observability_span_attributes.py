"""Span-attribute policy স্তর — contract + canary (issue #1012)।

Pins (AC1–AC4, AC7):
- trace_span() default generic পলিসি — middleware/orchestrator key স্প্যানে পৌঁছায়;
- prompt/secret-জাতীয় key, nested/None, secret-আকৃতির মান ও URL — চার পথেই (trace_span,
  set_attribute, raw tracer, export-time sanitizer) exported span/event-এ যায় না;
- trace_agent_step/trace_genai_span strict ৮-attribute allowlist বজায় রাখে;
- OTel SDK না থাকলে export sanitizer নির্মিত হয় না (no-op পথ);
- ড্রপ হওয়া key-এর নাম লগ হয় (মান কখনো নয়)।
"""

from __future__ import annotations

from unittest.mock import MagicMock, call, patch

import pytest

import core.observability.attr_policy as ap

# বাংলা মন্তব্য: canary সেট — এগুলো কোনো পথে exported span-এ পৌঁছাতে পারে না।
CANARY_KEYS = {
    "prompt": "you are a helpful assistant",
    "response_text": "long answer",
    "messages": [{"role": "user"}],
    "content": "secret content",
    "api_key": "sk-proj-abcdef123456",
    "token": "ghp_xxxxxxxxxxxx",
    "authorization": "Bearer abc.def.ghi",
    "cookie": "session=xyz",
    "password": "hunter2",
    "credential": {"nested": "value"},
    "http.url": "https://api.example.com/v1/chat?api_key=sk-1",
}

SAFE_HTTP_ORCHESTRATOR_KEYS = {
    "http.method": "GET",
    "http.route": "/v1/chat",
    "trace_id": "abc123",
    "enduser.id": "user-1",
    "tenant.id": "tenant-9",
    "user_id": "user-1",
    "intent": "book-flight",
    "provider": "openai",
}


def test_generic_policy_keeps_middleware_and_orchestrator_keys() -> None:
    """# বাংলা মন্তব্য (AC1): middleware/orchestrator-এর বৈধ key generic পলিসিতে বাঁচে।"""
    clean, dropped = ap.sanitize_generic(SAFE_HTTP_ORCHESTRATOR_KEYS)
    assert clean == SAFE_HTTP_ORCHESTRATOR_KEYS
    assert dropped == ()


def test_generic_policy_drops_all_canary_keys() -> None:
    """# বাংলা মন্তব্য (AC2): প্রতিটি canary key ড্রপ — মান যা-ই হোক।"""
    clean, dropped = ap.sanitize_generic(CANARY_KEYS)
    assert clean == {}
    assert set(dropped) == set(CANARY_KEYS)


def test_generic_drops_secret_shaped_and_oversized_values() -> None:
    """# বাংলা মন্তব্য: sk-/Bearer/JWT-আকৃতি মান ও সীমাবহির্ভূত দৈর্ঘ্য — ড্রপ।"""
    clean, dropped = ap.sanitize_generic(
        {
            "safe": 1,
            "mystery": "sk-looks-like-key",
            "bearer_like": "Bearer 12345",
            "jwt_like": "eyJhbGciOi.eyJzdWIi.OIUBGF",
            "big": "x" * 201,
        }
    )
    assert clean == {"safe": 1}
    assert set(dropped) == {"mystery", "bearer_like", "jwt_like", "big"}


def test_genai_policy_strict_eight_attribute_allowlist() -> None:
    """# বাংলা মন্তব্য (AC3): genai পলিসি strict allowlist — canary কেউ পাস করে না।"""
    clean, dropped = ap.sanitize_genai({"request_model": "m-1", "provider": "p", **CANARY_KEYS})
    assert clean == {"gen_ai.request.model": "m-1", "gen_ai.provider.name": "p"}
    assert "prompt" in dropped and "api_key" in dropped


def test_unknown_policy_falls_back_to_generic_fail_closed() -> None:
    """# বাংলা মন্তব্য: অজানা পলিসি-নাম fail-open নয় — generic (সবচেয়ে কঠোর সাধারণ নীতি)।"""
    clean, _dropped = ap.apply_policy("bogus", {"token": "x", "ok": 1})
    assert clean == {"ok": 1}


def test_trace_span_default_policy_delivers_http_and_orchestrator_attributes() -> None:
    """# বাংলা মন্তব্য (AC1): trace_span-এর ডিফল্ট পলিসি generic — বৈধ key স্প্যানে পৌঁছায়।"""
    pytest.importorskip("opentelemetry.sdk.trace")
    import core.observability.telemetry as tm

    tracer = MagicMock()
    captured: dict = {}

    def start(name, attributes=None, **kwargs):
        captured["attributes"] = attributes
        return MagicMock()

    tracer.start_as_current_span = MagicMock(side_effect=start)
    with patch.object(tm, "_tracer", tracer):
        with tm.trace_span("http call", dict(SAFE_HTTP_ORCHESTRATOR_KEYS)):
            pass
    assert captured["attributes"] == SAFE_HTTP_ORCHESTRATOR_KEYS


def test_trace_span_still_blocks_canary_keys() -> None:
    """# বাংলা মন্তব্য (AC2): trace_span পথে canary কেউ span-এ যায় না।"""
    pytest.importorskip("opentelemetry.sdk.trace")
    import core.observability.telemetry as tm

    tracer = MagicMock()
    captured: dict = {}

    def start(name, attributes=None, **kwargs):
        captured["attributes"] = attributes
        return MagicMock()

    tracer.start_as_current_span = MagicMock(side_effect=start)
    with patch.object(tm, "_tracer", tracer):
        with tm.trace_span("gen call", dict(CANARY_KEYS)):
            pass
    assert captured["attributes"] == {}


def test_trace_genai_span_entry_point_uses_strict_allowlist() -> None:
    """# বাংলা মন্তব্য (AC3): trace_genai_span এন্ট্রি-পয়েন্ট GenAI allowlist-এ যায়।"""
    pytest.importorskip("opentelemetry.sdk.trace")
    import core.observability.telemetry as tm

    tracer = MagicMock()
    captured: dict = {}

    def start(name, attributes=None, **kwargs):
        captured["attributes"] = attributes
        return MagicMock()

    tracer.start_as_current_span = MagicMock(side_effect=start)
    with patch.object(tm, "_tracer", tracer):
        with tm.trace_genai_span("agent.step", {"request_model": "m-1", "prompt": "no-leak"}):
            pass
    assert captured["attributes"] == {"gen_ai.request.model": "m-1"}


def test_real_span_set_attribute_applies_generic_policy() -> None:
    """# বাংলা মন্তব্য (AC2): পরে-লেখা attribute-ও পলিসিতে যায় — canary ড্রপ।"""
    import core.observability.telemetry as tm

    inner = MagicMock()
    span = tm._RealSpan(inner)

    span.set_attribute("prompt", "leaky")            # ড্রপ — inner কল হয় না
    span.set_attribute("user_id", "u1")              # আকৃতি-১: (key, value) — পাস
    span.set_attribute({"http.url": "x", "ok": 2})   # আকৃতি-২: dict — canary ড্রপ, বৈধ পাস

    assert inner.set_attribute.call_args_list == [
        call(("user_id", "u1")),
        call({"ok": 2}),
    ]


def test_export_time_sanitizer_filters_raw_span_and_events() -> None:
    """# বাংলা মন্তব্য (AC2/AC4): raw tracer (auto-instrumentation-সমতুল্য) পথেও export-এ ছাঁকা হয়।"""
    pytest.importorskip("opentelemetry.sdk.trace")
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor

    import core.observability.telemetry as tm

    captured: list = []

    class FakeExporter:
        def export(self, spans):
            captured.extend(spans)
            return None

        def shutdown(self):
            return None

        def force_flush(self):
            return None

    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(tm._SanitizingExporter(FakeExporter())))
    tracer = provider.get_tracer("canary-test")

    with tracer.start_as_current_span("raw.call") as span:
        span.set_attribute("http.url", CANARY_KEYS["http.url"])
        span.set_attribute("http.method", "POST")
        span.set_attribute("user_id", "u1")
        span.add_event("evt", {"api_key": "sk-9", "http.route": "/r"})

    provider.force_flush()
    assert len(captured) == 1
    attrs = dict(captured[0].attributes)
    assert "http.url" not in attrs and "prompt" not in attrs
    assert attrs.get("http.method") == "POST" and attrs.get("user_id") == "u1"
    event_attrs = dict(captured[0].events[0].attributes)
    assert "api_key" not in event_attrs and event_attrs.get("http.route") == "/r"


def test_export_sanitizer_fail_closed_on_copy_error() -> None:
    """# বাংলা মন্তব্য: sanitizer নিজে ব্যর্থ হলে কোনো span export হয় না (fail-closed)।"""
    pytest.importorskip("opentelemetry.sdk.trace.export")
    from opentelemetry.sdk.trace.export import SpanExportResult

    import core.observability.telemetry as tm

    class BoomExporter:
        def export(self, spans):
            raise RuntimeError("boom")

    exporter = tm._SanitizingExporter(BoomExporter())
    result = exporter.export([object()])
    assert result == SpanExportResult.FAILURE


def test_export_sanitizer_noop_without_otel_sdk(monkeypatch) -> None:
    """# বাংলা মন্তব্য (AC4): OTel SDK না থাকলে trace_span no-op — sanitizer নির্মিতই হয় না।"""
    import core.observability.telemetry as tm

    monkeypatch.setattr(tm, "OTEL_AVAILABLE", False)
    with tm.trace_span("x", {"prompt": "leak"}) as span:
        span.set_attribute("token", "leak")  # no-op — কোনো exception নেই
    assert isinstance(span, tm._NoOpSpan)


def test_dropped_key_logs_name_only(caplog) -> None:
    """# বাংলা মন্তব্য (AC7): ড্রপ হলে key-এর নাম লগ হয় — মান কখনো নয়।"""
    import logging

    ap._log_dropped_key.cache_clear()  # বাংলা: রেট-লিমিট ক্যাশ পরিষ্কার — এই টেস্টে লগ নিশ্চিত
    with caplog.at_level(logging.DEBUG):
        ap.sanitize_generic({"api_key": "sk-super-secret-value-123"})
    joined = "\n".join(record.getMessage() for record in caplog.records)
    assert "api_key" in joined
    assert "sk-super-secret-value-123" not in joined
