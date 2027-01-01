"""Tests for voice_stream — TinyASR/PersonaPlex-inspired streaming voice lane।

বাংলা: চুক্তিগুলো — (১) PersonaPlex-style pinned system + sliding window,
(২) frame-VAD end-of-turn segmentation, (৩) TinyASR models.json version-rule
ও LID confidence টেবিল, (৪) backend না থাকলে সৎ unavailable (বানানো
transcript কখনো নয়, issue #445 doctrine), (৫) fake backend দিয়ে
partial→final→planner প্রবাহ। কোনো test-ই network/model স্পর্শ করে না।
"""

from __future__ import annotations

import math

import pytest
from core.services.brain.voice_stream import (
    NullASRBackend,
    PinnedContextBuilder,
    TinyASRBackend,
    VoiceServiceBackend,
    VoiceStreamConfig,
    VoiceTurnProcessor,
    VoiceTurnSegmenter,
    accept_lid,
    build_processor_from_env,
    events_to_text,
    frame_dbfs,
    lid_min_probability,
    resolve_model_entries,
)

FRAME = 1600  # 0.1s @ 16kHz


def _loud() -> list[int]:
    return [12000] * FRAME


def _silence() -> list[int]:
    return [0] * FRAME


# --- frame energy -----------------------------------------------------------

def test_frame_dbfs_silence_floor_and_loud_frame():
    assert frame_dbfs([]) == pytest.approx(-120.0)
    assert frame_dbfs(_silence()) == pytest.approx(-120.0)
    assert frame_dbfs(_loud()) == pytest.approx(20 * math.log10(12000 / 32768.0), rel=1e-3)


# --- pinned context (PersonaPlex pinning) -----------------------------------

def test_pinned_prefix_never_evicted_under_window_pressure():
    builder = PinnedContextBuilder("PINNED-SYSTEM", pinned_max_chars=100, window_max_chars=10)
    turns = [{"role": "user", "content": "x" * 50} for _ in range(6)]
    messages, meta = builder.build(turns)
    assert messages[0] == {"role": "system", "content": "PINNED-SYSTEM"}
    assert meta["pinned_chars"] == len("PINNED-SYSTEM")
    assert meta["window_turns"] == 0  # window budget 10 < একটি turn-ও (50) — তবু pin থাকে


def test_sliding_window_keeps_most_recent_turns_within_budget():
    builder = PinnedContextBuilder("SYS", window_max_chars=12)
    turns = [
        {"role": "user", "content": "aaaa"},
        {"role": "assistant", "content": "bbbb"},
        {"role": "user", "content": "cccc"},
        {"role": "assistant", "content": "dddd"},
    ]
    messages, meta = builder.build(turns)
    contents = [m["content"] for m in messages]
    assert contents == ["SYS", "bbbb", "cccc", "dddd"]
    assert meta["window_turns"] == 3
    assert meta["evicted_turns"] == 1


def test_persona_voice_separate_from_pinned_text():
    builder = PinnedContextBuilder("role prompt text", persona_voice="NATF2")
    messages, meta = builder.build([])
    assert messages == [{"role": "system", "content": "role prompt text"}]
    assert meta["voice"] == "NATF2"


def test_pinned_context_truncation_flag():
    builder = PinnedContextBuilder("s" * 50, pinned_max_chars=10)
    messages, meta = builder.build([])
    assert len(messages[0]["content"]) == 10
    assert meta["pinned_truncated"] is True


# --- segmentation ------------------------------------------------------------

def _small_config(**overrides) -> VoiceStreamConfig:
    base = {"min_speech_frames": 2, "eot_hangover_frames": 2, "max_turn_frames": 50}
    base.update(overrides)
    return VoiceStreamConfig(**base)


def test_segmenter_emits_turn_after_hangover_silence():
    seg = VoiceTurnSegmenter(_small_config())
    assert seg.push_frame(_loud()) is None
    assert seg.push_frame(_loud()) is None
    assert seg.push_frame(_silence()) is None
    out = seg.push_frame(_silence())
    assert out is not None
    assert out.speech_frames == 2
    assert out.total_frames == 4
    assert out.forced_split is False


def test_segmenter_ignores_short_blip_below_min_speech():
    seg = VoiceTurnSegmenter(_small_config(min_speech_frames=3, eot_hangover_frames=2))
    seg.push_frame(_loud())
    seg.push_frame(_silence())
    seg.push_frame(_silence())
    assert seg.flush() is None  # 1 speech frame < min 3 → বাতিল, fabricated turn নয়


def test_segmenter_forces_split_at_max_turn_frames():
    seg = VoiceTurnSegmenter(_small_config(min_speech_frames=2, eot_hangover_frames=99, max_turn_frames=4))
    seg.push_frame(_loud())
    seg.push_frame(_loud())
    seg.push_frame(_loud())
    out = seg.push_frame(_loud())
    assert out is not None
    assert out.forced_split is True
    assert out.total_frames == 4


def test_segmenter_multiple_turns_one_stream():
    seg = VoiceTurnSegmenter(_small_config())
    turns = []
    for frame in [_loud(), _loud(), _silence(), _silence(), _loud(), _loud()]:
        emitted = seg.push_frame(frame)
        if emitted is not None:
            turns.append(emitted)
    tail = seg.flush()
    if tail is not None:
        turns.append(tail)
    assert len(turns) == 2
    assert all(t.speech_frames == 2 for t in turns)


# --- TinyASR model resolution + LID ------------------------------------------

def test_resolve_model_entries_version_rule_example():
    entries = [
        {"languages": ["en", "ru", "uk"], "model": "v10.tzf.gz", "version": 10},
        {"languages": ["uk"], "model": "v11.tzf.gz", "version": 11},
    ]
    at10 = resolve_model_entries(entries, lib_version=10)
    assert at10["uk"]["model"] == "v10.tzf.gz"  # future version উপেক্ষা
    assert at10["en"]["model"] == "v10.tzf.gz"
    at11 = resolve_model_entries(entries, lib_version=11)
    assert at11["uk"]["model"] == "v11.tzf.gz"  # regroup হলেও per-code সর্বোচ্চ
    assert at11["en"]["model"] == "v10.tzf.gz"


def test_resolve_model_entries_normalizes_code_and_skips_future():
    entries = [
        {"languages": ["sr_latn"], "model": "sr.tzf.gz", "version": 12},
        {"languages": ["bn"], "model": "bn.tzf.gz", "version": 9},
    ]
    resolved = resolve_model_entries(entries, lib_version=11)
    assert "sr-latn" not in resolved  # v12 > lib 11 → পুরোপুরি বাদ
    assert resolved["bn"]["model"] == "bn.tzf.gz"  # v9 ≤ 11 → থাকে
    resolved12 = resolve_model_entries(entries, lib_version=12)
    assert resolved12["sr-latn"]["model"] == "sr.tzf.gz"  # underscore → hyphen normalize


def test_lid_confidence_thresholds_by_speech_seconds():
    assert lid_min_probability(1.0) == 0.85
    assert lid_min_probability(2.0) == 0.75
    assert lid_min_probability(5.0) == 0.6
    assert lid_min_probability(1.0, final=True) == 0.4
    assert accept_lid(0.8, 2.0) is True
    assert accept_lid(0.8, 1.0) is False
    assert accept_lid(0.5, 1.0, final=True) is True


# --- events to text ------------------------------------------------------------

def test_events_to_text_commit_partial_replace():
    raw = (
        '[{"type":"commit","words":[{"text":"hello"},{"text":",","join":true},{"text":"brain"}]},'
        ' {"type":"partial","open":[{"text":"wor"}],"tail":[{"text":"ld","join":true}]}]'
    )
    assert events_to_text(raw) == "hello, brain world"
    replaced = events_to_text(
        '[{"type":"commit","words":[{"text":"draft"}]},'
        ' {"type":"replace","words":[{"text":"final"}]}]'
    )
    assert replaced == "final"
    assert events_to_text("not json") == ""
    assert events_to_text(None) == ""


# --- processor -----------------------------------------------------------------

class _FakeBackend:
    def __init__(self):
        self.begun: list[str] = []
        self.pushed = 0

    def available(self) -> bool:
        return True

    def begin_turn(self, language: str) -> None:
        self.begun.append(language)

    def push_frame(self, pcm16) -> str:
        self.pushed += 1
        return f"partial-{self.pushed}"

    def finish_turn(self) -> dict:
        return {"status": "ok", "transcript": "hello brain", "language": "en"}


def test_processor_partial_then_final_with_fake_backend():
    backend = _FakeBackend()
    processor = VoiceTurnProcessor(
        _small_config(language_hints=("bn", "en")),
        backend=backend,
        planner=lambda text: {"intent": "test-plan", "echo": text},
    )
    events: list[dict] = []
    for frame in [_loud(), _loud(), _silence(), _silence()]:
        events.extend(processor.feed_frame(frame))
    partials = [e for e in events if e["type"] == "partial"]
    turns = [e for e in events if e["type"] == "turn"]
    assert partials and all(p["text"].startswith("partial-") for p in partials)
    assert backend.begun == ["bn"]
    assert len(turns) == 1
    assert turns[0]["status"] == "ok"
    assert turns[0]["transcript"] == "hello brain"
    assert turns[0]["plan"] == {"intent": "test-plan", "echo": "hello brain"}


def test_null_backend_processor_honest_unavailable_no_plan():
    processor = VoiceTurnProcessor(_small_config(), backend=NullASRBackend(), planner=lambda t: {"echo": t})
    events = processor.process_pcm(_loud() + _loud() + _silence() + _silence())
    turns = [e for e in events if e["type"] == "turn"]
    assert len(turns) == 1
    assert turns[0]["status"] == "unavailable"
    assert turns[0]["transcript"] == ""
    assert turns[0]["plan"] is None


def test_processor_default_planner_real_router():
    processor = VoiceTurnProcessor(_small_config(), backend=_FakeBackend())
    events = processor.process_pcm(_loud() + _loud() + _silence() + _silence())
    turn = [e for e in events if e["type"] == "turn"][0]
    assert turn["status"] == "ok"
    assert isinstance(turn["plan"], dict) and "intent" in turn["plan"]


def test_tinyasr_backend_missing_lib_is_honest_unavailable():
    backend = TinyASRBackend(lib_path="", model_path="")
    assert backend.available() is False
    backend.begin_turn("bn")
    assert backend.push_frame(_loud()) == ""
    result = backend.finish_turn()
    assert result["status"] == "unavailable"
    assert result["transcript"] == ""


def test_voice_service_backend_uses_injected_transcriber():
    seen: dict = {}

    def fake_transcribe(wav_bytes: bytes) -> dict:
        seen["is_wav"] = wav_bytes[:4] == b"RIFF"
        return {"status": "success", "transcript": "hi there"}

    backend = VoiceServiceBackend(transcribe_sync=fake_transcribe)
    backend.begin_turn("bn")
    assert backend.push_frame(_loud()) == ""  # batch backend: partial নেই
    result = backend.finish_turn()
    assert result["status"] == "ok"
    assert result["transcript"] == "hi there"
    assert seen["is_wav"] is True


def test_build_processor_from_env_defaults_null_backend(monkeypatch):
    monkeypatch.delenv("SUPREMEAI_BRAIN_ASR_BACKEND", raising=False)
    processor = build_processor_from_env(env={})
    assert isinstance(processor.backend, NullASRBackend)
    assert processor.backend.available() is False
