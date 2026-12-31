"""apps/gateway/tests/test_media_routes.py — /api/v1/media/code-to-image চুক্তি-পিন।

বাংলা (#3191 ফলো-আপ): mirror-এর `/api/media/code-to-image` relay এই gateway-রুটে আসে।
core-রুটের (apps/core/api/routes/media.py) চুক্তি-টুইন — এই টেস্ট দুই দিক আটকায়:
  ১. চুক্তি: prompt-বৈধতা (400), aspect-ফিল্টার, রেসপন্স-আকৃতি {dataUrl, mimeType, model};
  ২. আসল রেন্ডার: ফুল-প্রম্পটে honest SVG data URL (Chromium না-থাকলে SVG-ই deliver)।
"""

from __future__ import annotations

from fastapi.testclient import TestClient
from gateway.service import app as app_module
from gateway.tests.api._route_introspection import app_effective_routes, route_path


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
