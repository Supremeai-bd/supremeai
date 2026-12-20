"""Chat-path server-side tool loop (CAPABILITY_REALITY_MATRIX §4.1).

বাংলা: ``execute_tools: true`` opt-in-এ (``tools`` ঐচ্ছিক — সার্ভার
openai_tool_schemas() ভরে) অথবা auto-mode-এ (গভীর জ্ঞান-প্রশ্ন, kill-switch
``SUPREMEAI_AUTO_TOOLS=0``) গেটওয়ে নিজে সীমিত ReAct-চক্র চালায় — allowlisted
R0 সার্ভার-টুল (web_search/open_url) ছাড়া কিছুই চলে না, বাজেট শেষে
``finish_reason: "tool_calls"`` অক্ষত থাকে। tool_calls passthrough-ও এখানেই পিন হয়।
"""
from __future__ import annotations

import importlib
import json
import sys

import pytest
from fastapi.testclient import TestClient

from gateway.service.chat_tool_loop import (
    MAX_TOOL_CALLS_PER_TURN,
    MAX_TOOL_ITERATIONS,
    execute_tool_call,
    extract_tool_calls,
    run_server_tool_loop,
)


def _tool_response(call_id: str, name: str, arguments: str) -> dict:
    return {
        "id": "chatcmpl-x",
        "object": "chat.completion",
        "model": "supremeai-api",
        "choices": [
            {
                "index": 0,
                "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {"name": name, "arguments": arguments},
                        }
                    ],
                },
            }
        ],
    }


def _text_response(text: str, finish: str = "stop") -> dict:
    return {
        "id": "chatcmpl-y",
        "object": "chat.completion",
        "model": "supremeai-api",
        "choices": [{"index": 0, "finish_reason": finish, "message": {"role": "assistant", "content": text}}],
    }


# --------------------------------------------------------------------------- #
# run_server_tool_loop — চক্র সেমান্টিক্স
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_loop_executes_allowlisted_tool_then_returns_final(monkeypatch):
    """মডেল web_search চাইলে সার্ভার-টুল চলে, ফল হিস্টোরিতে ফেরত, চূড়ান্ত উত্তর।"""
    # core.search-এর হালকা স্টাব (স্যান্ডবক্সে SSOT সার্চ নেটওয়ার্ক-মুক্ত) —
    # handler লেজি ইমপোর্টে sys.modules থেকেই এটি পাবে।
    fake_search = type(sys)("core.search")
    fake_search.web_search = lambda query, limit: [{"title": "T", "url": "https://e.com", "snippet": query}]
    monkeypatch.setitem(sys.modules, "core.search", fake_search)

    calls: list[dict] = []

    async def upstream(body):
        calls.append(body)
        if len(calls) == 1:
            return _tool_response("call_1", "web_search", json.dumps({"query": "dhaka weather"}))
        return _text_response("sunny in Dhaka")

    body = {"messages": [{"role": "user", "content": "weather?"}], "model": "supremeai-api"}
    response, info = await run_server_tool_loop(body, upstream)

    assert response["choices"][0]["message"]["content"] == "sunny in Dhaka"
    assert info["executed"] == ["web_search"]
    assert info["iterations"] == 2
    # দ্বিতীয় upstream কলের হিস্টোরিতে assistant tool_calls + role:"tool" ফল আছে
    second_messages = calls[1]["messages"]
    tool_turns = [m for m in second_messages if m.get("role") == "tool"]
    assert len(tool_turns) == 1
    assert tool_turns[0]["tool_call_id"] == "call_1"
    assert "dhaka weather" in tool_turns[0]["content"]
    assert calls[1].get("_tool_iteration") is True
    assert calls[1].get("execute_tools") is False
    assert calls[1].get("stream") is False


@pytest.mark.asyncio
async def test_non_allowlisted_tool_gets_honest_refusal(monkeypatch):
    """রেজিস্ট্রির বাইরের টুল = স্পষ্ট refusal result, কোনো এক্সিকিউশন নেই।"""
    calls: list[dict] = []

    async def upstream(body):
        calls.append(body)
        if len(calls) == 1:
            return _tool_response("call_1", "delete_everything", json.dumps({"scope": "all"}))
        return _text_response("I cannot run that tool")

    body = {"messages": [{"role": "user", "content": "do it"}]}
    response, info = await run_server_tool_loop(body, upstream)
    assert response["choices"][0]["message"]["content"] == "I cannot run that tool"
    assert info["executed"] == ["delete_everything"]  # চেষ্টা হয়েছে, চলেনি
    tool_turns = [m for m in calls[1]["messages"] if m.get("role") == "tool"]
    assert "not allowlisted" in tool_turns[0]["content"]


@pytest.mark.asyncio
async def test_iteration_budget_ends_with_honest_tool_calls_terminal():
    """বাজেট শেষে response-এর tool_calls/finish_reason অক্ষত — বানানো উত্তর নয়।"""

    async def upstream(body):
        return _tool_response("call_x", "web_search", json.dumps({"query": "loop"}))

    body = {"messages": [{"role": "user", "content": "never ends"}]}
    response, info = await run_server_tool_loop(body, upstream)
    assert info["iterations"] == MAX_TOOL_ITERATIONS
    message = response["choices"][0]["message"]
    assert message["tool_calls"][0]["id"] == "call_x"
    assert response["choices"][0]["finish_reason"] == "tool_calls"


@pytest.mark.asyncio
async def test_call_budget_exhaustion_keeps_tool_calls_for_client():
    """এক রেসপন্সে বাজেটের বেশি tool_calls = কোনো কিছুই নির্বাচন করা হয় না।"""

    async def upstream(body):
        calls = [
            {"id": f"c{i}", "type": "function", "function": {"name": "web_search", "arguments": "{}"}}
            for i in range(MAX_TOOL_CALLS_PER_TURN + 1)
        ]
        return {
            "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {"role": "assistant", "content": None, "tool_calls": calls}}]
        }

    body = {"messages": [{"role": "user", "content": "many"}]}
    response, info = await run_server_tool_loop(body, upstream)
    assert info["executed"] == []  # আংশিক কার্যকরণ নেই
    assert len(response["choices"][0]["message"]["tool_calls"]) == MAX_TOOL_CALLS_PER_TURN + 1


@pytest.mark.asyncio
async def test_no_tool_calls_means_single_passthrough_call():
    async def upstream(body):
        upstream.calls += 1
        return _text_response("hello")

    upstream.calls = 0
    response, info = await run_server_tool_loop({"messages": [{"role": "user", "content": "hi"}]}, upstream)
    assert upstream.calls == 1
    assert response["choices"][0]["message"]["content"] == "hello"
    assert info == {"executed": [], "iterations": 1, "server_side": True}


# --------------------------------------------------------------------------- #
# extract_tool_calls + execute_tool_call — খাম ও গেট
# --------------------------------------------------------------------------- #
def test_extract_tool_calls_rejects_malformed_envelopes():
    assert extract_tool_calls({}) == []
    assert extract_tool_calls({"choices": []}) == []
    bad = _tool_response("c1", "web_search", "{}")
    bad["choices"][0]["message"]["tool_calls"][0]["function"] = {"name": "web_search"}  # arguments নেই
    assert extract_tool_calls(bad) == []
    good = _tool_response("c1", "web_search", "{}")
    assert len(extract_tool_calls(good)) == 1


@pytest.mark.asyncio
async def test_execute_tool_call_gates():
    refusal = await execute_tool_call("shell", "ls")
    assert "not allowlisted" in refusal["error"]
    assert "web_search" in refusal["allowed_tools"]

    bad_args = await execute_tool_call("web_search", "not-json")
    assert "invalid tool arguments" in bad_args["error"]

    missing = await execute_tool_call("web_search", json.dumps({"wrong": 1}))
    assert "invalid arguments" in missing["error"] or "query" in str(missing)

    empty = await execute_tool_call("web_search", json.dumps({"query": "  "}))
    assert "error" in empty


@pytest.mark.asyncio
async def test_open_url_tool_reuses_ssrf_protected_fetcher(monkeypatch):
    """open_url = url_open.fetch_url_context পুনঃব্যবহার (DRY) — নতুন নেটওয়ার্ক কোড নেই।"""
    from gateway.service import url_open

    seen: dict = {}

    def fake_fetch(messages):
        seen["messages"] = messages
        return {"url": "https://example.com", "page": {"success": True, "title": "Example", "content": "body", "links": []}}

    monkeypatch.setattr(url_open, "fetch_url_context", fake_fetch)
    result = await execute_tool_call("open_url", json.dumps({"url": "https://example.com"}))
    assert result["result"]["title"] == "Example"
    assert seen["messages"][0]["content"] == "https://example.com"

    monkeypatch.setattr(url_open, "fetch_url_context", lambda messages: None)
    failed = await execute_tool_call("open_url", json.dumps({"url": "https://x.com"}))
    assert failed["result"]["error"] == "page could not be opened"


# --------------------------------------------------------------------------- #
# Wiring: /v1/chat/completions রুট (execute_tools opt-in + stream wrap)
# --------------------------------------------------------------------------- #
def _client_and_fake(monkeypatch, scripted: list[dict]):
    edge = importlib.import_module("gateway.service.app")
    fake_client = TestClient(edge.app)
    monkeypatch.setattr(edge, "_verify_client_auth", lambda *args, **kwargs: True)
    seen: list[dict] = []

    async def fake_upstream(request, body, key):
        seen.append(json.loads(json.dumps(body)))
        return scripted.pop(0)

    monkeypatch.setattr(edge, "_tool_loop_upstream", fake_upstream)
    return fake_client, seen


def _post_body(**overrides):
    body = {
        "model": "supremeai-api",
        "messages": [{"role": "user", "content": "weather in dhaka?"}],
        "tools": [{"type": "function", "function": {"name": "web_search", "parameters": {"type": "object"}}}],
        "execute_tools": True,
    }
    body.update(overrides)
    return body


def test_route_execute_tools_runs_loop_and_stamps_metadata(monkeypatch):
    scripted = [
        _tool_response("call_1", "web_search", json.dumps({"query": "dhaka weather"})),
        _text_response("sunny"),
    ]
    client, seen = _client_and_fake(monkeypatch, scripted)
    response = client.post("/v1/chat/completions", json=_post_body(), headers={"X-SupremeAI-Key": "k"})
    assert response.status_code == 200
    data = response.json()
    assert data["choices"][0]["message"]["content"] == "sunny"
    assert data["tool_loop"] == {"executed": ["web_search"], "iterations": 2, "server_side": True}
    assert len(seen) == 2
    # লুপের প্রতিটি upstream কল নিরাপদ ফ্ল্যাগে যায় (রিকার্সন-প্রতিরোধ)
    assert seen[0].get("_tool_iteration") is True
    assert seen[0].get("execute_tools") is False
    assert seen[0]["messages"][0]["content"] == "weather in dhaka?"
    assert seen[1].get("_tool_iteration") is True


def test_route_stream_wraps_final_answer_as_sse(monkeypatch):
    scripted = [
        _tool_response("call_1", "web_search", json.dumps({"query": "x"})),
        _text_response("done"),
    ]
    client, seen = _client_and_fake(monkeypatch, scripted)
    response = client.post("/v1/chat/completions", json=_post_body(stream=True), headers={"X-SupremeAI-Key": "k"})
    assert response.status_code == 200
    text = response.text
    assert '"content": "done"' in text or '"content":"done"' in text
    assert text.rstrip().endswith("data: [DONE]")
    assert seen[1].get("stream") is False  # লুপ অভ্যন্তরীণভাবে non-stream


def test_route_execute_tools_without_tools_fills_server_specs(monkeypatch):
    """wiring fix (#teach): execute_tools আছে, tools নেই → সার্ভার
    openai_tool_schemas() দিয়ে ভরে loop চলে (client schema পাঠাতে বাধ্য নয়)।"""
    scripted = [
        _tool_response("call_1", "web_search", json.dumps({"query": "x"})),
        _text_response("done"),
    ]
    client, seen = _client_and_fake(monkeypatch, scripted)
    body = {
        "model": "supremeai-api",
        "messages": [{"role": "user", "content": "weather in dhaka?"}],
        "execute_tools": True,
    }
    response = client.post("/v1/chat/completions", json=body, headers={"X-SupremeAI-Key": "k"})
    assert response.status_code == 200
    data = response.json()
    assert data["choices"][0]["message"]["content"] == "done"
    assert data["tool_loop"]["executed"] == ["web_search"]
    tool_names = [t["function"]["name"] for t in seen[0].get("tools", [])]
    assert "web_search" in tool_names and "open_url" in tool_names


def test_auto_tool_loop_for_deep_knowledge_question(monkeypatch):
    """auto-mode (#teach): গভীর জ্ঞান-প্রশ্নে execute_tools ছাড়াই loop চলে —
    মডেল নিজেই web_search/open_url দিয়ে পৃষ্ঠা খুলতে/তথ্য আনতে পারে।"""
    scripted = [_text_response("answer straight")]
    client, seen = _client_and_fake(monkeypatch, scripted)
    body = {
        "model": "supremeai-api",
        "messages": [{"role": "user", "content": "who invented the telephone?"}],
    }
    response = client.post("/v1/chat/completions", json=body, headers={"X-SupremeAI-Key": "k"})
    assert response.status_code == 200
    assert response.json()["choices"][0]["message"]["content"] == "answer straight"
    # loop-এর upstream কল নিরাপদ ফ্ল্যাগে গেছে
    assert seen[0].get("_tool_iteration") is True


def test_auto_tool_loop_kill_switch_and_greeting_skip(monkeypatch):
    edge = importlib.import_module("gateway.service.app")
    client = TestClient(edge.app)
    monkeypatch.setattr(edge, "_verify_client_auth", lambda *args, **kwargs: True)
    loop = type("Recorder", (), {"called": 0})()

    async def fake_loop(*args, **kwargs):
        loop.called += 1
        raise AssertionError("loop must not run")

    monkeypatch.setattr(edge, "_run_server_tool_loop", fake_loop)
    monkeypatch.setattr(edge, "compile_chat_context", None)
    headers = {"X-SupremeAI-Key": "k"}
    # kill-switch: factual প্রশ্ন হলেও loop নয়
    monkeypatch.setenv("SUPREMEAI_AUTO_TOOLS", "0")
    body = {"model": "supremeai-api", "messages": [{"role": "user", "content": "who is napoleon?"}]}
    assert client.post("/v1/chat/completions", json=body, headers=headers).status_code == 503
    # greeting/chat → auto নয় (kill-switch খোলা থাকলেও)
    monkeypatch.delenv("SUPREMEAI_AUTO_TOOLS", raising=False)
    body = {"model": "supremeai-api", "messages": [{"role": "user", "content": "hello!"}]}
    assert client.post("/v1/chat/completions", json=body, headers=headers).status_code == 503
    assert loop.called == 0


# --------------------------------------------------------------------------- #
# Studio normal chat (/api/v1/stream/chat) — auto-tools on/off (#2166 AC-2)
# --------------------------------------------------------------------------- #
def test_studio_stream_chat_auto_tools_on_runs_loop(monkeypatch):
    """Studio সাধারণ চ্যাটও একই ইঞ্জিন: factual প্রশ্নে auto-mode-এ loop চলে।

    বাংলা (#2166): আগে ডকে লেখা ছিল Studio normal chat কখনো Gateway tool loop
    চালায় না — এই টেস্ট সেই ভুল ধারণা পিন করে: auto-mode default on।
    """
    scripted = [_text_response("answer via tools")]
    client, seen = _client_and_fake(monkeypatch, scripted)
    monkeypatch.delenv("SUPREMEAI_AUTO_TOOLS", raising=False)
    response = client.post(
        "/api/v1/stream/chat",
        json={"message": "who invented the telephone?"},
        headers={"X-SupremeAI-Key": "k"},
    )
    assert response.status_code == 200
    assert len(seen) == 1
    # লুপের upstream কল নিরাপদ ফ্ল্যাগে, non-stream ও execute_tools বন্ধ অবস্থায় যায়
    assert seen[0].get("_tool_iteration") is True
    assert seen[0].get("stream") is False
    assert seen[0].get("execute_tools") is False
    text = response.text
    assert '"content": "answer via tools"' in text or '"content":"answer via tools"' in text
    assert text.rstrip().endswith("data: [DONE]")


def test_studio_stream_chat_auto_tools_off_skips_loop(monkeypatch):
    """kill-switch (``SUPREMEAI_AUTO_TOOLS=0``): Studio চ্যাটে loop চলে না।"""
    edge = importlib.import_module("gateway.service.app")
    client = TestClient(edge.app)
    monkeypatch.setattr(edge, "_verify_client_auth", lambda *args, **kwargs: True)
    loop = type("Recorder", (), {"called": 0})()

    async def fake_loop(*args, **kwargs):
        loop.called += 1
        raise AssertionError("loop must not run")

    monkeypatch.setattr(edge, "_run_server_tool_loop", fake_loop)
    monkeypatch.setattr(edge, "compile_chat_context", None)
    monkeypatch.setenv("SUPREMEAI_AUTO_TOOLS", "0")
    response = client.post(
        "/api/v1/stream/chat",
        json={"message": "who invented the telephone?"},
        headers={"X-SupremeAI-Key": "k"},
    )
    # সাধারণ চ্যাট পথে পৌঁছেছে (test env-এ context compiler নেই → সৎ 503), loop নয়
    assert response.status_code == 503
    assert loop.called == 0


def test_studio_stream_chat_explicit_execute_tools_survives_kill_switch(monkeypatch):
    """kill-switch চালু থাকলেও client-এর স্পষ্ট ``execute_tools: true`` loop চালায়।"""
    scripted = [_text_response("explicit answer")]
    client, seen = _client_and_fake(monkeypatch, scripted)
    monkeypatch.setenv("SUPREMEAI_AUTO_TOOLS", "0")
    response = client.post(
        "/api/v1/stream/chat",
        json={"message": "hello!", "execute_tools": True},
        headers={"X-SupremeAI-Key": "k"},
    )
    assert response.status_code == 200
    assert len(seen) == 1 and seen[0].get("_tool_iteration") is True
