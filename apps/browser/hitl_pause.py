"""
browser/hitl_pause.py — HITL pause-and-resume for the agent loop (#1998,
plan item 3).

Frame: the repo's EXISTING HITL pattern — suspend → one-time resume token →
consume (replay-proof) — implemented by literally reusing
``core.services.hitl.resume_token`` (HMAC-signed payload, sha256 token-hash
burn, TTL, single-use). Only the STORAGE behind the token ledger is local:
``resume_token``'s engine contract is a three-call micro-interface
(``db.client.collection(name).document(id)`` → ``get``/``to_dict``/``update``)
which ``_LocalEngine`` satisfies with an in-process dict. No new token
system, no new crypto, no Firestore dependency for the satellite.

Flow (spec): a recipe step ``{"action": "pause_for_user", "reason": ...}``
(or the auto-detected 2FA/captcha/payment challenge) suspends the run with
status ``WAITING_FOR_USER`` → the canvas shows "Take Control" (#1997) → the
human finishes → "Continue" consumes the token → the agent re-invokes the
REMAINING steps (the login itself survives via encrypted storage_state —
``persistent_profile``).

Limits stated honestly: the token ledger is process-local (single-instance
satellite; a multi-instance deploy would swap _LocalEngine for Redis — same
swap the takeover tokens already make). Detection is deliberately
conservative (fail-open: no match = AI keeps going; an explicit
``pause_for_user`` step is always available).
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from typing import Any

logger = logging.getLogger("supremeai.browser.hitl_pause")

__all__ = [
    "WAITING_FOR_USER",
    "PAUSE_TTL_SECONDS",
    "suspend",
    "resume",
    "status",
    "detect_pause_reason",
    "PauseError",
]

WAITING_FOR_USER = "waiting_for_user"
PAUSE_TTL_SECONDS = 15 * 60  # matches SESSION_TTL_SECONDS — a pause outlives neither


class PauseError(RuntimeError):
    """Honest failure surface for the pause registry (never silent)."""


def _validated_ttl(ttl_seconds: int | None) -> int:
    """Return a bounded pause lifetime; reject values that weaken expiry."""
    if ttl_seconds is None:
        return PAUSE_TTL_SECONDS
    # বাংলা মন্তব্য: টাইপ কোয়েরি/বুলিয়ান/ভগ্নাংশকে int() দিয়ে চুপচাপ বদলালে caller-এর TTL বদলে যায়।
    if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int):
        raise PauseError("pause TTL must be an integer number of seconds")
    if not 1 <= ttl_seconds <= PAUSE_TTL_SECONDS:
        raise PauseError(f"pause TTL must be between 1 and {PAUSE_TTL_SECONDS} seconds")
    return ttl_seconds


# pause_id -> status mirror (the token ledger itself lives in _TOKEN_STORE)
_PAUSES: dict[str, dict[str, Any]] = {}

# ---------------------------------------------------------------------------
# resume_token engine adapter — duck-types the Firestore micro-interface
# resume_token touches (collection/document/get/to_dict/update) with a dict.
# ---------------------------------------------------------------------------
_TOKEN_STORE: dict[str, dict[str, Any]] = {}


class _Doc:
    def __init__(self, data: dict[str, Any] | None) -> None:
        self._data = data
        self.exists = data is not None

    def to_dict(self) -> dict[str, Any] | None:
        return dict(self._data) if self._data is not None else None


class _DocRef:
    def __init__(self, rid: str) -> None:
        self._rid = rid

    def get(self) -> _Doc:
        return _Doc(_TOKEN_STORE.get(self._rid))

    def update(self, patch: dict[str, Any]) -> None:
        current = _TOKEN_STORE.get(self._rid) or {}
        current.update(patch)
        _TOKEN_STORE[self._rid] = current


class _Collection:
    def document(self, rid: str) -> _DocRef:
        return _DocRef(rid)


class _Client:
    def collection(self, name: str) -> _Collection:
        return _Collection()


class _DB:
    client = _Client()


class _LocalEngine:
    """The entire resume_token engine contract, process-local."""

    collection_name = "browser_pauses"
    db = _DB()


def _resume_token():
    """Lazy, dual-layout import — core is absent in the flat relay image."""
    try:
        from core.services.hitl import resume_token
    except ImportError as exc:  # pragma: no cover — honest degrade
        raise PauseError(
                "HITL resume-token module unavailable (core package not installed) — "
                "pause/resume is fail-closed in this deployment"
            ) from exc
    return resume_token


def suspend(
    reason: str = "user_interaction_required",
    actor_id: str = "user",
    *,
    ttl_seconds: int | None = None,
    pause_id: str | None = None,
) -> dict[str, Any]:
    """Suspend an agent run → WAITING_FOR_USER + one-time resume token.

    Returns the raw token exactly once (resume_token's contract); only its
    sha256 hash is stored. Raises PauseError when the token module or its
    signing secret is unavailable (fail-closed — never an unsigned token).
    """
    ttl = _validated_ttl(ttl_seconds)
    rt = _resume_token()
    pid = pause_id or f"pause-{uuid.uuid4().hex[:16]}"

    # issue_resume_token requires an existing ledger document.
    _TOKEN_STORE.setdefault(pid, {"resume_tokens": []})
    try:
        token = rt.issue_resume_token(_LocalEngine(), pid, actor_id, ttl_seconds=ttl)
    except Exception as exc:  # noqa: BLE001 — surface as an honest pause failure
        _TOKEN_STORE.pop(pid, None)
        raise PauseError(f"could not issue resume token: {exc}") from exc

    now = datetime.now(UTC)
    record = {
        "pause_id": pid,
        "state": WAITING_FOR_USER,
        "reason": str(reason or "user_interaction_required"),
        "actor_id": actor_id,
        "issued_at": now.isoformat(),
        "expires_in": ttl,
    }
    # Raw token leaves ONLY in this response (hitl_bridge out-of-band
    # contract); the status mirror never retains it — the ledger keeps the
    # sha256 hash, nothing else.
    _PAUSES[pid] = dict(record)
    logger.info("[browser-hitl] suspended (%s): %s", record["reason"], pid)
    return {**record, "resume_token": token}


def resume(pause_id: str, token: str) -> dict[str, Any]:
    """Consume the one-time token and clear the pause.

    Raises resume_token's typed errors (forged / expired / already-used) —
    replay of a leaked token fails after the first burn.
    """
    rt = _resume_token()
    actor_id = rt.consume_resume_token(_LocalEngine(), str(pause_id or ""), str(token or ""))
    _PAUSES.pop(str(pause_id), None)
    logger.info("[browser-hitl] resumed: %s (actor=%s)", pause_id, actor_id)
    return {"state": "resumed", "pause_id": pause_id, "actor_id": actor_id}


def status(pause_id: str) -> dict[str, Any]:
    """Current state of a pause; 'expired' once the TTL passes (mirror only)."""
    record = _PAUSES.get(str(pause_id or ""))
    if record is None:
        return {"pause_id": pause_id, "state": "unknown"}
    try:
        issued = datetime.fromisoformat(record["issued_at"])
        if issued.timestamp() + record["expires_in"] < datetime.now(UTC).timestamp():
            return {"pause_id": pause_id, "state": "expired", "reason": record["reason"]}
    except (KeyError, ValueError) as exc:  # pragma: no cover — corrupt mirror
        logger.debug("hitl_pause: corrupt pause mirror, reporting unknown state")
        return {"pause_id": pause_id, "state": "unknown"}
    return {
        "pause_id": pause_id,
        "state": record["state"],
        "reason": record["reason"],
        "expires_in": record["expires_in"],
    }


# ---------------------------------------------------------------------------
# Conservative challenge detection (spec: 2FA / payment / hard captcha).
# Deliberately fail-open: only strong challenge phrases match — a page merely
# MENTIONING "reCAPTCHA" (the ubiquitous badge) must not pause the run.
# ---------------------------------------------------------------------------
_CHALLENGE_MARKERS: tuple[tuple[str, str], ...] = (
    ("i'm not a robot", "captcha"),
    ("i am not a robot", "captcha"),
    ("verify you are human", "captcha"),
    ("select all images", "captcha"),
    ("unusual traffic", "captcha"),
    ("checking your browser", "captcha"),
    ("security challenge", "captcha"),
    ("two-factor", "two_factor"),
    ("two factor", "two_factor"),
    ("enter the 6-digit", "two_factor"),
    ("enter the code", "two_factor"),
    ("one-time code", "two_factor"),
    ("verify it's you", "two_factor"),
    ("verify your identity", "two_factor"),
    ("3-d secure", "payment"),
    ("payment verification", "payment"),
    ("additional verification required", "payment"),
)


def detect_pause_reason(page_text: str | None) -> str | None:
    """Return a normalized pause reason when the page shows a real challenge."""
    text = (page_text or "").casefold()
    if not text:
        return None
    for marker, reason in _CHALLENGE_MARKERS:
        if marker in text:
            return reason
    return None
