"""#1997 Live Remote Browser MVP — WS auth, frame relay, input mapping,
coordinate scaling.

Runs in the satellite CI (``browser/.github/workflows/ci.yml`` runs plain
``pytest -v``) and needs no playwright install: pages/CDP are recorder
doubles, the socket is Starlette's TestClient, and the only real crypto is
the ``live_token`` HMAC.
"""

from __future__ import annotations

import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import live_cast
import live_token

SECRET = "lv-test-secret-0123456789abcdef"
ORIGIN = "https://studio.supremeai.example"


# --------------------------------------------------------------------------
# doubles
# --------------------------------------------------------------------------
class FakeCDP:
    """Records CDP commands; lets tests fire ``Page.screencastFrame``."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, dict]] = []
        self.handlers: dict[str, list] = {}

    async def send(self, method: str, params: dict | None = None) -> dict:
        self.sent.append((method, params or {}))
        return {}

    def on(self, event: str, callback) -> None:
        self.handlers.setdefault(event, []).append(callback)

    def methods(self) -> list[str]:
        return [m for m, _ in self.sent]


class FakeMouse:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def click(self, x, y, **kw) -> None:
        self.calls.append(("click", x, y, kw))

    async def move(self, x, y) -> None:
        self.calls.append(("move", x, y))

    async def wheel(self, delta_x, delta_y) -> None:
        self.calls.append(("wheel", delta_x, delta_y))


class FakeKeyboard:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def press(self, key) -> None:
        self.calls.append(("press", key))

    async def type(self, text, delay=0) -> None:
        self.calls.append(("type", text, delay))


class FakePage:
    def __init__(self) -> None:
        self.cdp = FakeCDP()
        self.mouse = FakeMouse()
        self.keyboard = FakeKeyboard()
        self.nav: list[tuple] = []
        self.context = self  # page.context.new_cdp_session(page)
        self.viewport_size = {"width": 1280, "height": 800}
        self.interactive_elements = []
        self.evaluate_scripts = []

    # page.context.new_cdp_session(page) — the page doubles as its context
    async def new_cdp_session(self, page):
        return self.cdp

    async def evaluate(self, script):
        self.evaluate_scripts.append(script)
        return self.interactive_elements

    async def goto(self, url, wait_until=None) -> None:
        self.nav.append(("goto", url, wait_until))

    async def go_back(self) -> None:
        self.nav.append(("back",))

    async def go_forward(self) -> None:
        self.nav.append(("forward",))


class FakeWebSocket:
    """Send-recorder standing in for the Starlette socket in unit tests."""

    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send_json(self, obj) -> None:
        self.sent.append(obj)


# --------------------------------------------------------------------------
# fixtures
# --------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_MASTER_KEY", SECRET)
    monkeypatch.setenv("BROWSER_LIVE_ALLOWED_ORIGINS", ORIGIN)
    live_cast._live_sessions.clear()
    yield
    live_cast._live_sessions.clear()


@pytest.fixture()
def client() -> TestClient:
    app = FastAPI()
    app.include_router(live_cast.router)
    return TestClient(app)


def _connect(client: TestClient, session_id: str = "s1", token: str | None = None, origin: str | None = ORIGIN):
    tok = token if token is not None else live_token.issue_live_token(session_id)
    headers = {"origin": origin} if origin is not None else {}
    return client.websocket_connect(f"/ws/sessions/{session_id}?token={tok}", headers=headers)


# --------------------------------------------------------------------------
# token (keygen pattern)
# --------------------------------------------------------------------------
def test_token_roundtrip_and_binding():
    token = live_token.issue_live_token("sess-42", ttl_seconds=60)
    assert live_token.verify_live_token(token, "sess-42")
    # bound to ONE session — a leaked token cannot open another stream
    assert not live_token.verify_live_token(token, "sess-43")
    # tampered signature
    head, sig = token.rsplit(".", 1)
    forged = head + "." + ("0" if sig[0] != "0" else "1") + sig[1:]
    assert not live_token.verify_live_token(forged, "sess-42")
    # malformed / foreign tokens
    assert not live_token.verify_live_token(None, "sess-42")
    assert not live_token.verify_live_token("", "sess-42")
    assert not live_token.verify_live_token("sk-supreme-x.y.z-" + "a" * 64, "sess-42")
    assert not live_token.verify_live_token("lv1.sess-42.deadbeef", "sess-42")


def test_token_expiry_fails_closed():
    token = live_token.issue_live_token("s", ttl_seconds=30, now=1_000)
    assert live_token.verify_live_token(token, "s", now=1_029)
    assert not live_token.verify_live_token(token, "s", now=1_030)


def test_token_missing_secret_fails_closed(monkeypatch):
    token = live_token.issue_live_token("s")
    monkeypatch.delenv("SUPREMEAI_MASTER_KEY")
    assert not live_token.verify_live_token(token, "s")


def test_token_dotted_session_id_roundtrip():
    token = live_token.issue_live_token("swarm.docs.example-3", ttl_seconds=60)
    assert live_token.verify_live_token(token, "swarm.docs.example-3")
    assert not live_token.verify_live_token(token, "swarm.docs")


# --------------------------------------------------------------------------
# WS handshake gates (reject BEFORE accept — spec)
# --------------------------------------------------------------------------
def test_ws_rejects_missing_token(client: TestClient):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/ws/sessions/s1", headers={"origin": ORIGIN}
        ) as ws:
            ws.receive_json()


def test_ws_rejects_forged_token(client: TestClient):
    good = live_token.issue_live_token("s1")
    forged = good[:-1] + ("0" if good[-1] != "0" else "1")
    with pytest.raises(WebSocketDisconnect):
        with _connect(client, token=forged) as ws:
            ws.receive_json()


def test_ws_rejects_token_bound_to_other_session(client: TestClient):
    foreign = live_token.issue_live_token("someone-elses-session")
    with pytest.raises(WebSocketDisconnect):
        with _connect(client, session_id="s1", token=foreign) as ws:
            ws.receive_json()


def test_ws_rejects_missing_origin(client: TestClient):
    with pytest.raises(WebSocketDisconnect):
        with _connect(client, origin=None) as ws:
            ws.receive_json()


def test_ws_rejects_origin_not_on_allowlist(client: TestClient):
    with pytest.raises(WebSocketDisconnect):
        with _connect(client, origin="https://evil.example") as ws:
            ws.receive_json()


def test_ws_empty_allowlist_denies_everything(client: TestClient, monkeypatch):
    monkeypatch.setenv("BROWSER_LIVE_ALLOWED_ORIGINS", "")
    with pytest.raises(WebSocketDisconnect):
        with _connect(client) as ws:
            ws.receive_json()


def test_ws_unknown_session_closes_5003(client: TestClient):
    with pytest.raises(WebSocketDisconnect) as exc:
        with _connect(client, session_id="ghost") as ws:
            ws.receive_json()
    assert exc.value.code == 5003


# --------------------------------------------------------------------------
# handshake success + screencast parameter contract
# --------------------------------------------------------------------------
def test_ws_ready_message_and_screencast_params(client: TestClient):
    page = FakePage()
    live_cast.register_live_session("s1", page)
    with _connect(client) as ws:
        ready = ws.receive_json()
        initial_marks = ws.receive_json()
        methods_during_stream = page.cdp.methods()
    assert ready == {"type": "ready", "width": 1280, "height": 720, "format": "jpeg"}
    assert initial_marks == {
        "type": "marks",
        "frame": {"width": 1280, "height": 720, "format": "jpeg"},
        "count": 0,
        "marks": [],
    }
    # spec-fixed startScreencast parameters, in order: enable then start
    assert methods_during_stream == ["Page.enable", "Page.startScreencast"]
    params = page.cdp.sent[1][1]
    assert params == {
        "format": "jpeg",
        "quality": 65,
        "maxWidth": 1280,
        "maxHeight": 720,
        "everyNthFrame": 1,
    }
    # teardown after disconnect stops the stream (best-effort, never raises)
    assert "Page.stopScreencast" in page.cdp.methods()


def test_ws_release_hands_control_back(client: TestClient):
    page = FakePage()
    live_cast.register_live_session("s1", page)
    with _connect(client) as ws:
        ws.receive_json()  # ready
        ws.receive_json()  # initial marks
        ws.send_json({"type": "release"})
        assert ws.receive_json() == {"type": "released"}
    # teardown stopped the stream
    assert "Page.stopScreencast" in page.cdp.methods()


def test_ws_ping_pong(client: TestClient):
    page = FakePage()
    live_cast.register_live_session("s1", page)
    with _connect(client) as ws:
        ws.receive_json()  # ready
        ws.receive_json()  # initial marks
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}


def test_ws_unknown_message_type_gets_error(client: TestClient):
    page = FakePage()
    live_cast.register_live_session("s1", page)
    with _connect(client) as ws:
        ws.receive_json()  # ready
        ws.receive_json()  # initial marks
        ws.send_json({"type": "telepathy"})
        err = ws.receive_json()
        assert err["type"] == "error"
        assert "telepathy" in err["message"]


# --------------------------------------------------------------------------
# frame relay (CDP event → WS JSON + mandatory ack)
# --------------------------------------------------------------------------
async def test_frame_relay_sends_frame_and_acks_cdp():
    cdp, ws = FakeCDP(), FakeWebSocket()
    forwarder = live_cast.make_frame_forwarder(cdp, ws)
    forwarder({"data": "ZmFtZQ==", "metadata": {"url": "https://x"}}, 7)
    await asyncio.sleep(0)  # let the scheduled relay task run
    await asyncio.sleep(0)

    assert ws.sent and ws.sent[0]["type"] == "frame"
    assert ws.sent[0]["data"] == "ZmFtZQ=="
    assert ws.sent[0]["cdp_session_id"] == 7
    assert ("Page.screencastFrameAck", {"sessionId": 7}) in cdp.sent


async def test_frame_relay_accepts_real_patchright_single_argument_callback():
    cdp, ws = FakeCDP(), FakeWebSocket()
    forwarder = live_cast.make_frame_forwarder(cdp, ws)
    forwarder({"data": "ZmFtZQ==", "sessionId": 9, "metadata": {}})
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert ("Page.screencastFrameAck", {"sessionId": 9}) in cdp.sent


async def test_frame_relay_never_raises_after_client_gone():
    class GoneWS:
        async def send_json(self, obj) -> None:
            raise WebSocketDisconnect(code=1000)

    cdp = FakeCDP()
    forwarder = live_cast.make_frame_forwarder(cdp, GoneWS())
    forwarder({"data": "x", "sessionId": 1}, 1)  # must not raise
    await asyncio.sleep(0)
    await asyncio.sleep(0)


# --------------------------------------------------------------------------
# input mapping + coordinate scaling (spec items 2 & 3)
# --------------------------------------------------------------------------
async def test_click_scales_with_canvas_extents():
    page = FakePage()
    await live_cast.dispatch_input(
        page, "click", {"x": 100, "y": 50, "vw": 640, "vh": 360}
    )
    # realX = clickX * (1280 / canvasWidth) → 100 * 2 = 200; 50 * 2 = 100
    assert page.mouse.calls == [("click", 200.0, 100.0, {"button": "left", "click_count": 1, "delay": 0})]


async def test_click_without_extents_is_frame_space():
    page = FakePage()
    await live_cast.dispatch_input(page, "click", {"x": 10, "y": 20})
    assert page.mouse.calls[0][1:3] == (10.0, 20.0)


async def test_zero_canvas_extent_never_divides():
    page = FakePage()
    await live_cast.dispatch_input(page, "click", {"x": 5, "y": 5, "vw": 0, "vh": None})
    assert page.mouse.calls[0][1:3] == (5.0, 5.0)


async def test_mousemove_wheel_keydown_type_mapping():
    page = FakePage()
    await live_cast.dispatch_input(page, "mousemove", {"x": 1, "y": 2})
    await live_cast.dispatch_input(page, "wheel", {"delta_x": 0, "delta_y": -120})
    await live_cast.dispatch_input(page, "keydown", {"key": "Enter"})
    await live_cast.dispatch_input(page, "type", {"text": "হ্যালো", "delay": 5})
    assert page.mouse.calls == [("move", 1.0, 2.0), ("wheel", 0.0, -120.0)]
    assert page.keyboard.calls == [("press", "Enter"), ("type", "হ্যালো", 5)]


async def test_navigate_back_forward_mapping():
    page = FakePage()
    await live_cast.dispatch_input(page, "navigate", {"url": "https://example.com"})
    await live_cast.dispatch_input(page, "back", {})
    await live_cast.dispatch_input(page, "forward", {})
    assert page.nav == [
        ("goto", "https://example.com", "domcontentloaded"),
        ("back",),
        ("forward",),
    ]


async def test_input_error_paths_are_honest():
    page = FakePage()
    missing_key = await live_cast.dispatch_input(page, "keydown", {})
    missing_url = await live_cast.dispatch_input(page, "navigate", {})
    unknown = await live_cast.dispatch_input(page, "summon", {})
    assert missing_key["status"] == "error"
    assert missing_url["status"] == "error"
    assert unknown["status"] == "error"
    assert page.mouse.calls == [] and page.keyboard.calls == [] and page.nav == []


def test_scale_point_contract():
    assert live_cast.scale_point(10, 10, 640, 360) == (20.0, 20.0)
    assert live_cast.scale_point(10, 10, None, None) == (10.0, 10.0)
    assert live_cast.scale_point(10, 10, -5, "junk") == (10.0, 10.0)


# --------------------------------------------------------------------------
# end-to-end input over the socket
# --------------------------------------------------------------------------
def test_ws_input_roundtrip_over_socket(client: TestClient):
    page = FakePage()
    live_cast.register_live_session("s1", page)
    with _connect(client) as ws:
        ws.receive_json()  # ready
        ws.receive_json()  # initial marks
        ws.send_json(
            {"type": "input", "action": "click", "data": {"x": 10, "y": 10, "vw": 640, "vh": 360}}
        )
        ack = ws.receive_json()
        refreshed_marks = ws.receive_json()
        assert ack["type"] == "input_ack"
        assert ack["action"] == "click"
        assert ack["result"]["x"] == 20.0
        assert refreshed_marks["type"] == "marks"
        assert page.mouse.calls[0][1:3] == (20.0, 20.0)


def test_ws_emits_scaled_set_of_marks_and_refreshes_after_navigation(client: TestClient):
    page = FakePage()
    page.interactive_elements = [
        {
            "name": "Continue",
            "role": "button",
            "bbox": {"x": 10, "y": 40, "width": 100, "height": 40},
            "interactive": True,
        }
    ]
    live_cast.register_live_session("s1", page)
    with _connect(client) as ws:
        ws.receive_json()  # ready
        initial = ws.receive_json()
        assert initial["type"] == "marks"
        assert initial["frame"] == {"width": 1280, "height": 720, "format": "jpeg"}
        assert initial["marks"] == [
            {"n": 1, "label": "Continue", "role": "button", "x": 10.0, "y": 36.0, "width": 100.0, "height": 36.0}
        ]
        ws.send_json({"type": "input", "action": "navigate", "data": {"url": "https://example.test"}})
        assert ws.receive_json()["type"] == "input_ack"
        assert ws.receive_json()["type"] == "marks"
    assert len(page.evaluate_scripts) == 2  # initial overlay + refresh after navigation
