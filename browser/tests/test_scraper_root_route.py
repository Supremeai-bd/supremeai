"""#2451 F4 — scraper রুট `GET /` → 200 (রুট-200 মনিটরের false-alarm বন্ধ)।

আগে root-এ 404 হতো (FastAPI-র default root নেই) — মনিটর `GET /` 200 ধরে
ভুল অ্যালার্ট দিতে পারত। রুট প্রোব ইচ্ছাকৃতভাবে সবচেয়ে হালকা: কোনো ভল্ট/
ইঞ্জিন/কুকি-পড়া নয়, শর্তহীন (deps-সশর্ত স্ক্র্যাপার ব্লকের বাইরে)।
conftest.py ব্রাউজার/ ডিরেক্টরি sys.path-এ রেখেছে → `import main` সরাসরি।
"""

from __future__ import annotations

from fastapi.testclient import TestClient

import main  # noqa: E402 — conftest path setup


def test_root_returns_200_for_root_monitors() -> None:
    client = TestClient(main.app)
    resp = client.get("/")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["service"] == "supremeai-scraper"


def test_health_probe_still_200_after_root_addition() -> None:
    """রেগ্রেশন: বিদ্যমান `/health` (registry `health_path`) অক্ষত থাকতে হবে।"""
    client = TestClient(main.app)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json().get("status") == "healthy"
