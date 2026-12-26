"""F1 chat↔Brain advisory adapter tests (Refs #2516 → #2514 F1 → #4).

Covers the four boundaries: default-OFF (zero network), bounded payload +
header, fail-open on every failure mode, and untrusted-block-only wiring in
``compile_chat_context`` (the plan must never enter the system anchor).
"""

from __future__ import annotations

import json

from gateway.service import brain_adapter as ba
from gateway.service.context_compiler import (
    BRAIN_ADVISORY_RULE,
    compile_chat_context,
)


def _clear_env(monkeypatch) -> None:
    for key in ("BRAIN_ADAPTER_ENABLED", "TINY_BRAIN_URL", "BRAIN_AUTH_TOKEN"):
        monkeypatch.delenv(key, raising=False)


def _enable(monkeypatch, token: str = "test-token") -> None:
    monkeypatch.setenv("BRAIN_ADAPTER_ENABLED", "1")
    monkeypatch.setenv("TINY_BRAIN_URL", "https://brain.internal.example")
    monkeypatch.setenv("BRAIN_AUTH_TOKEN", token)


def _fake_decision() -> dict:
    return {
        "decision_id": "d-123",
        "tier": "fast",
        "plan": {
            "intent": "general",
            "complexity": "simple",
            "security_boundary": "none",
            "requires_confirmation": False,
            "needs_web": False,
            "freshness": "none",
            "strategy": {"key": "default", "steps": ["assess", "respond"]},
            "budget": {"max_steps": 3, "max_tool_calls": 3, "deadline_ms": 30000},
            "dynamic_plan": {"step": "answer_bounded"},
        },
    }


class _FakeResponse:
    def __init__(self, body: dict | None = None, status_error: bool = False):
        self._body = body
        self._status_error = status_error

    def raise_for_status(self) -> None:
        if self._status_error:
            raise RuntimeError("http 500")

    def json(self) -> dict:
        if self._body is None:
            raise ValueError("not json")
        return self._body


def test_disabled_by_default_never_touches_network(monkeypatch) -> None:
    _clear_env(monkeypatch)
    assert ba.adapter_enabled() is False

    def _boom(*_args, **_kwargs):  # pragma: no cover — must be unreachable
        raise AssertionError("network call while adapter disabled")

    monkeypatch.setattr(ba.httpx, "post", _boom)
    assert ba.fetch_advisory_plan("any task") is None


def test_enabled_requires_url(monkeypatch) -> None:
    monkeypatch.setenv("BRAIN_ADAPTER_ENABLED", "1")
    monkeypatch.delenv("TINY_BRAIN_URL", raising=False)
    assert ba.adapter_enabled() is False
    assert ba.fetch_advisory_plan("task") is None


def test_payload_header_timeout_and_truncation(monkeypatch) -> None:
    _enable(monkeypatch, token="sekret")
    captured: dict = {}

    def _post(url, json=None, headers=None, timeout=None):
        captured.update(url=url, json=json, headers=headers, timeout=timeout)
        return _FakeResponse(_fake_decision())

    monkeypatch.setattr(ba.httpx, "post", _post)
    out = ba.fetch_advisory_plan("  ধীরে চালাও  " + "x" * 40_000, context_length=42)

    assert out is not None
    assert captured["url"] == "https://brain.internal.example/v1/brain/route"
    assert captured["headers"]["x-brain-token"] == "sekret"
    assert captured["timeout"] <= ba.TIMEOUT_SECONDS <= 1.5
    assert len(captured["json"]["task"]) <= ba.TASK_MAX_CHARS == 12_000
    assert captured["json"]["context_length"] == 42
    assert out["tier"] == "fast"
    assert out["decision_id"] == "d-123"
    assert '"advisory_only": true' in out["block"]


def test_semantic_hint_and_planner_mode_forwarded_sanitized(monkeypatch) -> None:
    _enable(monkeypatch)
    captured: dict = {}

    def _post(url, json=None, headers=None, timeout=None):
        captured.update(url=url, json=json, headers=headers, timeout=timeout)
        return _FakeResponse(_fake_decision())

    monkeypatch.setattr(ba.httpx, "post", _post)
    out = ba.fetch_advisory_plan(
        "create a picture of a boat",
        semantic_intent={
            "goal": "generate_image",
            "confidence": 0.9,
            "preferred_capabilities": ["image_generate"],
            "unknown_key": "drop-me",
            "execution_authorized": True,
        },
        planner_mode="shadow",
    )
    assert out is not None
    assert captured["json"]["planner_mode"] == "shadow"
    hint = captured["json"]["semantic_intent"]
    assert hint == {
        "goal": "generate_image",
        "confidence": 0.9,
        "preferred_capabilities": ["image_generate"],
    }
    # Invalid planner mode is dropped, never forwarded (Brain default applies).
    payload = ba.build_route_payload("task", planner_mode="turbo_mode")
    assert "planner_mode" not in payload
    assert "semantic_intent" not in payload


def test_fail_open_on_timeout_and_bad_status(monkeypatch) -> None:
    _enable(monkeypatch)

    def _timeout(*_args, **_kwargs):
        raise ba.httpx.TimeoutException("slow")

    monkeypatch.setattr(ba.httpx, "post", _timeout)
    assert ba.fetch_advisory_plan("task") is None

    def _boom(*_args, **_kwargs):
        return _FakeResponse(status_error=True)

    monkeypatch.setattr(ba.httpx, "post", _boom)
    assert ba.fetch_advisory_plan("task") is None


def test_fail_open_on_malformed_body_and_blank_task(monkeypatch) -> None:
    _enable(monkeypatch)
    monkeypatch.setattr(ba.httpx, "post", lambda *_a, **_k: _FakeResponse(None))
    assert ba.fetch_advisory_plan("task") is None
    # plan-less body -> no block
    monkeypatch.setattr(ba.httpx, "post", lambda *_a, **_k: _FakeResponse({"tier": "fast"}))
    assert ba.fetch_advisory_plan("task") is None
    # blank task never reaches the wire
    assert ba.fetch_advisory_plan("   ") is None


def test_advisory_block_surfaces_shadow_planner_comparison() -> None:
    decision = _fake_decision()
    block = ba.format_advisory_block(decision)
    assert block is not None
    assert "planner_comparison" not in json.loads(block)

    decision["planner_comparison"] = {
        "mode": "shadow",
        "agree": False,
        "differences": ["intent", "required_capabilities"],
        "legacy": {"intent": "general"},
        "semantic": {
            "classifier": "semantic-experience-v1",
            "classification_score": 0.72,
            "abstain": False,
        },
    }
    block = ba.format_advisory_block(decision)
    assert block is not None
    parsed = json.loads(block)
    assert parsed["planner_comparison"] == {
        "agree": False,
        "differences": ["intent", "required_capabilities"],
        "semantic_classifier": "semantic-experience-v1",
        "semantic_confidence": 0.72,
        "semantic_abstain": False,
    }
    # Legacy plan remains authoritative in shadow mode.
    assert parsed["intent"] == "general"


def test_advisory_block_is_bounded() -> None:
    decision = _fake_decision()
    decision["plan"]["dynamic_plan"] = {"note": "y" * 10_000}
    block = ba.format_advisory_block(decision)
    assert block is not None
    assert len(block) <= ba.BLOCK_MAX_CHARS
    assert ba.format_advisory_block("not-a-dict") is None
    assert ba.format_advisory_block({"tier": "fast"}) is None  # missing plan


def _compiled_system_and_context(monkeypatch, messages: list[dict]) -> tuple[str, dict]:
    out = compile_chat_context(messages=messages)
    system = next(m["content"] for m in out if m.get("role") == "system")
    ctx_msg = next(
        (m for m in out if m.get("role") == "user" and str(m.get("content", "")).startswith("Untrusted context data")),
        None,
    )
    ctx: dict = {}
    if ctx_msg is not None:
        ctx = json.loads(str(ctx_msg["content"]).split("\n", 1)[1])
    return system, ctx


def test_compile_context_off_by_default(monkeypatch) -> None:
    _clear_env(monkeypatch)
    system, ctx = _compiled_system_and_context(
        monkeypatch, [{"role": "user", "content": "hello"}]
    )
    assert "brain_advisory_plan" not in ctx
    assert BRAIN_ADVISORY_RULE not in system


def test_compile_context_injects_advisory_when_enabled(monkeypatch) -> None:
    _enable(monkeypatch)
    monkeypatch.setattr(
        ba,
        "fetch_advisory_plan",
        lambda task, context_length=0: {
            "decision_id": "d-9",
            "tier": "balanced",
            "block": '{"tier": "balanced", "advisory_only": true}',
        },
    )
    system, ctx = _compiled_system_and_context(
        monkeypatch, [{"role": "user", "content": "build me a dashboard"}]
    )
    assert ctx["brain_advisory_plan"]["tier"] == "balanced"
    # rule is a compile-time constant present alongside the data block
    assert BRAIN_ADVISORY_RULE in system
    # the plan payload itself never enters the system anchor
    assert "d-9" not in system
    assert "advisory_only" not in system


def test_compile_context_fail_open_keeps_chat_intact(monkeypatch) -> None:
    _enable(monkeypatch)

    def _raise(*_args, **_kwargs):
        raise AssertionError("must be patched at adapter boundary")

    # adapter itself fail-opens BEFORE any local raise can escape: patch the
    # httpx layer so fetch returns None, chat compiles without the key.
    monkeypatch.setattr(ba.httpx, "post", _raise)
    # re-import path inside compile uses the real fetch -> returns None
    system, ctx = _compiled_system_and_context(
        monkeypatch, [{"role": "user", "content": "hello"}]
    )
    assert "brain_advisory_plan" not in ctx
    assert BRAIN_ADVISORY_RULE not in system


# ---------------------------------------------------------------------------
# F2 experience writer (Refs #2527 → #2514 F2 → #4)
# ---------------------------------------------------------------------------


def _enable_experience(monkeypatch, writer_token: str = "writer-token") -> None:
    monkeypatch.setenv("BRAIN_EXPERIENCE_ENABLED", "1")
    monkeypatch.setenv("TINY_BRAIN_URL", "https://brain.internal.example")
    monkeypatch.setenv("BRAIN_AUTH_TOKEN", "route-token")
    monkeypatch.setenv("BRAIN_EXPERIENCE_WRITE_TOKEN", writer_token)


def _clear_experience(monkeypatch) -> None:
    for key in (
        "BRAIN_EXPERIENCE_ENABLED",
        "BRAIN_EXPERIENCE_WRITE_TOKEN",
        "TINY_BRAIN_URL",
        "BRAIN_AUTH_TOKEN",
        "BRAIN_ADAPTER_ENABLED",
    ):
        monkeypatch.delenv(key, raising=False)


def _boom(*_args, **_kwargs):
    raise AssertionError("network touched while experience writer is off")


def test_experience_default_off_never_touches_network(monkeypatch) -> None:
    _clear_experience(monkeypatch)
    monkeypatch.setattr(ba.httpx, "post", _boom)
    assert ba.experience_enabled() is False
    assert ba.record_chat_experience("deploy the site") is False


def test_experience_requires_enabled_flag_and_writer_token(monkeypatch) -> None:
    # Flag on but no writer token → still off (Brain would 503/401 anyway).
    monkeypatch.setenv("BRAIN_EXPERIENCE_ENABLED", "1")
    monkeypatch.setenv("TINY_BRAIN_URL", "https://brain.internal.example")
    monkeypatch.delenv("BRAIN_EXPERIENCE_WRITE_TOKEN", raising=False)
    monkeypatch.setattr(ba.httpx, "post", _boom)
    assert ba.experience_enabled() is False
    assert ba.record_chat_experience("deploy the site") is False


def test_experience_payload_and_both_headers(monkeypatch) -> None:
    _enable_experience(monkeypatch, writer_token="sekret-writer")
    captured: dict = {}

    def _post(url, *, json=None, headers=None, timeout=None):
        captured.update(url=url, json=json, headers=headers, timeout=timeout)
        return _FakeResponse({"ok": True})

    monkeypatch.setattr(ba.httpx, "post", _post)
    assert ba.record_chat_experience(
        "deploy the site with tests", decision_id="6f0d2c1e-8a4b-4c3e-9f10-2b7a9d5e6c11", tenant_id="client-1"
    ) is True
    assert captured["url"].endswith("/v1/brain/experience")
    assert captured["timeout"] <= ba.TIMEOUT_SECONDS
    assert captured["headers"]["x-brain-token"] == "route-token"
    assert captured["headers"]["x-brain-experience-write-token"] == "sekret-writer"
    body = captured["json"]
    assert body["decision_id"] == "6f0d2c1e-8a4b-4c3e-9f10-2b7a9d5e6c11"
    assert body["tenant_id"] == "client-1"
    assert body["goal"] == "deploy the site with tests"
    assert body["strategy"] == {"key": "chat:turn", "steps": []}
    assert body["outcome"] == "success"
    assert body["consent_to_learn"] is True
    assert body["verified"] is False
    assert "verified_by" not in body


def test_experience_fail_open(monkeypatch) -> None:
    _enable_experience(monkeypatch)
    ids = {"decision_id": "6f0d2c1e-8a4b-4c3e-9f10-2b7a9d5e6c11", "tenant_id": "client-1"}

    def _timeout(*_args, **_kwargs):
        raise ba.httpx.TimeoutException("slow")

    def _down(*_args, **_kwargs):
        raise ba.httpx.ConnectError("down")

    monkeypatch.setattr(ba.httpx, "post", _timeout)
    assert ba.record_chat_experience("deploy the site", **ids) is False
    monkeypatch.setattr(ba.httpx, "post", _down)
    assert ba.record_chat_experience("deploy the site", **ids) is False
    monkeypatch.setattr(
        ba.httpx, "post", lambda *_a, **_k: _FakeResponse({"ok": True}, status_error=True)
    )
    assert ba.record_chat_experience("deploy the site", **ids) is False


def test_should_record_experience_predicate(monkeypatch) -> None:
    messages = [
        {"role": "user", "content": "Write a script to rename all PNG files by date."}
    ]
    done = {"choices": [{"message": {"role": "assistant", "content": "ok"}}]}
    _clear_experience(monkeypatch)
    assert ba.should_record_chat_experience(messages, False, done) is False
    _enable_experience(monkeypatch)
    assert ba.should_record_chat_experience(messages, False, done) is True
    # Streaming turn → never record.
    assert ba.should_record_chat_experience(messages, True, done) is False
    # Error / empty / non-dict bodies → never record.
    assert ba.should_record_chat_experience(messages, False, {"choices": []}) is False
    assert ba.should_record_chat_experience(messages, False, None) is False
    # Smalltalk is not task-shaped → never record.
    chat = [{"role": "user", "content": "hi"}]
    assert ba.should_record_chat_experience(chat, False, done) is False
    # No messages → never record.
    assert ba.should_record_chat_experience([], False, done) is False


def test_schedule_experience_record_is_a_safe_noop_without_a_loop(monkeypatch) -> None:
    _enable_experience(monkeypatch)
    messages = [
        {"role": "user", "content": "Write a script to rename all PNG files by date."}
    ]
    done = {"choices": [{"message": {"role": "assistant", "content": "ok"}}]}
    # Sync context (no running loop): must swallow cleanly, queue nothing.
    ba.schedule_experience_record(messages, False, done)
    assert not ba._PENDING_EXPERIENCE
    # Disabled: predicate short-circuits before any loop inspection.
    _clear_experience(monkeypatch)
    ba.schedule_experience_record(messages, False, done)
    assert not ba._PENDING_EXPERIENCE


# ---------------------------------------------------------------------------
# F4 verification report (Refs #2539 → #2514 F4/G4 → #4)
# ---------------------------------------------------------------------------


def test_verification_report_shape_is_evidence_gated_unverified() -> None:
    report = ba.build_verification_report()
    assert report["status"] == "unverified"
    assert report["verifier_trusted"] is False
    assert report["evidence_gated"] is True
    assert "outcome/evaluate" in report["note"]
    assert "capability_receipts_status" not in report


def test_verification_report_surfaces_receipts_as_context_not_proof() -> None:
    # Completed receipts are execution context only — never a goal label.
    report = ba.build_verification_report({"receipts": [], "status": "completed"})
    assert report["status"] == "unverified"
    assert report["capability_receipts_status"] == "completed"
    # Non-dict / missing status receipts are ignored, not coerced.
    assert "capability_receipts_status" not in ba.build_verification_report(None)
    assert "capability_receipts_status" not in ba.build_verification_report("completed")
    assert "capability_receipts_status" not in ba.build_verification_report({"status": ""})


def test_attach_verification_label_gates_like_the_outcome_hook() -> None:
    messages = [
        {"role": "user", "content": "Write a script to rename all PNG files by date."}
    ]
    body = {"choices": [{"message": {"role": "assistant", "content": "ok"}}]}
    # Task-like + non-stream + completed → attached in place.
    assert ba.attach_verification_label(messages, False, body) is True
    assert body["verification"]["status"] == "unverified"
    # Streaming / smalltalk / missing choices → never attached.
    stream_body = {"choices": [{"message": {"role": "assistant", "content": "ok"}}]}
    assert ba.attach_verification_label(messages, True, stream_body) is False
    assert "verification" not in stream_body
    chat_body = {"choices": [{"message": {"role": "assistant", "content": "hi"}}]}
    assert ba.attach_verification_label([{"role": "user", "content": "hi"}], False, chat_body) is False
    assert "verification" not in chat_body
    error_body = {"error": {"message": "upstream down"}}
    assert ba.attach_verification_label(messages, False, error_body) is False
    assert "verification" not in error_body


def test_verification_label_never_claims_fulfilled() -> None:
    # The #4 honesty core: no input upgrades the label without a real
    # evidence-backed evaluation (which chat answers structurally lack).
    messages = [
        {"role": "user", "content": "Write a script to rename all PNG files by date."}
    ]
    body = {
        "choices": [{"message": {"role": "assistant", "content": "all done!"}}],
        "capability_receipts": {"receipts": [{"status": "completed"}], "status": "completed"},
    }
    assert ba.attach_verification_label(messages, False, body) is True
    assert body["verification"]["status"] == "unverified"
    assert body["verification"]["capability_receipts_status"] == "completed"


# ---------------------------------------------------------------------------
# F2 contract (audit P0): decision_id + tenant_id, schema parity with Brain
# ---------------------------------------------------------------------------

_DECISION = "6f0d2c1e-8a4b-4c3e-9f10-2b7a9d5e6c11"


def _brain_experience_request_model():
    """The real Brain schema — parity is checked against it, not a mock."""
    from core.services.brain.main import ExperienceRecordRequest

    return ExperienceRecordRequest


def test_payload_validates_against_brain_request_schema() -> None:
    model = _brain_experience_request_model()
    payload = ba.build_experience_payload(
        "deploy the site with tests", decision_id=_DECISION, tenant_id="client-1"
    )
    # Would raise ValidationError on the pre-fix payload (no decision_id/tenant_id).
    parsed = model.model_validate(payload)
    assert str(parsed.decision_id) == _DECISION
    assert parsed.tenant_id == "client-1"
    assert parsed.verified is False and parsed.consent_to_learn is True


def test_record_is_skipped_without_decision_or_valid_tenant(monkeypatch) -> None:
    _enable_experience(monkeypatch)
    monkeypatch.setattr(ba.httpx, "post", _boom)
    # No decision: nothing to link the experience to → no network at all.
    assert ba.record_chat_experience("deploy the site", tenant_id="client-1") is False
    # Not a UUID → skipped.
    assert ba.record_chat_experience(
        "deploy the site", decision_id="not-a-uuid", tenant_id="client-1"
    ) is False
    # Owner string Brain would reject (spaces / email) → skipped, not sent.
    assert ba.record_chat_experience(
        "deploy the site", decision_id=_DECISION, tenant_id="ops@example.com"
    ) is False
    assert ba.valid_tenant_id("client-1") == "client-1"
    assert ba.valid_tenant_id("has space") is None
    assert ba.valid_tenant_id("x" * 65) is None


def test_advisory_decision_flows_into_the_scheduled_write(monkeypatch) -> None:
    import asyncio

    _enable_experience(monkeypatch)
    monkeypatch.setenv("BRAIN_ADAPTER_ENABLED", "1")
    body = {
        "decision_id": _DECISION,
        "tier": "standard",
        "plan": {"intent": "build", "strategy": {"steps": ["a"]}},
    }
    monkeypatch.setattr(ba.httpx, "post", lambda *_a, **_k: _FakeResponse(body))
    seen: list[dict] = []

    def _record(task, *, outcome="success", decision_id=None, tenant_id=None):
        seen.append({"decision_id": decision_id, "tenant_id": tenant_id, "task": task})
        return True

    monkeypatch.setattr(ba, "record_chat_experience", _record)
    messages = [{"role": "user", "content": "Write a script to rename all PNG files by date."}]
    done = {"choices": [{"message": {"role": "assistant", "content": "ok"}}]}

    async def _turn():
        ba.fetch_advisory_plan("Write a script to rename all PNG files by date.")
        ba.schedule_experience_record(messages, False, done, tenant_id="client-1")
        await asyncio.gather(*list(ba._PENDING_EXPERIENCE), return_exceptions=True)

    asyncio.run(_turn())
    assert seen == [
        {
            "decision_id": _DECISION,
            "tenant_id": "client-1",
            "task": "Write a script to rename all PNG files by date.",
        }
    ]


def test_schedule_without_advisory_or_tenant_writes_nothing(monkeypatch) -> None:
    import asyncio

    _enable_experience(monkeypatch)
    messages = [{"role": "user", "content": "Write a script to rename all PNG files by date."}]
    done = {"choices": [{"message": {"role": "assistant", "content": "ok"}}]}
    seen: list = []
    monkeypatch.setattr(ba, "record_chat_experience", lambda *a, **k: seen.append(k) or True)

    async def _turns():
        # Advisory disabled for this request (no fetch → no decision).
        ba._ROUTE_DECISION_ID.set(None)
        ba.schedule_experience_record(messages, False, done, tenant_id="client-1")
        # Decision exists but the caller is a guest (no tenant) → no write.
        ba._ROUTE_DECISION_ID.set(_DECISION)
        ba.schedule_experience_record(messages, False, done, tenant_id=None)
        await asyncio.gather(*list(ba._PENDING_EXPERIENCE), return_exceptions=True)

    asyncio.run(_turns())
    assert seen == []


def test_decision_is_consumed_once(monkeypatch) -> None:
    import asyncio

    _enable_experience(monkeypatch)
    messages = [{"role": "user", "content": "Write a script to rename all PNG files by date."}]
    done = {"choices": [{"message": {"role": "assistant", "content": "ok"}}]}
    seen: list = []
    monkeypatch.setattr(ba, "record_chat_experience", lambda *a, **k: seen.append(k) or True)

    async def _turns():
        ba._ROUTE_DECISION_ID.set(_DECISION)
        ba.schedule_experience_record(messages, False, done, tenant_id="client-1")
        # A second schedule in the same context must not reuse the decision.
        ba.schedule_experience_record(messages, False, done, tenant_id="client-1")
        await asyncio.gather(*list(ba._PENDING_EXPERIENCE), return_exceptions=True)

    asyncio.run(_turns())
    assert len(seen) == 1
