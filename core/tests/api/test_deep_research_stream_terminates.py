"""core/tests/api/test_deep_research_stream_terminates.py — অডিট ২০২৬-১২-০৯ (P0-৬)।

বাংলা: `deep_research_stream`-এর bug ছিল নীরব ও মারাত্মক। পাইপলাইন এক্সেপশন
ছুড়লে `run_and_yield`-এর `done_event = True` লাইনটাই চালানো হতো না, ফলে
`while not done_event or step_queue` লুপ অনন্তকাল ঘুরত আর `await pipeline_task`
পৌঁছাত না — SSE স্ট্রিম কখনো `data: [DONE]` দিত না। ক্লায়েন্ট চিরকাল অপেক্ষা
করত, আর CI-তে `gateway/tests` স্যুট ১৬ মিনিটেও শেষ হয়নি (৬০-মিনিট বাজেট খেয়েছে)।

এই টেস্টগুলো ইচ্ছাকৃতভাবে `asyncio.wait_for` দিয়ে সময়-সীমা বসায়: হ্যাং ফিরলে
পরীক্ষাটি **ঝুলবে না, ব্যর্থ হবে** এবং ঠিক কোন প্রতিশ্রুতি ভেঙেছে তা বলবে।
এটাই মূল পার্থক্য — আগের অবস্থায় টেস্টও ঝুলত, তাই কেউ জানত না।
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from core.api.routes import deep_research as dr

pytestmark = pytest.mark.anyio

#: হ্যাং ধরা পড়ার সময়সীমা। সঠিক পথ ১ সেকেন্ডের অনেক কমে শেষ হয়; ৫ সেকেন্ড
#: মানে ধীর স্যান্ডবক্সেও ভুয়া-ব্যর্থ হবে না, অথচ অনন্ত অপেক্ষা ধরবে।
HANG_BUDGET_SECONDS = 5.0


def _parse_sse(chunks: list[str]) -> list[str]:
    """SSE বডি → `data:` পেলোডের তালিকা (``[DONE]`` সহ)।"""
    payloads: list[str] = []
    for chunk in chunks:
        for line in chunk.splitlines():
            if line.startswith("data: "):
                payloads.append(line[len("data: ") :])
    return payloads


async def _drain(generator: Any) -> list[str]:
    """জেনারেটর শেষ পর্যন্ত পড়ি — সময়সীমা সহ, যাতে হ্যাং = ব্যর্থতা।"""

    async def _collect() -> list[str]:
        chunks: list[str] = []
        async for chunk in generator:
            chunks.append(chunk)
        return chunks

    return await asyncio.wait_for(_collect(), timeout=HANG_BUDGET_SECONDS)


class _FakeRequest:
    """`request.is_disconnected()` কেবল দরকার — কখনো সংযোগ ছাড়া হয় না।"""

    async def is_disconnected(self) -> bool:
        return False


class _FakePayload:
    query = "terminate me"
    max_steps = 3


@pytest.fixture()
def _no_db(monkeypatch):
    """ডাটাবেস ছাড়া চলার অবস্থা — `_save_session` নীরবে ফিরে যায়।"""
    monkeypatch.setattr(dr.supabase_db, "client", None)
    monkeypatch.setattr(dr, "_research_bootstrapped", True)
    return None


async def test_pipeline_exception_still_ends_stream_with_done(monkeypatch, _no_db):
    """Given পাইপলাইন মাঝপথে এক্সেপশন ছোড়ে
    When SSE জেনারেটর পড়া হয়
    Then স্ট্রিম শেষ হয়, ঠিক একটি `error` ইভেন্ট ও শেষে `[DONE]` আসে — ঝোলে না।"""

    async def boom(**_kwargs):
        raise RuntimeError("pipeline exploded mid-stream")

    monkeypatch.setattr(dr, "_run_research_pipeline", boom)

    # StreamingResponse-এর `.body_iterator`-ই আসল জেনারেটর।
    response = await dr.deep_research_stream(_FakePayload(), _FakeRequest(), user={"sub": "u1"})
    payloads = _parse_sse(await _drain(response.body_iterator))

    assert payloads[-1] == "[DONE]", f"স্ট্রিম [DONE] ছাড়া শেষ হয়েছে: {payloads}"
    events = [json.loads(p) for p in payloads if p != "[DONE]"]
    errors = [e for e in events if e["type"] == "error"]
    assert len(errors) == 1
    assert errors[0]["content"] == "RuntimeError"  # details stay in logs, not the SSE payload
    assert not [e for e in events if e["type"] in ("step", "report")]


async def test_happy_path_streams_steps_then_report_then_done(monkeypatch, _no_db):
    """Given পাইপলাইন সফলভাবে ধাপ ও রিপোর্ট দেয়
    When SSE পড়া হয়
    Then ক্রম: একাধিক `step`, একটি `report`, শেষে `[DONE]`।"""

    async def fake_pipeline(*, on_step=None, **_kwargs):
        for i in (1, 2, 3):
            if on_step:
                on_step(i, f"Step {i}", "ok")
        return {"title": "Report"}, 3, 2

    monkeypatch.setattr(dr, "_run_research_pipeline", fake_pipeline)

    response = await dr.deep_research_stream(_FakePayload(), _FakeRequest(), user={"sub": "u1"})
    payloads = _parse_sse(await _drain(response.body_iterator))

    assert payloads[-1] == "[DONE]"
    events = [json.loads(p) for p in payloads if p != "[DONE]"]
    assert [e["step"] for e in events if e["type"] == "step"] == [1, 2, 3]
    assert [e["type"] for e in events].count("report") == 1


async def test_disconnect_cancels_pipeline_instead_of_draining(monkeypatch, _no_db):
    """Given ক্লায়েন্ট সংযোগ কেটে দেয়
    When পাইপলাইন এখনো চলছে
    Then জেনারেটর দ্রুত ফিরে যায় (পাইপলাইন চিরকাল চলতে থাকে না)।"""
    cancelled = {"value": False, "started": False}

    async def slow_pipeline(**_kwargs):
        cancelled["started"] = True
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled["value"] = True
            raise
        return {}, 0, 0

    monkeypatch.setattr(dr, "_run_research_pipeline", slow_pipeline)

    class _Gone(_FakeRequest):
        """প্রথম দুবার "সংযুক্ত" বলে, তারপর বিচ্ছিন্ন — যাতে পাইপলাইন সত্যিই
        শুরু হয় এবং বাতিলকরণ তার ভেতরে পৌঁছায় (আগেই cancel() করলে টাস্ক
        কখনো চলত না, ফলে এই পরীক্ষা কিছুই প্রমাণ করত না)।"""

        calls = 0

        async def is_disconnected(self) -> bool:
            type(self).calls += 1
            return type(self).calls > 2

    response = await dr.deep_research_stream(_FakePayload(), _Gone(), user={"sub": "u1"})
    chunks = await asyncio.wait_for(
        _collect_all(response.body_iterator), timeout=HANG_BUDGET_SECONDS
    )

    assert chunks == []  # কিছুই পাঠানো হয়নি
    assert cancelled["started"] is True  # পাইপলাইন শুরু হয়েছিল
    assert cancelled["value"] is True  # কিন্তু সংযোগ-বিচ্ছিন্নতায় সত্যিই থেমেছে


async def _collect_all(generator: Any) -> list[str]:
    chunks: list[str] = []
    async for chunk in generator:
        chunks.append(chunk)
    return chunks
