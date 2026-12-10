"""``LivePreviewStore`` — capability token, TTL, owner scope, byte-budget, LRU।

বাংলা: বিল্ড-টেস্ট থেকে আলাদা ফাইল (ফাইল-বাজেট); এখানে কেবল স্টোরের
নিরাপত্তা ও ক্ষমতা-সীমা।
"""

from __future__ import annotations

import time

import pytest

from core.services.live_preview_store import LivePreviewStore


@pytest.fixture()
def store() -> LivePreviewStore:
    return LivePreviewStore()


# ── store ───────────────────────────────────────────────────────────────
def _put(store: LivePreviewStore, owner: str | None = "u1", title: str = "t") -> str:
    entry = store.put(
        title=title,
        html="<!DOCTYPE html><html><body>x</body></html>",
        files=["src/main.tsx"],
        external_deps=["react"],
        warnings=[],
        owner=owner,
        sources={"src/main.tsx": "console.log(1)"},
    )
    return entry.preview_id


def test_store_capability_token_is_random_and_meta_is_safe():
    store = LivePreviewStore()
    a, b = _put(store, title="A"), _put(store, title="A")
    assert a != b and len(a) >= 20
    meta = store.get(a).meta()
    assert "src/main.tsx" in meta["files"]
    assert "html" not in meta  # большой bundle meta-তে যায় না


def test_store_ttl_expiry_and_owner_scoping(monkeypatch):
    store = LivePreviewStore()
    pid = _put(store, owner="alice")
    monkeypatch.setattr(
        "core.services.live_preview_store._ttl_seconds", lambda: 1
    )
    import time

    entry = store.get(pid)
    entry.created_at = time.time() - 10
    assert store.get(pid) is None
    deleted = store.delete(pid, owner="bob")
    assert deleted is False


def test_store_per_owner_cap_and_lru(monkeypatch):
    import core.services.live_preview_store as store_mod

    monkeypatch.setattr(store_mod, "MAX_ENTRIES_PER_OWNER", 2)
    store = LivePreviewStore(max_entries=10)
    ids = [_put(store, owner="alice") for _ in range(4)]
    remaining = [i for i in ids if store.get(i) is not None]
    assert remaining == ids[-2:]  # পুরোনো দুটি evict
    assert store.list_for("alice")[0]["preview_id"] == ids[-1]


def test_store_total_byte_budget_evicts(monkeypatch):
    import core.services.live_preview_store as store_mod

    monkeypatch.setattr(store_mod, "MAX_TOTAL_BYTES", 2000)
    store = LivePreviewStore(max_entries=50)
    big = "<!DOCTYPE html><html><body>" + ("x" * 900) + "</body></html>"
    for _ in range(10):
        store.put(
            title="big", html=big, files=[], external_deps=[], warnings=[], owner="u1"
        )
    assert store.stats()["bytes"] <= 2000


def test_store_rejects_oversized_bundle(monkeypatch):
    import core.services.live_preview_store as store_mod

    monkeypatch.setattr(store_mod, "MAX_HTML_BYTES", 10)
    store = LivePreviewStore()
    with pytest.raises(ValueError):
        store.put(
            title="t",
            html="<!DOCTYPE html><html><body>too long</body></html>",
            files=[],
            external_deps=[],
            warnings=[],
            owner="u1",
        )
