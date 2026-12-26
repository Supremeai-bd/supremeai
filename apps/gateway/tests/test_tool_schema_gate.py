"""Bounded tool-argument schema gate (issue #7 ledger → audit digest P0 #251).

বাংলা: allowlisted সার্ভার-টুলের ঘোষিত ``parameters`` স্কিমা সার্ভার-সাইডে
enforce হয় কি না সেটাই এই suite পিন করে — required key, অজানা key, টাইপ,
integer বাউন্ড, bool≠int, string/array বাজেট ও fail-closed আচরণ। নেটওয়ার্ক
নেই: গেট ব্লক করলে handler চলেই না।
"""
from __future__ import annotations

import json
import sys
import types
from collections.abc import Callable

import pytest
from gateway.service.chat_tool_loop import _execute_tool_call_with_receipt
from gateway.service.tool_schema_gate import (
    MAX_ARG_BYTES,
    MAX_STRING_CHARS,
    validate_tool_arguments,
)

_WEB_SEARCH_PARAMS = {
    "type": "object",
    "properties": {
        "query": {"type": "string"},
        "max_results": {"type": "integer", "minimum": 1, "maximum": 5},
    },
    "required": ["query"],
}


def test_valid_arguments_pass_the_gate() -> None:
    assert validate_tool_arguments(_WEB_SEARCH_PARAMS, {"query": "dhaka weather"}) is None
    assert validate_tool_arguments(_WEB_SEARCH_PARAMS, {"query": "x", "max_results": 5}) is None


def test_missing_required_argument_is_rejected() -> None:
    error = validate_tool_arguments(_WEB_SEARCH_PARAMS, {})
    assert error is not None
    assert "missing required argument 'query'" in error


def test_unknown_argument_is_rejected() -> None:
    error = validate_tool_arguments(_WEB_SEARCH_PARAMS, {"query": "x", "evil": 1})
    assert error is not None
    assert "unexpected argument 'evil'" in error


def test_wrong_type_is_rejected() -> None:
    error = validate_tool_arguments(_WEB_SEARCH_PARAMS, {"query": 42})
    assert error is not None
    assert "'query' must be of type string" in error


def test_bool_is_not_integer() -> None:
    error = validate_tool_arguments(_WEB_SEARCH_PARAMS, {"query": "x", "max_results": True})
    assert error is not None
    assert "'max_results' must be an integer" in error


def test_out_of_bounds_integer_is_rejected() -> None:
    too_big = validate_tool_arguments(_WEB_SEARCH_PARAMS, {"query": "x", "max_results": 6})
    too_small = validate_tool_arguments(_WEB_SEARCH_PARAMS, {"query": "x", "max_results": 0})
    assert too_big is not None and "'max_results' must be <= 5" in too_big
    assert too_small is not None and "'max_results' must be >= 1" in too_small


def test_oversized_string_is_rejected() -> None:
    error = validate_tool_arguments(_WEB_SEARCH_PARAMS, {"query": "x" * (MAX_STRING_CHARS + 1)})
    assert error is not None
    assert "maximum length" in error


def test_oversized_payload_is_rejected() -> None:
    # string cap এড়িয়ে payload বাজেট ভাঙা যায় না — দুই সীমাই সক্রিয়।
    error = validate_tool_arguments(_WEB_SEARCH_PARAMS, {"query": "x" * 3_900, "pad": "y" * 14_000})
    assert error is not None
    assert "unexpected argument 'pad'" in error or "maximum" in error


def test_schemaless_spec_fails_closed() -> None:
    # স্কিমা নেই বা খালি properties = কোনো argument-ই গ্রহণযোগ্য নয় (allowlist নীতি)।
    assert validate_tool_arguments(None, {"query": "x"}) is not None
    assert validate_tool_arguments({}, {"query": "x"}) is not None


def test_open_url_schema_accepts_public_url_and_rejects_extra() -> None:
    params = {
        "type": "object",
        "properties": {"url": {"type": "string"}},
        "required": ["url"],
    }
    assert validate_tool_arguments(params, {"url": "https://example.com/page"}) is None
    error = validate_tool_arguments(params, {"url": "https://example.com", "follow": True})
    assert error is not None
    assert "unexpected argument 'follow'" in error


def test_nested_object_respects_depth_and_unknown_keys() -> None:
    params = {
        "type": "object",
        "properties": {
            "options": {
                "type": "object",
                "properties": {"depth": {"type": "integer", "minimum": 1}},
            }
        },
    }
    assert validate_tool_arguments(params, {"options": {"depth": 2}}) is None
    error = validate_tool_arguments(params, {"options": {"hidden": True}})
    assert error is not None
    assert "unexpected argument 'hidden'" in error


def test_non_serializable_arguments_are_rejected() -> None:
    error = validate_tool_arguments(_WEB_SEARCH_PARAMS, {"query": object()})
    assert error is not None
    assert "JSON-serializable" in error


@pytest.mark.asyncio
async def test_gate_blocks_before_handler_runs(monkeypatch) -> None:
    """গেট ব্লক করলে handler চলে না — রসিদ ``blocked``, সৎ error।"""
    called = {"count": 0}

    def _fake_search(query: str, max_results: int = 5) -> dict:
        called["count"] += 1
        return {"query": query, "results": []}

    # বাংলা: receipts মডিউলটি hermetic stub — গেট-টেস্টে DB/sqlalchemy চেইন
    # লাগে না (CI-র full deps-এ আসল মডিউলই থাকে, এটি শুধু parent-package
    # import-chain এড়ায়)।
    def _stub_receipt(capability: str, status: str, *, executor: str, detail: str | None = None, **_kw) -> dict:
        return {"capability": capability, "status": status, "executor": executor, "detail": detail}

    class _ReceiptsStub(types.ModuleType):
        """typed stub — make_receipt attribute ক্লাসে ডিক্লেয়ার্ড, suppression-মুক্ত।"""

        make_receipt: Callable[..., dict]
        evidence_digest: Callable[..., str]

    for mod_name in ("core.agents", "core.agents.framework", "core.agents.framework.capability_receipts"):
        monkeypatch.setitem(sys.modules, mod_name, types.ModuleType(mod_name))
    receipt_stub = _ReceiptsStub("core.agents.framework.capability_receipts")
    receipt_stub.make_receipt = _stub_receipt
    receipt_stub.evidence_digest = lambda _output: "postcondition:sha256:" + "0" * 64
    monkeypatch.setitem(sys.modules, "core.agents.framework.capability_receipts", receipt_stub)

    import gateway.service.chat_tool_loop as loop

    loop._REGISTRY["web_search"] = loop.ToolSpec(
        name="web_search",
        description="fake",
        parameters=_WEB_SEARCH_PARAMS,
        handler=_fake_search,
    )
    try:
        payload, receipt = await _execute_tool_call_with_receipt(
            "web_search", json.dumps({"query": "x", "max_results": 99})
        )
        assert "must be <= 5" in payload["error"]
        assert receipt["status"] == "blocked"
        assert called["count"] == 0
    finally:
        loop._REGISTRY.pop("web_search", None)


def test_payload_budget_constant_is_bounded() -> None:
    assert 0 < MAX_ARG_BYTES <= 64_000
