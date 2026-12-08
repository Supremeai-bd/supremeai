# বাংলা মন্তব্য: contract_fuzz_guard (scripts/ci/contract_fuzz_guard.py) যে
# ক্র্যাশ-শ্রেণিটি ধরেছিল তার রিগ্রেশন কন্ট্র্যাক্ট — JSON বডি অবজেক্ট না হলে
# (array / number / string / null / bool) কোনো রুটই যেন 500 না দেয়। আগে
# POST /v1/chat/completions-এ non-object বডিতে `body.get(...)` AttributeError
# দিত ("'list' object has no attribute 'get'") এবং 500 হতো; এখন
# _execute_chat_completion-এ isinstance guard আছে এবং chat_completions
# _read_json_body (single-path বডি-যাচাই) ব্যবহার করে।
#
# চুক্তি: parse-first রুট = 400 (static বার্তা, অ্যাপ-নির্দিষ্ট নয়); auth-first
# রুট = 401; কোনো ক্ষেত্রেই 5xx নয়। CWE-209: রেসপন্সে কখনো exception text নয়।
#
# টেস্ট কাঠামো: Given-When-Then docstring-সহ (Rule #61)।

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

# বাংলা: fuzz যে বডি-শ্রেণিগুলোতে 500 পায় সেগুলো + boundary (null/bool/0)।
NON_OBJECT_BODIES = ["[]", "[null, null]", "3.14", '"str"', "null", "true", "0"]

# বাংলা: parse-first রুট — auth-এর আগেই বডি পড়ে, তাই non-object = 400।
PARSE_FIRST_ROUTES = [
    ("POST", "/v1/chat/completions"),
    ("POST", "/api/v1/stream/chat"),
    ("POST", "/v1/stream/chat"),
    ("POST", "/api/v1/user/preferences"),
    ("PUT", "/api/v1/user/preferences"),
    ("POST", "/auth/login"),
    ("POST", "/auth/register"),
]

# বাংলা: auth-first রুট — বেনামি কলে 401, তবে বডি কখনো 500 ট্রিগার করবে না।
AUTH_FIRST_ROUTES = [
    ("POST", "/api/v1/capabilities/execute"),
    ("POST", "/v1/capabilities/execute"),
    ("POST", "/v1/ui/generate"),
    ("POST", "/v1/conversations"),
    ("POST", "/v1/conversations/c-1/messages"),
]


@pytest.fixture(scope="module")
def client():
    """বাংলা: প্রোডাকশন gateway app-এর উপর TestClient (500 হলে response-এ ফেরত আসে,
    assertion-এ দেখা যায় — raise_server_exceptions=False)।"""
    from gateway.service.app import app

    return TestClient(app, raise_server_exceptions=False)


# ---------------------------------------------------------------------------
# Happy path (কন্ট্র্যাক্ট ভাঙলে না): valid object বডি এখনও auth পর্যন্ত পৌঁছায়
# ---------------------------------------------------------------------------


def test_valid_object_body_still_reaches_auth(client):
    """Given একটি বৈধ JSON object বডি
    When POST /v1/chat/completions কল হয় বেনামি কী ছাড়া
    Then উত্তর 401 (auth wall) — অর্থাৎ dict-guard স্বাভাবিক ফ্লো গিলে নেয়নি।"""
    resp = client.post("/v1/chat/completions", json={})
    assert resp.status_code == 401


def test_unparseable_json_body_is_400_static_message(client):
    """Given একটি বিকৃত (non-JSON) বডি
    When POST /v1/chat/completions কল হয়
    Then উত্তর 400 এবং বার্তাটি static — exception text ফাঁস হয় না (CWE-209)।"""
    resp = client.post(
        "/v1/chat/completions",
        content=b"{not json",
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 400
    detail = str(resp.json().get("detail", ""))
    assert "Invalid" in detail
    assert "Traceback" not in detail and "AttributeError" not in detail


# ---------------------------------------------------------------------------
# Sad path: non-object JSON বডি — ক্র্যাশ-শ্রেণির মূল চুক্তি
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("body", NON_OBJECT_BODIES)
@pytest.mark.parametrize("method,path", PARSE_FIRST_ROUTES)
def test_parse_first_routes_return_400_not_500(client, method, path, body):
    """Given একটি non-object JSON বডি (array/number/string/null/bool)
    When একটি parse-first রুট কল হয়
    Then উত্তর 400 — কখনো 500 নয় (regression: AttributeError -> 500)।"""
    resp = client.request(
        method, path, content=body.encode(), headers={"Content-Type": "application/json"}
    )
    assert resp.status_code == 400, f"{method} {path} body={body!r} -> {resp.status_code}"
    assert resp.status_code < 500


@pytest.mark.parametrize("body", NON_OBJECT_BODIES)
@pytest.mark.parametrize("method,path", AUTH_FIRST_ROUTES)
def test_auth_first_routes_never_500_on_non_object_body(client, method, path, body):
    """Given একটি non-object JSON বডি এবং বেনামি কলার
    When একটি auth-first রুট কল হয়
    Then উত্তর 4xx (401/400) — কখনো 5xx নয়।"""
    resp = client.request(
        method, path, content=body.encode(), headers={"Content-Type": "application/json"}
    )
    assert resp.status_code in (400, 401), f"{method} {path} body={body!r} -> {resp.status_code}"
    assert resp.status_code < 500


def test_stream_chat_alias_non_object_body_is_400(client):
    """Given stream-chat compatibility alias-এ non-object বডি
    When /api/v1/stream/chat কল হয়
    Then 400 — alias-ও একই single-path চুক্তিতে আছে।"""
    resp = client.post(
        "/api/v1/stream/chat", content=b"[1,2,3]", headers={"Content-Type": "application/json"}
    )
    assert resp.status_code == 400
    assert "Traceback" not in resp.text and "AttributeError" not in resp.text


def test_execute_chat_completion_guard_covers_alias_surface(client):
    """Given _execute_chat_completion-এর সব alias (compat সারফেস)
    When non-object body সেই সিল দিয়ে যায়
    Then 400 — কেন্দ্রীয় guard সব caller-ই রক্ষা করে (defence in depth)।"""
    for path in ("/v1/chat/completions", "/v1/stream/chat", "/api/v1/stream/chat"):
        resp = client.post(
            path, content=b'"scalar"', headers={"Content-Type": "application/json"}
        )
        assert resp.status_code == 400, f"{path} -> {resp.status_code}"
