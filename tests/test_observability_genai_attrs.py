"""GenAI semconv attribute mapping layer (issue #2255).

Pins: the bounded 8-attribute allowlist, friendly→canonical name mapping,
allowlist-বহির্ভূত key drop (prompt/response text ও secrets কখনো span-এ যাবে না),
primitive value passthrough with nested-drop, এবং trace_agent_step/trace_span wiring।
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from core.observability.genai_attrs import (
    GENAI_ALLOWED_KEYS,
    GENAI_ATTR_MAP,
    map_genai_attributes,
)

# বাংলা মন্তব্য: ইস্যু #2255-এর বাউন্ডেড ৮টি ক্যানোনিকাল নাম — এই সেট হুবহু পিন।
EXPECTED_CANONICAL = {
    "gen_ai.operation.name",
    "gen_ai.provider.name",
    "gen_ai.request.model",
    "gen_ai.response.model",
    "gen_ai.usage.input_tokens",
    "gen_ai.usage.output_tokens",
    "gen_ai.conversation.id",
    "error.type",
}


def test_allowlist_pins_exactly_the_issue_bounded_eight() -> None:
    """# বাংলা মন্তব্য: allowlist কেবল ইস্যু-ঘোষিত ৮টি নাম — বেশি/কম কিছু থাকতে পারে না।"""
    assert set(GENAI_ATTR_MAP.values()) == EXPECTED_CANONICAL
    assert len(GENAI_ATTR_MAP) == 8
    assert GENAI_ALLOWED_KEYS == frozenset(EXPECTED_CANONICAL)


def test_friendly_keys_map_to_genai_semconv_names() -> None:
    """# বাংলা মন্তব্য: প্রতিটি friendly key-এর ক্যানোনিকাল নাম পিন।"""
    src = {
        "operation": "chat",
        "provider": "openai",
        "request_model": "gpt-x",
        "response_model": "gpt-x",
        "input_tokens": 12,
        "output_tokens": 34,
        "conversation_id": "c-1",
        "error_type": "RateLimitError",
    }
    mapped = map_genai_attributes(src)
    assert mapped == {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "openai",
        "gen_ai.request.model": "gpt-x",
        "gen_ai.response.model": "gpt-x",
        "gen_ai.usage.input_tokens": 12,
        "gen_ai.usage.output_tokens": 34,
        "gen_ai.conversation.id": "c-1",
        "error.type": "RateLimitError",
    }


def test_canonical_keys_pass_through_unchanged() -> None:
    """# বাংলা মন্তব্য: ইতিমধ্যে ক্যানোনিকাল রূপে আসা key হাতে বসানো ছাড়াই পাস হয়।"""
    src = {"gen_ai.request.model": "m-1", "error.type": "TimeoutError"}
    assert map_genai_attributes(src) == src


def test_non_allowlisted_keys_dropped() -> None:
    """# বাংলা মন্তব্য: prompt/response text ও secret — যেকোনো নামে আসুক, drop।"""
    src = {
        "prompt": "secret prompt text",
        "response_text": "model output",
        "api_key": "sk-secret-value",
        "gen_ai.prompt": "leak attempt",
        "messages": [{"role": "user", "content": "leak"}],
        "conversation_id": "keep",
    }
    assert map_genai_attributes(src) == {"gen_ai.conversation.id": "keep"}


def test_none_and_empty_attributes_map_to_empty() -> None:
    """# বাংলা মন্তব্য: None/খালি input → খালি dict — call-site ডিফল্ট অপরিবর্তিত।"""
    assert map_genai_attributes(None) == {}
    assert map_genai_attributes({}) == {}


def test_primitive_values_passthrough_nested_dropped() -> None:
    """# বাংলা মন্তব্য: primitive ও primitive-সিকোয়েন্স value হুবহু পাস; nested/None value drop।"""
    src = {
        "input_tokens": 7,
        "provider": ["a", "b"],
        "operation": {"nested": "hidden"},
        "response_model": None,
    }
    mapped = map_genai_attributes(src)
    assert mapped == {
        "gen_ai.usage.input_tokens": 7,
        "gen_ai.provider.name": ("a", "b"),
    }


def test_non_string_key_dropped() -> None:
    """# বাংলা মন্তব্য: non-string key semconv-এ বৈধ নয় — drop।"""
    assert map_genai_attributes({12: "n", "operation": "ok"}) == {"gen_ai.operation.name": "ok"}


def test_trace_span_wires_mapped_attributes_to_otel_span() -> None:
    """# বাংলা মন্তব্য: GenAI এন্ট্রি-পয়েন্ট (trace_genai_span, issue #1012) এ দেওয়া attributes span পর্যন্ত ম্যাপড রূপেই পৌঁছায়।"""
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


def test_trace_agent_step_wires_mapped_attributes_to_otel_span() -> None:
    """# বাংলা মন্তব্য: trace_agent_step-ও একই allowlist দিয়ে যায় — ডুপ্লিকেট পথ নেই।"""
    pytest.importorskip("opentelemetry.sdk.trace")
    import core.observability.telemetry as tm

    tracer = MagicMock()
    captured: dict = {}

    def start(name, attributes=None, **kwargs):
        captured["attributes"] = attributes
        return MagicMock()

    tracer.start_as_current_span = MagicMock(side_effect=start)
    with patch.object(tm, "_tracer", tracer):
        with tm.trace_agent_step("step", {"input_tokens": 5, "prompt": "no-leak"}):
            pass
    assert captured["attributes"] == {"gen_ai.usage.input_tokens": 5}


def test_telemetry_uses_single_mapping_source() -> None:
    """# বাংলা মন্তব্য: mapping layer কেবল পলিসি-স্তরে একস্থানে ব্যবহৃত — DRY pin (issue #1012-এ হালনাগাদ)।"""
    import inspect

    import core.observability.telemetry as tm
    import core.observability.attr_policy as ap

    # বাংলা: পলিসি-স্তর mapping layer-কে সরাসরি ব্যবহার করে; telemetry সেটির মাধ্যমে যায়।
    assert "map_genai_attributes" in inspect.getsource(ap)
    assert "apply_policy" in inspect.getsource(tm)
    # gen_ai.* লিটারাল কেবল genai_attrs.py-তে পিন — telemetry.py/attr_policy.py-তে নয়।
    assert "gen_ai." not in inspect.getsource(tm)
    assert "gen_ai." not in inspect.getsource(ap)
