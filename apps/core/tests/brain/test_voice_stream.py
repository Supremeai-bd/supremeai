"""Tests for voice_stream — TinyASR/PersonaPlex-inspired streaming voice lane।

বাংলা: চুক্তিগুলো — (১) PersonaPlex-style pinned system + sliding window,
(২) frame-VAD end-of-turn segmentation, (৩) TinyASR models.json version-rule
ও LID confidence টেবিল, (৪) backend না থাকলে সৎ unavailable (বানানো
transcript কখনো নয়, issue #445 doctrine), (৫) fake backend দিয়ে
partial→final→planner প্রবাহ। কোনো test-ই network/model স্পর্শ করে না।
"""

from __future__ import annotations

import ctypes
import math
from array import array

import pytest
from core.services.brain.voice_stream import (
    NullASRBackend,
    PinnedContextBuilder,
    TinyASRBackend,
    VoiceServiceBackend,
    VoiceStreamConfig,
    VoiceTurnProcessor,
    VoiceTurnSegmenter,
    _tinylid_detect_with_lib,
    accept_lid,
    build_processor_from_env,
    events_to_text,
    frame_dbfs,
    has_eou_event,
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


# --- plan 0.2 follow-up: eou / tinylid / array buffers --------------------------


def test_has_eou_event_detects_library_end_of_turn():
    assert has_eou_event('[{"type":"commit","words":[]},{"type":"eou","at":3.1,"p":0.93}]')
    assert has_eou_event(b'[{"type":"eou","p":0.9}]')
    assert has_eou_event([{"type": "eou"}])
    assert not has_eou_event('[{"type":"commit","words":[]}]')
    assert not has_eou_event("not json")
    assert not has_eou_event(None)
    assert not has_eou_event({"type": "eou"})  # list নয় → নয়


def test_tinylid_detect_with_fake_lib():
    def _detect_ok(model, audio, n, candidates, lang_out, lang_len, p_out):
        assert candidates == b"bn,en"
        assert n == 1600
        ctypes.memmove(lang_out, b"bn\x00", 3)
        ctypes.cast(p_out, ctypes.POINTER(ctypes.c_float))[0] = 0.87
        return 1

    def _detect_none(model, audio, n, candidates, lang_out, lang_len, p_out):
        return 0  # no speech

    class _FakeLib:
        pass

    lib = _FakeLib()
    lib.tinylid_detect = _detect_ok
    audio = array("f", [0.0] * 1600)
    assert _tinylid_detect_with_lib(lib, ctypes, object(), audio, "bn,en") == "bn"

    lib.tinylid_detect = _detect_none
    assert _tinylid_detect_with_lib(lib, ctypes, object(), audio, "bn,en") is None


class _PendingTinyASRBackend(TinyASRBackend):
    """Fake C lib ছাড়া pending→detect→replay প্রবাহ পরীক্ষার জন্য subclass।"""

    def __init__(self, *, with_tinylid: bool):
        super().__init__(lib_path="x", model_path="y", sample_rate=16000)
        self._tinylid = object() if with_tinylid else None
        self.session_lang: str | None = None
        self.replayed = 0

    def _ensure_lib(self) -> bool:
        return True

    def _new_session(self, language: str) -> bool:
        self.session_lang = language
        self._session = "fake-session"  # type: ignore[assignment]
        return True

    def _push_raw(self, pcm16) -> str:
        self.replayed += len(pcm16)
        return "partial"

    def _detect_language(self, pending) -> str | None:
        return "en"


def test_tinyasr_tinylid_pending_buffers_then_detects_and_replays():
    backend = _PendingTinyASRBackend(with_tinylid=True)
    backend.begin_turn("bn")
    assert backend.session_lang is None  # hint দিয়ে এখনই session নয়
    for _ in range(9):  # 9 × 0.1s = 0.9s < 1s detect threshold
        assert backend.push_frame(_loud()) == ""
    assert backend.session_lang is None
    assert backend.push_frame(_loud()) == "partial"  # 1.0s পূর্ণ → detect + replay
    assert backend.session_lang == "en"  # detected ভাষাই session-এ গেছে
    assert backend.replayed == 16000  # জমানো সব audio session-এ replay হয়েছে
    assert backend._pending is None


def test_tinyasr_without_tinylid_starts_session_with_hint_immediately():
    backend = _PendingTinyASRBackend(with_tinylid=False)
    backend.begin_turn("bn")
    assert backend.session_lang == "bn"
    assert backend.push_frame(_loud()) == "partial"
    assert backend.replayed == FRAME


class _EouBackend(_FakeBackend):
    """দ্বিতীয় push-এ library eou সংকেত দেয় (energy-hangover ছাড়াই turn শেষ)।"""

    def consume_end_of_turn(self) -> bool:
        return self.pushed == 2


def test_processor_eou_signal_ends_turn_without_hangover():
    backend = _EouBackend()
    processor = VoiceTurnProcessor(
        _small_config(min_speech_frames=2, eot_hangover_frames=99),
        backend=backend,
        planner=lambda text: {"intent": "test-plan"},
    )
    events: list[dict] = []
    events.extend(processor.feed_frame(_loud()))
    assert [e for e in events if e["type"] == "turn"] == []  # hangover হয়নি
    events.extend(processor.feed_frame(_loud()))
    turns = [e for e in events if e["type"] == "turn"]
    assert len(turns) == 1  # eou-তেই turn শেষ
    assert turns[0]["status"] == "ok"


def test_segmenter_buffer_is_pcm16_array():
    seg = VoiceTurnSegmenter(_small_config())
    seg.push_frame(_loud())
    assert seg._buf.typecode == "h"  # list[int] নয় — C array('h')
    assert len(seg._buf) == FRAME
