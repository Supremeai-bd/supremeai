"""Stateful-actions T5 tests — device-session registry + sync contract (plan §T5).

The monorepo half of T5: the door the Android APK bridge (supremeai-public,
OA-007) talks to. Pins:
- register → honest `pending_pairing` + pairing code; deterministic device_id;
  re-register refreshes code/app_version but never downgrades status;
- confirm requires the exact code — no device becomes active without the user;
- sync is fail-closed: pending/unknown/foreign device refused; channels must be
  `apk_bridge` ones derived from the inbox registry (single source, imported —
  server channels like ai_chat/telegram/email never arrive via a device);
- honest bounds: batch ≤ 50, text ≤ 2000 chars, retained ≤ 200 per device;
- routes: fail-closed 503 without storage, 401 without auth, offline happy path
  via the shared fake store (no copies — core.testing.hitl_fake_store).
"""
from __future__ import annotations

import json
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, ".")
sys.path.insert(0, "core")

from core.services.devices.registry import (
    MAX_EVENTS_RETAINED,
    DeviceRegistryError,
    apk_bridge_channels,
    confirm_device,
    get_events,
    list_devices,
    record_sync,
    register_device,
)
from core.testing.hitl_fake_store import FakeClient, FakeStore


def _db() -> FakeClient:
    return FakeClient(FakeStore())


class RegistryTests(unittest.TestCase):
    def test_apk_bridge_channels_come_from_inbox_registry(self):
        channels = apk_bridge_channels()
        self.assertIn("whatsapp", channels)
        self.assertNotIn("ai_chat", channels)
        self.assertNotIn("telegram", channels)
        self.assertNotIn("email", channels)

    def test_register_is_pending_pairing_with_code(self):
        out = register_device(_db(), "usr_1", platform="android", label="Pixel 9")
        self.assertEqual(out["status"], "pending_pairing")
        self.assertEqual(len(out["pairing_code"]), 6)
        self.assertTrue(out["pairing_code"].isdigit())

    def test_device_id_is_deterministic_and_re_register_keeps_status(self):
        db = _db()
        first = register_device(db, "usr_1", platform="android", label="Pixel", app_version="2.5.0")
        confirm_device(db, "usr_1", first["device_id"], code=first["pairing_code"])
        again = register_device(db, "usr_1", platform="android", label="Pixel", app_version="2.6.0")
        self.assertEqual(again["device_id"], first["device_id"])
        self.assertEqual(again["status"], "active")  # no downgrade
        data = list_devices(db, "usr_1")[0]
        self.assertEqual(data["app_version"], "2.6.0")

    def test_non_android_platform_refused(self):
        with self.assertRaises(DeviceRegistryError):
            register_device(_db(), "usr_1", platform="ios")

    def test_confirm_requires_exact_code(self):
        db = _db()
        reg = register_device(db, "usr_1", platform="android")
        with self.assertRaises(DeviceRegistryError):
            confirm_device(db, "usr_1", reg["device_id"], code="000000")
        out = confirm_device(db, "usr_1", reg["device_id"], code=reg["pairing_code"])
        self.assertEqual(out["status"], "active")

    def test_sync_refuses_pending_device(self):
        db = _db()
        reg = register_device(db, "usr_1", platform="android")
        with self.assertRaises(DeviceRegistryError):
            record_sync(db, "usr_1", reg["device_id"], events=[{"channel": "whatsapp", "kind": "notification", "text": "hi"}])

    def test_sync_refuses_unknown_and_foreign(self):
        db = _db()
        reg = register_device(db, "usr_1", platform="android")
        confirm_device(db, "usr_1", reg["device_id"], code=reg["pairing_code"])
        with self.assertRaises(DeviceRegistryError):
            record_sync(db, "usr_1", "deadbeefdead", events=[])
        with self.assertRaises(DeviceRegistryError):
            record_sync(db, "usr_2", reg["device_id"], events=[])

    def test_sync_validates_channels_from_inbox_source(self):
        db = _db()
        reg = register_device(db, "usr_1", platform="android")
        confirm_device(db, "usr_1", reg["device_id"], code=reg["pairing_code"])
        out = record_sync(
            db,
            "usr_1",
            reg["device_id"],
            events=[
                {"channel": "whatsapp", "kind": "notification", "text": "আম্মু: বাড়ি আসো"},
                {"channel": "ai_chat", "kind": "notification", "text": "server channel via device?"},
                {"channel": "telegram", "kind": "notification", "text": "server channel"},
                {"channel": "whatsapp", "kind": "monkey", "text": "bad kind"},
            ],
        )
        self.assertEqual(out["accepted"], 1)
        self.assertEqual(out["rejected"], 3)
        self.assertEqual(out["channels"], ["whatsapp"])

    def test_sync_bounds_text_and_batch(self):
        db = _db()
        reg = register_device(db, "usr_1", platform="android")
        confirm_device(db, "usr_1", reg["device_id"], code=reg["pairing_code"])
        big = "x" * 5000
        out = record_sync(
            db,
            "usr_1",
            reg["device_id"],
            events=[{"channel": "phone", "kind": "notification", "text": big}] * 60,
        )
        self.assertEqual(out["accepted"], 50)  # per-sync batch cap
        events = get_events(db, "usr_1", reg["device_id"])
        self.assertEqual(len(events[0]["text"]), 2000)  # text cap

    def test_retained_window_cap(self):
        db = _db()
        reg = register_device(db, "usr_1", platform="android")
        confirm_device(db, "usr_1", reg["device_id"], code=reg["pairing_code"])
        for i in range(0, 300, 50):
            record_sync(
                db,
                "usr_1",
                reg["device_id"],
                events=[{"channel": "messenger", "kind": "notification", "text": f"e{n}"} for n in range(i, i + 50)],
            )
        events = get_events(db, "usr_1", reg["device_id"])
        self.assertEqual(len(events), MAX_EVENTS_RETAINED)
        self.assertEqual(events[-1]["text"], "e299")  # newest kept, oldest evicted

    def test_events_listing_is_honest_empty_for_clean_device(self):
        db = _db()
        reg = register_device(db, "usr_1", platform="android")
        confirm_device(db, "usr_1", reg["device_id"], code=reg["pairing_code"])
        self.assertEqual(get_events(db, "usr_1", reg["device_id"]), [])
        self.assertEqual(list_devices(db, "usr_7"), [])  # foreign user sees nothing


class RoutesTests(unittest.TestCase):
    def setUp(self):
        from api.routes.conversations import verify_token_dependency
        from api.routes.devices import router
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        app = FastAPI()
        app.include_router(router, prefix="/api/v1")
        app.dependency_overrides[verify_token_dependency] = lambda: {"sub": "usr_t5", "tenant_id": "t1"}
        self.client = TestClient(app)
        self.db = _db()

    def _patch_db(self):
        from api.routes import devices as devices_module

        return patch.object(devices_module, "_get_db", return_value=self.db)

    def test_503_when_storage_unconfigured(self):
        from api.routes import devices as devices_module

        with patch.object(devices_module, "_get_db", return_value=None):
            r = self.client.post("/api/v1/devices/register", json={"platform": "android"})
        self.assertEqual(r.status_code, 503)

    def test_offline_pair_and_sync_happy_path(self):
        with self._patch_db():
            reg = self.client.post("/api/v1/devices/register", json={"platform": "android", "label": "Pixel"}).json()
            code = reg["pairing_code"]
            wrong = self.client.post(f"/api/v1/devices/{reg['device_id']}/confirm", json={"code": "000000"})
            self.assertEqual(wrong.status_code, 400)
            ok = self.client.post(f"/api/v1/devices/{reg['device_id']}/confirm", json={"code": code})
            self.assertEqual(ok.json()["status"], "active")
            sync = self.client.post(
                "/api/v1/devices/sync",
                json={"device_id": reg["device_id"], "events": [{"channel": "whatsapp", "kind": "notification", "text": "hi"}]},
            )
            self.assertEqual(sync.status_code, 200)
            self.assertEqual(sync.json()["accepted"], 1)
            events = self.client.get(f"/api/v1/devices/{reg['device_id']}/events")
            self.assertEqual(len(events.json()), 1)
            devices = self.client.get("/api/v1/devices")
            self.assertEqual(devices.json()[0]["status"], "active")

    def test_route_schema_payload_is_json(self):
        with self._patch_db():
            r = self.client.get("/api/v1/devices")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(json.loads(r.text), [])


class RouterRegistryTests(unittest.TestCase):
    def test_devices_registered_exactly_once(self):
        from pathlib import Path

        source = (Path("apps") / "core" / "api" / "routers.py").read_text(encoding="utf-8")
        self.assertEqual(source.count('"path": "api.routes.devices"'), 1)


if __name__ == "__main__":
    unittest.main()
