"""relay_health unit tests — negative-result cache for the stealth relay."""

import pytest

from gateway.service import relay_health
from gateway.service.relay_health import (
    is_relay_down,
    note_relay_failure,
    note_relay_success,
    purge,
    relay_key,
    reset_for_tests,
)


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch):
    reset_for_tests()
    monkeypatch.delenv("SUPREMEAI_RELAY_COOLDOWN_S", raising=False)
    monkeypatch.delenv("SUPREMEAI_RELAY_FAILURE_THRESHOLD", raising=False)
    yield
    reset_for_tests()


TARGET = "https://supremeai-scraper-node.onrender.com/v1/chat/completions"


def test_relay_key_is_stable_and_strips_query():
    assert relay_key(TARGET) == relay_key(TARGET + "?x=1")
    assert relay_key(TARGET).startswith("https://supremeai-scraper-node.onrender.com")


def test_unknown_relay_is_not_down():
    assert is_relay_down(TARGET) is False


def test_404_opens_cooldown_immediately():
    # বাংলা: route-missing 404 deterministic — একবারেই quarantine।
    note_relay_failure(TARGET, status=404, reason="http_404")
    assert is_relay_down(TARGET) is True


def test_single_5xx_does_not_open_but_second_does():
    note_relay_failure(TARGET, status=502, reason="http_502")
    assert is_relay_down(TARGET) is False
    note_relay_failure(TARGET, status=502, reason="http_502")
    assert is_relay_down(TARGET) is True


def test_success_clears_quarantine():
    note_relay_failure(TARGET, status=404, reason="http_404")
    assert is_relay_down(TARGET) is True
    note_relay_success(TARGET)
    assert is_relay_down(TARGET) is False


def test_cooldown_expires_half_open(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_RELAY_COOLDOWN_S", "1")
    note_relay_failure(TARGET, status=404, reason="http_404")
    assert is_relay_down(TARGET, now=relay_health.time.monotonic()) is True
    later = relay_health.time.monotonic() + 1.1
    assert is_relay_down(TARGET, now=later) is False  # half-open: probe allowed


def test_stale_failure_streak_resets_within_window(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_RELAY_FAILURE_THRESHOLD", "2")
    note_relay_failure(TARGET, status=503, reason="http_503")
    # বাংলা: জানালার (90s) বাইরে পুরোনো ব্যর্থতা streak রিসেট — দুই একক
    # ব্যর্থতা কখনো দুই-স্ট্রিক হয়ে cooldown খুলবে না।
    entry = relay_health._STATE[relay_key(TARGET)]
    entry["last_failure_at"] = relay_health.time.monotonic() - 120.0
    note_relay_failure(TARGET, status=503, reason="http_503")
    assert is_relay_down(TARGET) is False


def test_snapshot_masks_host_and_reports_state():
    note_relay_failure(TARGET, status=404, reason="http_404")
    snap = relay_health.snapshot()
    assert len(snap) == 1
    row = snap[0]
    assert row["state"] == "down"
    assert "supremeai-scraper-node" in row["relay"]
    assert "chat/completions" not in row["relay"]  # path never leaks to admin surface
    assert row["last_status"] == 404


def test_purge_clears_and_returns_count():
    note_relay_failure(TARGET, status=404, reason="http_404")
    note_relay_failure("https://other-relay.example.com/v1/chat/completions", status=404, reason="x")
    assert purge() == 2
    assert relay_health.snapshot() == []


def test_failure_tracking_never_raises_on_bad_input():
    # বাংলা: fail-open — health tracking কোনো অবস্থাতেই রিকোয়েস্ট ভাঙবে না।
    note_relay_failure("", status=404)
    note_relay_failure("not a url \x00", status=404)
    assert is_relay_down("") is False
