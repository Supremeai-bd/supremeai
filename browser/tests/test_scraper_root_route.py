# -*- coding: utf-8 -*-
"""স্ক্র্যাপার প্রবেশপথের রুট প্রোব — টাওয়ার হাইজিন/রেজিস্ট্রি/প্রিফ্লাইট মনিটর-প্রথম
(`Supremeai-bd/supremeai#2451` F4: root GET / → 200 + service identity)।

শাস্তির ইতিহাস: ব্যাটারি কম্পোজিশনে `import main` ভ্যাকুয়াম-এ **core/main.py**
কে পেয়েছিল (core app root = `{"status": "online"}`) — sys.path-এ core/ এগিয়ে
যাওয়ায় browser/main.py shadow হয়ে গিয়েছিল (CI failure প্রমাণ:
`assert 'online' == 'ok'`, main.__file__ = core/main.py)। তাই এখানে browser/
ডিরেক্টরি দিয়ে সল্যুশন-স্কোপড, অস্থায়ী sys.modules সোয়াপ-সহ লোডার ব্যবহার হয় —
import-এর পর আগের sys.path/sys.modules ফিরিয়ে দেওয়া হয়, ফলে অন্য ব্যাটারি
টেস্টগুলো কখনো ভুল `main`/`server` পাবে না।
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

BROWSER_DIR = Path(__file__).resolve().parents[1]


def _load_browser_main():
    """browser/main.py নিশ্চিত পাথ থেকে `main` নামে লোড করে, path/module
    pollution সাময়িকভাবে সরিয়ে — প্রস্থানে আগের অবস্থা পুনরুদ্ধার করে।"""
    saved_path = list(sys.path)
    saved_modules = {name: sys.modules.get(name) for name in ("main", "server")}
    sys.path.insert(0, str(BROWSER_DIR))
    for name, mod in saved_modules.items():
        if mod is not None and Path(getattr(mod, "__file__", "") or "").parent != BROWSER_DIR:
            del sys.modules[name]  # wrong-dir shadow সরাই → browser/ থেকে reload
    sys.modules.pop("main", None)  # browser-এর আগের cached হলেও fresh load
    try:
        return importlib.import_module("main")
    finally:
        sys.path[:] = saved_path
        for name, mod in saved_modules.items():
            if mod is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = mod


main = _load_browser_main()


def test_root_returns_200_for_root_monitors() -> None:
    from fastapi.testclient import TestClient

    client = TestClient(main.app)
    resp = client.get("/")
    assert resp.status_code == 200, f"main loaded from {main.__file__}"
    data = resp.json()
    assert data["status"] == "ok", f"main loaded from {main.__file__}: {data}"
    assert data["service"] == "supremeai-scraper"


def test_health_route_regression_untouched() -> None:
    """F4 root route আমদানি ঝুঁকি ছাড়াই /health সংরক্ষণ করে কিনা।"""
    from fastapi.testclient import TestClient

    client = TestClient(main.app)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json().get("service") == "supremeai-scraper"
