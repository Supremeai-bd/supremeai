"""gateway/tests/test_web_grounding.py — সোর্স-রুটিং ও লাইভ সংগ্রহ-শিক্ষা (#teach)।

ধাপ ১ (তাৎক্ষণিক ইন্টারনেট সংগ্রহ), ধাপ ২ (কোন সোর্স থেকে কী আনবে), ও
ধাপ ৩ (প্রেজেন্টেশন চুক্তি) — তিনটিরই guard-টেস্ট। সব ফেইল-ওপেন চুক্তি
অক্ষত থাকতে হবে (total failure → None; results = DATA)।
"""
from __future__ import annotations

from gateway.service import context_compiler
from gateway.service import web_grounding


# --------------------------------------------------------------------------- #
# ধাপ ২: সোর্স-রুটিং — কোন ধরনের প্রশ্নে কোন সোর্স
# --------------------------------------------------------------------------- #
def test_classify_fresh_queries():
    assert web_grounding.classify_query("latest news about the election") == "fresh"
    assert web_grounding.classify_query("আজকের খবর কী?") == "fresh"
    assert web_grounding.classify_query("ekhon dam koto rice er?") == "fresh"


def test_classify_factual_queries():
    assert web_grounding.classify_query("who invented the telephone?") == "factual"
    assert web_grounding.classify_query("explain quantum entanglement") == "factual"
    assert web_grounding.classify_query("ফটোসিন্থেসিস কী?") == "factual"
    assert web_grounding.classify_query("ki hoy machine learning e?") == "factual"


def test_classify_skips_greeting_chat_and_creative():
    assert web_grounding.classify_query("") is None
    assert web_grounding.classify_query("ki khobor bhai?") is None
    assert web_grounding.classify_query("hello!") is None
    # গল্প/সৃজনশীল অনুরোধ — সার্চ নয় (পুরনো চুক্তি অক্ষত)।
    assert web_grounding.classify_query("ekta golpo lekho ekta bagh niye") is None


def test_detect_web_need_uses_classifier():
    assert web_grounding.detect_web_need([{"role": "user", "content": "who won the match?"}])
    assert web_grounding.detect_web_need([{"role": "user", "content": "আজকের আবহাওয়া কেমন?"}])
    assert not web_grounding.detect_web_need([{"role": "user", "content": "thanks a lot"}])
    assert not web_grounding.detect_web_need([])


def test_route_sources_table():
    plan = web_grounding.route_sources("what is photosynthesis?")
    assert plan["query_class"] == "factual"
    assert plan["sources"] == ["web_search", "open_url"]
    plan = web_grounding.route_sources("today's weather in dhaka")
    assert plan["query_class"] == "fresh"
    assert plan["sources"] == ["web_search"]
    plan = web_grounding.route_sources("hello")
    assert plan["query_class"] is None
    assert plan["sources"] == []
    # fallback সোর্স: অভ্যন্তরীণ answer webhook — টেবিলে শেখানো আছে।
    assert "answer_webhook" in web_grounding.SOURCE_ROUTING_TABLE["webhook"]["sources"]


# --------------------------------------------------------------------------- #
# ধাপ ১: তাৎক্ষণিক সংগ্রহ — লাইভ সার্চ + query_class, fail-open অক্ষত
# --------------------------------------------------------------------------- #
def test_fetch_web_context_includes_query_class(monkeypatch):
    monkeypatch.delenv("SUPREMEAI_WEB_GROUNDING", raising=False)
    monkeypatch.delenv("SUPREMEAI_ANSWER_WEBHOOK_URL", raising=False)
    fake = [{"title": "T", "url": "https://example.org/a", "snippet": "S"}]
    monkeypatch.setattr("core.search.web_search", lambda q, limit=5: fake)
    out = web_grounding.fetch_web_context([{"role": "user", "content": "who wrote Hamlet?"}])
    assert out is not None
    assert out["query_class"] == "factual"
    assert out["results"] == fake


def test_fetch_web_context_total_failure_stays_fail_open(monkeypatch):
    monkeypatch.delenv("SUPREMEAI_WEB_GROUNDING", raising=False)
    monkeypatch.delenv("SUPREMEAI_ANSWER_WEBHOOK_URL", raising=False)

    def boom(q, limit=5):
        raise RuntimeError("no network")

    monkeypatch.setattr("core.search.web_search", boom)
    # সম্পূর্ণ ব্যর্থতা + webhook নেই → ঠিক আগের মতোই None।
    assert web_grounding.fetch_web_context([{"role": "user", "content": "who is napoleon?"}]) is None


def test_fetch_web_context_kill_switch(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_WEB_GROUNDING", "0")
    assert web_grounding.fetch_web_context([{"role": "user", "content": "who is napoleon?"}]) is None


# --------------------------------------------------------------------------- #
# Webhook fallback (শূন্য খরচের fallback চেইন: internet → webhook → মডেল)
# --------------------------------------------------------------------------- #
def test_webhook_fallback_answers_when_search_empty(monkeypatch):
    monkeypatch.delenv("SUPREMEAI_WEB_GROUNDING", raising=False)
    monkeypatch.setenv("SUPREMEAI_ANSWER_WEBHOOK_URL", "https://hooks.example.org/answer")
    monkeypatch.setattr("core.search.web_search", lambda q, limit=5: [])
    captured = {}

    def fake_fetch(messages):
        captured["url"] = messages[0]["content"]
        return {"url": messages[0]["content"], "page": {"success": True, "content": "order #42 is shipped"}}

    monkeypatch.setattr("gateway.service.url_open.fetch_url_context", fake_fetch)
    out = web_grounding.fetch_web_context([{"role": "user", "content": "amar order koi?"}])
    assert out is not None
    assert out["webhook_answer"] == "order #42 is shipped"
    assert captured["url"].startswith("https://hooks.example.org/answer?")
    assert "q=" in captured["url"]


def test_webhook_absent_keeps_previous_contract(monkeypatch):
    monkeypatch.delenv("SUPREMEAI_WEB_GROUNDING", raising=False)
    monkeypatch.delenv("SUPREMEAI_ANSWER_WEBHOOK_URL", raising=False)
    monkeypatch.setattr("core.search.web_search", lambda q, limit=5: [])
    out = web_grounding.fetch_web_context([{"role": "user", "content": "who is napoleon?"}])
    assert out is not None and "webhook_answer" not in out


# --------------------------------------------------------------------------- #
# ধাপ ৩: প্রেজেন্টেশন চুক্তি — কম্পাইল-টাইম নিয়ম system-এ, ফল DATA হিসেবে
# --------------------------------------------------------------------------- #
def test_compiler_teaches_web_answer_presentation():
    out = context_compiler.compile_chat_context(
        messages=[{"role": "user", "content": "who invented the telephone?"}],
        web_context={
            "query_class": "factual",
            "results": [{"title": "Bell", "url": "https://example.org/bell", "snippet": "patented 1876"}],
            "webhook_answer": "internal note: nothing",
        },
    )
    system_text = str(out[0])
    assert "Web answer presentation" in system_text
    assert "Sources:" in system_text
    assert "Answer webhook" in system_text
    # ফল কখনো instruction নয় — untrusted DATA block-এ।
    body = str(out)
    assert "web_search_results" in body
    assert "webhook_answer" in body


def test_compiler_without_web_data_has_no_web_rules():
    out = context_compiler.compile_chat_context(
        messages=[{"role": "user", "content": "hello"}],
    )
    system_text = str(out[0])
    assert "Web answer presentation" not in system_text
    assert "Answer webhook" not in system_text
