"""#1998 HITL pause/resume — one-time token frame (plan item 3).

Detection tests run everywhere (stdlib only). Token-flow tests importorskip
the ``core`` package: the resume_token module lives in core/, which the
satellite's federated checkout does not carry — there the capability is
genuinely absent (and ``suspend`` fails closed at runtime with PauseError),
so skipping THOSE tests is the honest outcome, while detection still runs.
"""

from __future__ import annotations

import pytest

import hitl_pause


@pytest.fixture()
def rt():
    return pytest.importorskip(
        "core.services.hitl.resume_token",
        reason="monorepo-only dependency (core/) — absent in the satellite federated checkout",
    )


# ---------------------------------------------------------------------------
# conservative challenge detection (runs everywhere)
# ---------------------------------------------------------------------------
def test_detect_matches_real_challenges():
    assert hitl_pause.detect_pause_reason("Please solve: I'm not a robot") == "captcha"
    assert hitl_pause.detect_pause_reason("Verify you are human to continue") == "captcha"
    assert hitl_pause.detect_pause_reason("Enter the 6-digit code from your app") == "two_factor"
    assert hitl_pause.detect_pause_reason("Two-factor authentication required") == "two_factor"
    assert hitl_pause.detect_pause_reason("Additional payment verification required") == "payment"
    assert hitl_pause.detect_pause_reason("3-D Secure step-up from your bank") == "payment"


def test_detect_is_conservative_fail_open():
    # the ubiquitous reCAPTCHA badge must NOT pause the run
    assert hitl_pause.detect_pause_reason("protected by reCAPTCHA Privacy Terms") is None
    assert hitl_pause.detect_pause_reason("Please log in with your password") is None
    assert hitl_pause.detect_pause_reason("") is None
    assert hitl_pause.detect_pause_reason(None) is None


def test_waiting_for_user_constant():
    assert hitl_pause.WAITING_FOR_USER == "waiting_for_user"
    assert hitl_pause.PAUSE_TTL_SECONDS == 15 * 60


# ---------------------------------------------------------------------------
# suspend → resume (needs core's resume_token)
# ---------------------------------------------------------------------------
def test_suspend_returns_waiting_state_and_one_time_token(rt):
    result = hitl_pause.suspend(reason="captcha", actor_id="alice")
    assert result["state"] == hitl_pause.WAITING_FOR_USER
    assert result["reason"] == "captcha"
    assert result["resume_token"] and "." in result["resume_token"]

    st = hitl_pause.status(result["pause_id"])
    assert st["state"] == hitl_pause.WAITING_FOR_USER
    assert "resume_token" not in st  # raw token never re-exposed

    done = hitl_pause.resume(result["pause_id"], result["resume_token"])
    assert done == {"state": "resumed", "pause_id": result["pause_id"], "actor_id": "alice"}
    assert hitl_pause.status(result["pause_id"])["state"] == "unknown"


def test_resume_is_single_use_replay_fails(rt):
    result = hitl_pause.suspend(reason="two_factor", actor_id="bob")
    hitl_pause.resume(result["pause_id"], result["resume_token"])
    with pytest.raises(rt.ResumeTokenAlreadyUsedError):
        hitl_pause.resume(result["pause_id"], result["resume_token"])


def test_resume_rejects_expired_forged_and_foreign_tokens(rt):
    expired = hitl_pause.suspend(reason="captcha", actor_id="alice", ttl_seconds=-5)
    with pytest.raises(rt.ResumeTokenExpiredError):
        hitl_pause.resume(expired["pause_id"], expired["resume_token"])

    other = hitl_pause.suspend(reason="captcha", actor_id="alice")
    with pytest.raises(rt.ResumeTokenError):
        hitl_pause.resume(other["pause_id"], "bm90LWEtdG9rZW4.Zm9yZ2Vk")

    # token bound to a different pause id
    with pytest.raises(rt.ResumeTokenError, match="not be bound|bound"):
        hitl_pause.resume("pause-someone-else", other["resume_token"])


def test_unknown_pause_status_is_honest(rt):
    assert hitl_pause.status("pause-none") == {"pause_id": "pause-none", "state": "unknown"}


def test_expired_status_mirror(rt):
    result = hitl_pause.suspend(reason="captcha", actor_id="a", ttl_seconds=-1)
    st = hitl_pause.status(result["pause_id"])
    assert st["state"] == "expired"
