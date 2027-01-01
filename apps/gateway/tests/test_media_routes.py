"""apps/gateway/tests/test_media_routes.py — /api/v1/media/code-to-image চুক্তি-পিন।

বাংলা (#3191 ফলো-আপ): mirror-এর `/api/media/code-to-image` relay এই gateway-রুটে আসে।
core-রুটের (apps/core/api/routes/media.py) চুক্তি-টুইন — এই টেস্ট দুই দিক আটকায়:
  ১. চুক্তি: prompt-বৈধতা (400), aspect-ফিল্টার, রেসপন্স-আকৃতি {dataUrl, mimeType, model};
  ২. আসল রেন্ডার: ফুল-প্রম্পটে honest SVG data URL (Chromium না-থাকলে SVG-ই deliver)।
"""

from __future__ import annotations

from fastapi.testclient import TestClient
from gateway.tests.api._route_introspection import app_effective_routes, route_path

from gateway.service import app as app_module


def _post(client: TestClient, body: dict):
    return client.post("/api/v1/media/code-to-image", json=body)


def test_route_is_registered_on_gateway_app():
    # বাংলা: FastAPI ≥0.141 lazy-mount — flat app.routes walk ভুল তালিকা দেয়;
    # repo-SSoT helper (version-tolerant) দিয়েই কার্যকর route-তালিকা দেখা।
    paths = {route_path(r) for r in app_effective_routes(app_module.app)}
    assert "/api/v1/media/code-to-image" in paths, "mirror relay target missing on gateway"


def test_contract_validation_errors():
    with TestClient(app_module.app) as client:
        assert _post(client, {"prompt": ""}).status_code == 400
        assert _post(client, {"prompt": "x" * 1001}).status_code == 400
        # বাংলা: অবৈধ aspect নীরবে উপেক্ষিত নয় — core-চুক্তি: default canvas।
        resp = _post(client, {"prompt": "একটা লাল ফুল", "aspectRatio": "4:3"})
        assert resp.status_code == 200


def test_flower_prompt_returns_real_render_not_text_card():
    with TestClient(app_module.app) as client:
        resp = _post(client, {"prompt": "একটা লাল গোলাপ ফুলের ছবি বানাও", "aspectRatio": "1:1"})
    assert resp.status_code == 200
    data = resp.json()
    # বাংলা: চুক্তি — core-রুটের হুবহু রেসপন্স-আকৃতি (chat client এটাই খায়)।
    assert isinstance(data.get("dataUrl"), str) and data["dataUrl"].startswith("data:")
    assert data.get("mimeType") in {"image/png", "image/svg+xml"}
    assert data.get("model") == "code-to-image (tiny-director-rules)"
    # text-card fallback নয় — আসল scene রেন্ডার (গ্রেডিয়েন্ট + প্রিমিটিভ) থাকতেই হবে।
    payload = data["dataUrl"].split(",", 1)[1]
    import base64

    body = base64.b64decode(payload).decode("utf-8", errors="ignore")
    assert "<svg" in body or data["mimeType"] == "image/png"
    assert "flower_bloom" in str(data.get("primitives", [])) or "flower" in body.lower()


def test_deterministic_same_prompt_same_image():
    with TestClient(app_module.app) as client:
        a = _post(client, {"prompt": "sunflower garden", "aspectRatio": "16:9"}).json()
        b = _post(client, {"prompt": "sunflower garden", "aspectRatio": "16:9"}).json()
    assert a["dataUrl"] == b["dataUrl"], "deterministic renderer must not flicker"


# ---------------------------------------------------------------------------
# বাংলা (#3280): rule director না-বোঝা অনুরোধে model-লেখা SVG lane; ব্যর্থতায় rule fallback।
# ---------------------------------------------------------------------------
_AUTHOR_SVG = (
    '<svg viewBox="0 0 1280 720" xmlns="http://www.w3.org/2000/svg">'
    '<rect width="1280" height="720" fill="#1e3a5f"/>'
    '<rect x="200" y="300" width="880" height="420" fill="#4a2f1b"/>'
    '<circle cx="640" cy="260" r="70" fill="#f4a261"/></svg>'
)
_UNKNOWN_PROMPT = "একটি বিড়াল ছাদে বসে আছে — এর ছবি বানাও"
_KNOWN_PROMPT = "একটা লাল গোলাপ ফুলের ছবি বানাও"


def _decoded(resp) -> str:
    import base64

    return base64.b64decode(resp.json()["dataUrl"].split(",", 1)[1]).decode("utf-8")


def test_unknown_prompt_uses_llm_svg_author_lane(monkeypatch):
    calls: list = []

    def _fake_llm(prompt: str) -> str:
        calls.append(prompt)
        return f"Here you go:\n```svg\n{_AUTHOR_SVG}\n```"

    monkeypatch.setattr(_media_routes(), "_author_llm_call", lambda: _fake_llm)
    with TestClient(app_module.app) as client:
        resp = _post(client, {"prompt": _UNKNOWN_PROMPT})
    assert resp.status_code == 200
    data = resp.json()
    assert data["model"] == "code-to-image (llm-svg-author)"
    assert data["primitives"] == ["llm_svg_author"]
    assert data["mimeType"] == "image/svg+xml"
    body = _decoded(resp)
    assert body.startswith('<svg xmlns="http://www.w3.org/2000/svg"') and "```" not in body
    assert len(calls) == 1 and _UNKNOWN_PROMPT[:10] in calls[0]


def test_llm_failure_falls_back_to_rules(monkeypatch):
    def _boom(_prompt: str) -> str:
        raise RuntimeError("provider down")

    monkeypatch.setattr(_media_routes(), "_author_llm_call", lambda: _boom)
    with TestClient(app_module.app) as client:
        resp = _post(client, {"prompt": _UNKNOWN_PROMPT})
    assert resp.status_code == 200
    assert resp.json()["model"] == "code-to-image (tiny-director-rules)"


def test_known_prompt_does_not_invoke_model(monkeypatch):
    def _must_not_call(_prompt: str) -> str:
        raise AssertionError("known prompt must stay on deterministic rules")

    monkeypatch.setattr(_media_routes(), "_author_llm_call", lambda: _must_not_call)
    with TestClient(app_module.app) as client:
        resp = _post(client, {"prompt": _KNOWN_PROMPT})
    assert resp.status_code == 200
    assert resp.json()["model"] == "code-to-image (tiny-director-rules)"


def _media_routes():
    from gateway.service import media_routes

    return media_routes
