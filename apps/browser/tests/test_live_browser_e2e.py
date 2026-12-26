"""Optional real Chromium + CDP smoke; set BROWSER_CHROMIUM_EXECUTABLE to run."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import time

import pytest
from fastapi.testclient import TestClient

import live_sessions
import live_token
import main


@pytest.mark.e2e
def test_real_chromium_session_streams_frames(monkeypatch):
    executable = os.getenv("BROWSER_CHROMIUM_EXECUTABLE")
    if not executable or not os.access(executable, os.X_OK):
        pytest.skip("set BROWSER_CHROMIUM_EXECUTABLE to a real Chromium/Chrome headless shell")
    secret = "browser-e2e-test-secret"
    origin = "https://supremeai-studio.pages.dev"
    monkeypatch.setenv("STEALTH_WEBHOOK_SECRET", secret)
    monkeypatch.setenv("SUPREMEAI_MASTER_KEY", secret)
    monkeypatch.setenv("BROWSER_LIVE_ALLOWED_ORIGINS", origin)
    owner = "usr-e2e"
    timestamp = str(int(time.time()))
    signature = hmac.new(secret.encode(), f"browser-owner-v1.{owner}.{timestamp}".encode(), hashlib.sha256).hexdigest()
    headers = {live_sessions.OWNER_HEADER: owner, live_sessions.PROOF_HEADER: f"{timestamp}.{signature}"}
    with TestClient(main.app) as client:
        created = client.post("/api/browser/automation/sessions", json={"label": "E2E"}, headers=headers)
        assert created.status_code == 201, created.text
        sid = created.json()["session_id"]
        token = live_token.issue_live_token(sid)
        with client.websocket_connect(f"/ws/sessions/{sid}?token={token}", headers={"origin": origin}) as ws:
            assert ws.receive_json()["type"] == "ready"
            ws.send_json({"type": "input", "action": "navigate", "data": {"url": "data:text/html,<h1>Live browser E2E</h1>"}})
            frame = None
            for _ in range(12):
                message = ws.receive_json()
                if message.get("type") == "frame":
                    frame = message
                    break
            assert frame is not None
            assert len(base64.b64decode(frame["data"])) > 100
        assert client.delete(f"/api/browser/automation/sessions/{sid}", headers=headers).status_code == 200
