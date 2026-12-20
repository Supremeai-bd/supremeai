"""Live Preview API — capability-token surface + security posture.

এই টেস্ট full app boot করে না (185-router app ধীর ও অন্যান্য ডিপেন্ডেন্সির
উপর নির্ভরশীল) — বরং router-টি একটি bare FastAPI app-এ মাউন্ট করে auth
dependency override দিয়ে চালানো হয়। ফলে যা পরীক্ষা করছি (contract +
headers + store) ঠিক সেটাই, নয়তো boom-boot।
"""

from __future__ import annotations

import io
import zipfile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.dependencies import get_current_user_token
from core.api.routes import live_preview as routes
from core.api.routes import preview_public as public_routes
from core.services.live_preview_store import live_preview_store

USER = {"sub": "user-42", "role": "user"}

PROJECT = {
    "title": "Demo",
    "files": [
        {
            "path": "index.html",
            "content": '<!DOCTYPE html><html><head><title>Demo</title></head>'
            '<body><div id="root"></div></body></html>',
        },
        {
            "path": "src/main.tsx",
            "content": "import React from 'react';\n"
            "import { createRoot } from 'react-dom/client';\n"
            "import App from './App';\n"
            "createRoot(document.getElementById('root')!).render(<App />);\n",
        },
        {
            "path": "src/App.tsx",
            "content": "export default function App() {\n"
            '  return <h1 className="text-xl font-bold">hi</h1>;\n}\n',
        },
    ],
}


@pytest.fixture(autouse=True)
def _clean_store():
    live_preview_store.clear()
    yield
    live_preview_store.clear()


@pytest.fixture()
def client():
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[get_current_user_token] = lambda: USER
    return TestClient(app, base_url="http://localhost:8000")


def _create(client) -> dict:
    res = client.post("/api/v1/preview", json=PROJECT)
    assert res.status_code == 200, res.text
    return res.json()


# ── build/contract ──────────────────────────────────────────────────────
def test_create_preview_returns_studio_and_capability_urls(client):
    body = _create(client)
    assert body["preview_id"]
    assert body["url"].endswith(f"/api/v1/preview/p/{body['preview_id']}")
    assert body["studio_url"].endswith(f"/studio")
    assert body["download_url"].endswith("/download.zip")
    assert "src/App.tsx" in body["files"]
    assert body["bytes"] > 1000
    assert body["expires_at"] > body["created_at"]


def test_duplicate_paths_are_rejected(client):
    payload = {"files": [
        {"path": "src/main.tsx", "content": "console.log(1)"},
        {"path": "SRC/main.tsx", "content": "console.log(2)"},
    ]}
    res = client.post("/api/v1/preview", json=payload)
    assert res.status_code == 422


def test_build_error_is_a_clean_422(client):
    res = client.post("/api/v1/preview", json={"files": [{"path": "../x.ts", "content": "x"}]})
    assert res.status_code == 422
    assert "Unsafe" in res.json()["detail"]


# ── public render (capability token) ────────────────────────────────────
def test_render_is_public_and_policy_owned(client):
    pid = _create(client)["preview_id"]
    # render-রাউটে কোনো auth dependency নেই — capability token-ই অনুমতি
    res = client.get(f"/api/v1/preview/p/{pid}")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/html")
    csp = res.headers["content-security-policy"]
    assert csp.startswith("sandbox ")
    assert "allow-scripts" in csp and "allow-same-origin" not in csp.split(";")[0]
    assert "frame-ancestors 'self'" in csp
    assert res.headers["x-frame-options"] == "SAMEORIGIN"
    assert res.headers["cache-control"].startswith("no-store")
    assert res.headers["x-robots-tag"].startswith("noindex")
    # iframe-sandbox doc নিজে থেকেই window flag সেট করে (studio-তে বার্তা পাঠায়)
    assert "__SUPREMEAI_PREVIEW__" in res.text


def test_unknown_or_expired_token_is_404_page(client):
    res = client.get("/api/v1/preview/p/does-not-exist")
    assert res.status_code == 404
    assert "expired" in res.text.lower()
    assert res.headers["cache-control"] == "no-store"


def test_studio_page_is_self_contained_and_locked_down(client):
    pid = _create(client)["preview_id"]
    res = client.get(f"/api/v1/preview/p/{pid}/studio")
    assert res.status_code == 200
    csp = res.headers["content-security-policy"]
    assert "sandbox allow-scripts" in csp
    assert "connect-src 'self'" in csp
    body = res.text
    assert 'id="editor"' in body and 'id="preview"' in body
    assert 'sandbox="allow-scripts allow-forms allow-popups allow-modals' in body
    # সোর্স inline বুটস্ট্র্যাপ (আলাদা ফেচ নয়)
    assert '"src/App.tsx"' in body
    assert "cdn.tailwindcss.com" not in body


# ── capability rebuild + zip ────────────────────────────────────────────
def test_rebuild_uses_capability_token_and_updates_in_place(client):
    created = _create(client)
    pid = created["preview_id"]
    edited = {
        "title": "Demo",
        "files": [
            {"path": "index.html", "content": "<html><body><div id=\"root\"></div></body></html>"},
            {"path": "src/main.tsx", "content": "console.log('v2-unique-token');"},
        ],
    }
    res = client.post(f"/api/v1/preview/p/{pid}/rebuild", json=edited)
    assert res.status_code == 200, res.text
    assert res.json()["preview_id"] == pid  # একই token, নতুন বিল্ড
    page = client.get(f"/api/v1/preview/p/{pid}")
    assert "v2-unique-token" in page.text
    assert "text-xl font-bold" not in page.text


def test_rebuild_is_rate_limited(client, monkeypatch):
    pid = _create(client)["preview_id"]
    # বাংলা: রেট-লিমিট এখন ``preview_public``-এ (ফাইল-বাজেট-স্প্লিট), তাই
    # সেখানেই প্যাচ করি — রাউট-ফাইল শুধু include করে।
    monkeypatch.setattr(public_routes, "_REBUILD_MAX_PER_WINDOW", 2)
    monkeypatch.setattr(public_routes, "_rebuild_hits", {})
    payload = {"files": [{"path": "src/main.tsx", "content": "console.log(1)"}]}
    assert client.post(f"/api/v1/preview/p/{pid}/rebuild", json=payload).status_code == 200
    assert client.post(f"/api/v1/preview/p/{pid}/rebuild", json=payload).status_code == 200
    assert client.post(f"/api/v1/preview/p/{pid}/rebuild", json=payload).status_code == 429


def test_download_zip_contains_built_page(client):
    pid = _create(client)["preview_id"]
    res = client.get(f"/api/v1/preview/p/{pid}/download.zip")
    assert res.status_code == 200
    assert res.headers["content-type"] == "application/zip"
    assert "attachment" in res.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
        names = set(zf.namelist())
        assert {"preview.html", "README.txt"} <= names
        assert b"<!DOCTYPE html>" in zf.read("preview.html")


# ── owner scoping ───────────────────────────────────────────────────────
def test_list_and_delete_are_owner_scoped(client):
    pid = _create(client)["preview_id"]
    listed = client.get("/api/v1/preview").json()
    assert [p["preview_id"] for p in listed] == [pid]

    other_app = FastAPI()
    other_app.include_router(routes.router)
    other_app.dependency_overrides[get_current_user_token] = lambda: {"sub": "someone-else"}
    other = TestClient(other_app, base_url="http://x")

    other_list = other.get("/api/v1/preview").json()
    assert other_list == []
    other_delete = other.delete(f"/api/v1/preview/{pid}").status_code
    assert other_delete == 404
    owner_delete = client.delete(f"/api/v1/preview/{pid}").status_code
    assert owner_delete == 200
    assert live_preview_store.get(pid) is None


# ── middleware contract (the "no blank iframe" guard) ───────────────────
def test_policy_owned_prefix_is_auth_exempt_but_only_the_render_surface():
    from core.config import settings
    from core.middleware.security import response_owns_security_policy

    public = list(settings.supremeai_public_paths)
    assert "/api/v1/preview/p" in public
    assert "/api/v1/preview/demo" in public
    # বিল্ড/লিস্ট/ডিলিট পাবলিক নয়
    assert "/api/v1/preview" not in public
    assert response_owns_security_policy("/api/v1/preview/p/abc")
    assert response_owns_security_policy("/api/artifacts/x/preview")
    assert not response_owns_security_policy("/api/v1/preview")
    assert not response_owns_security_policy("/health")


def test_router_is_registered_in_the_unified_registry():
    from api.routers import ALL_ROUTERS

    assert any(r["path"] == "api.routes.live_preview" for r in ALL_ROUTERS)


# ── artifact → preview seam (Studio "▶ Live preview") ────────────────────
def test_artifact_records_carry_live_preview_urls(monkeypatch):
    """``GET/PATCH/POST /api/artifacts`` এখন preview_url/studio_url ফেরত দেয়।

    এটাই আসল প্রোডাক্ট-ফাঁক: আগে চ্যাটে React artifact তৈরি হলেও চালিয়ে দেখার
    কোনো পথ ছিল না।
    """
    import asyncio

    from core.api.routes import artifacts as artifact_routes

    row = {
        "id": "art-1",
        "conversation_id": None,
        "user_id": USER["sub"],
        "title": "Counter",
        "artifact_type": "react",
        "content": (
            "export default function App() {\n"
            "  const [n, setN] = (React.useState)(0);\n"
            "  return <button onClick={() => setN(n + 1)}>count {n}</button>;\n}\n"
        ),
        "version": 1,
        "is_pinned": False,
        "created_at": "2026-12-09T00:00:00Z",
        "updated_at": "2026-12-09T00:00:00Z",
    }

    class _Req:
        base_url = "http://localhost:8000/"

    enriched = asyncio.run(artifact_routes._attach_preview_urls([row], _Req(), USER))
    assert enriched[0]["preview_url"].startswith("http://localhost:8000/api/v1/preview/p/")
    assert enriched[0]["studio_url"].endswith("/studio")
    pid = enriched[0]["preview_url"].rsplit("/", 1)[-1]
    entry = live_preview_store.get(pid)
    assert entry is not None and entry.owner == USER["sub"]
    assert "src/App.tsx" in entry.files


def test_broken_artifact_code_still_gets_a_preview_that_reports_the_error(monkeypatch):
    """সিনট্যাক্স ভুল কোডেও artifact API ভাঙে না; preview-পেজ নিজেই এরর দেখায়।

    বাংলা: ``build_preview`` transpile-only — টাইপ/সিনট্যাক্স-ভুল সার্ভারে ধরা
    পড়ে না (Vite-এর মতোই)। ব্রাউজারে Babel ব্যর্থ হলে studio-তে banner ওঠে,
    ব্যবহারকারী কোড ঠিক করে "Run" চাপলেই হয় — অর্থাৎ fail-open, কিন্তু
    মিথ্যা সফলতা দেখানো হয় না।
    """
    import asyncio

    from core.api.routes import artifacts as artifact_routes

    row = {
        "id": "art-2",
        "conversation_id": None,
        "user_id": USER["sub"],
        "title": "Broken",
        "artifact_type": "react",
        "content": "export default function ( {  // unclosed\n",
        "version": 1,
        "is_pinned": False,
        "created_at": "2026-12-09T00:00:00Z",
        "updated_at": "2026-12-09T00:00:00Z",
    }

    class _Req:
        base_url = "http://localhost:8000/"

    enriched = asyncio.run(artifact_routes._attach_preview_urls([row], _Req(), USER))
    assert enriched[0]["preview_url"]
    pid = enriched[0]["preview_url"].rsplit("/", 1)[-1]
    page = live_preview_store.get(pid).html
    assert "supremeai-compile-error" in page  # browser-side error bridge উপস্থিত
