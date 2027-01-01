"""Voice streaming turn processor — TinyASR + PersonaPlex ideas, no-regression lane.

বাংলা মন্তব্য: দুটো বাইরের কাজের ধারণা এখানে আমাদের শর্তে বাস্তবায়ন করা হলো —
(১) **TelegramMessenger/TinyASR** (Apache-2.0): INT4 Zipformer, ~30–38 MiB pack,
    streaming first-pass + full-context second-pass, Silero VAD + end-of-turn,
    tinylid confidence টেবিল, আর INTEGRATION.md-এর per-code version-resolve নিয়ম।
(২) **NVIDIA PersonaPlex** (full-duplex speech-to-speech): system prompt পুরো
    কথোপকথনে pin (attention sink) + বাকি context sliding window, text persona
    আর audio voice আলাদা channel, frame-wise turn-taking।

নিরাপত্তা চুক্তি (regression-free):
- Default backend হলো ``null`` — এই module import করলেই কোনো আচরণ বদলায় না;
  live websocket route (``api/routes/websocket_voice.py``) এই change-এ ছোঁয়া হয়নি।
- কোনো backend-ই বানানো transcript ফেরায় না: lib/model/key না থাকলে সৎ
  ``unavailable`` (issue #445 doctrine-এর সাথে সামঞ্জস্যপূর্ণ)।
- Planner হিসেবে বিদ্যমান deterministic ``router.build_route_plan``-ই ব্যবহৃত হয়
  (lazy import); text path-এর কোনো বদল নেই।
"""

from __future__ import annotations

import json
import logging
import math
import os
import wave
from array import array
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from io import BytesIO
from typing import Any, Protocol

logger = logging.getLogger(__name__)

DEFAULT_SAMPLE_RATE = 16000
FRAME_SECONDS_DEFAULT = 0.1
_DBFS_FLOOR = -120.0
# বাংলা মন্তব্য (plan 0.2): tinylid-এর জন্য প্রথম ~1s audio জমিয়ে detect করা হয়
# (upstream নির্দেশনা: "call it once a few seconds were spoken" — 1s হলো streaming-এর
# latency/accuracy আপস; কম হলে session শুরুর আগে নিশ্চিন্ত হওয়া যায়, বেশি হলে partial দেরি)।
TINYLID_DETECT_MIN_SECONDS = 1.0


# ---------------------------------------------------------------------------
# Frame energy (VAD input)
# ---------------------------------------------------------------------------

def frame_dbfs(samples: Sequence[int]) -> float:
    """PCM16 mono frame-এর RMS শক্তি dBFS-এ (শূন্য/খালি frame → floor)।"""
    if not samples:
        return _DBFS_FLOOR
    total = 0
    for value in samples:
        ivalue = int(value)
        total += ivalue * ivalue
    if total <= 0:
        return _DBFS_FLOOR
    rms = math.sqrt(total / len(samples))
    return max(_DBFS_FLOOR, 20.0 * math.log10(rms / 32768.0))


# ---------------------------------------------------------------------------
# TinyASR language-pack resolution (INTEGRATION.md version rule)
# ---------------------------------------------------------------------------

def normalize_lang_code(code: str) -> str:
    """ভাষা কোড normalize: ছোট হাতের, ``_`` → ``-`` (``sr_latn`` == ``sr-Latn``)।"""
    return str(code or "").strip().lower().replace("_", "-")


def resolve_model_entries(entries: Sequence[dict[str, Any]], lib_version: int) -> dict[str, dict[str, Any]]:
    """Per-code সর্বোচ্চ version (≤ lib_version) entry বেছে নেয়; tie-এ প্রথমটা।

    TinyASR INTEGRATION.md-এর নিয়মের হুবহু বাস্তবায়ন: নতুন version-এর entry
    পুরোপুরি উপেক্ষা করা হয় (app downgrade হলে পুরনো file-ই নিরাপদ)।
    """
    best: dict[str, dict[str, Any]] = {}
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        try:
            version = int(entry.get("version"))
        except (TypeError, ValueError):
            continue
        if version > lib_version:
            continue
        for code in entry.get("languages") or []:
            normalized = normalize_lang_code(str(code))
            if not normalized:
                continue
            current = best.get(normalized)
            if current is None or version > int(current.get("version")):
                best[normalized] = entry
    return best


def lid_min_probability(speech_seconds: float, *, final: bool = False) -> float:
    """tinylid confidence floor (web demo টেবিল): 1s→0.85, 2s→0.75, 5s+→0.6; শেষ বিচারে 0.4।"""
    if final:
        return 0.4
    if speech_seconds < 2.0:
        return 0.85
    if speech_seconds < 5.0:
        return 0.75
    return 0.6


def accept_lid(probability: float, speech_seconds: float, *, final: bool = False) -> bool:
    """শোনা speech-এর পরিমাণ অনুযায়ী LID সিদ্ধান্ত মানবো কি না।"""
    try:
        return float(probability) >= lid_min_probability(float(speech_seconds), final=final)
    except (TypeError, ValueError):
        return False


# ---------------------------------------------------------------------------
# TinyASR event stream → text
# ---------------------------------------------------------------------------

def _join_words(words: Any) -> str:
    out = ""
    for word in words or []:
        if not isinstance(word, dict):
            continue
        text = str(word.get("text") or "")
        if not text:
            continue
        if out and not word.get("join"):
            out += " "
        out += text
    return out


def events_to_text(raw: Any) -> str:
    """TinyASR session JSON events (commit/partial/replace) থেকে প্রদর্শনযোগ্য text।"""
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", errors="replace")
    if isinstance(raw, str):
        try:
            events = json.loads(raw)
        except json.JSONDecodeError:
            return ""
    else:
        events = raw
    if not isinstance(events, list):
        return ""
    final = ""
    provisional = ""
    for event in events:
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        if kind == "commit":
            piece = _join_words(event.get("words"))
            if piece:
                final = f"{final} {piece}".strip()
            provisional = ""
        elif kind == "replace":
            final = _join_words(event.get("words"))
            provisional = ""
        elif kind == "partial":
            provisional = _join_words(list(event.get("open") or []) + list(event.get("tail") or []))
    if provisional:
        return f"{final} {provisional}".strip()
    return final.strip()


def has_eou_event(raw: Any) -> bool:
    """TinyASR session events-এ library-র নিজের end-of-turn (`eou`) আছে কিনা।

    বাংলা মন্তব্য (plan 0.2): upstream session logic-এ Silero VAD + end-of-turn
    head থাকে — `{"type":"eou","at":3.1,"p":0.93}` মানে বক্তা থামার সিদ্ধান্ত
    library-ই নিয়েছে। শুধু energy-hangover-এর ওপর নির্ভর না করে processor
    এই সংকেতেও turn শেষ করতে পারে (consume_end_of_turn দেখুন)।
    """
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", errors="replace")
    if isinstance(raw, str):
        try:
            events = json.loads(raw)
        except json.JSONDecodeError:
            return False
    else:
        events = raw
    if not isinstance(events, list):
        return False
    return any(isinstance(e, dict) and e.get("type") == "eou" for e in events)


# ---------------------------------------------------------------------------
# PersonaPlex-style pinned context (system pin + sliding window)
# ---------------------------------------------------------------------------

class PinnedContextBuilder:
    """System/persona prompt pin করে রাখে; বাকি কথোপকথন sliding window-এ সরে।

    PersonaPlex-এর attention-sink ধারণা: pinned অংশ কখনো evict হয় না,
    window থেকে পুরনো turn বাদ যায়। Voice identity (audio persona) text
    persona থেকে আলাদা channel হিসেবে শুধু metadata-তে থাকে।
    """

    def __init__(
        self,
        system_prompt: str = "",
        *,
        persona_voice: str = "",
        pinned_max_chars: int = 4096,
        window_max_chars: int = 8192,
    ) -> None:
        self._system = str(system_prompt or "")[:pinned_max_chars]
        self._pinned_truncated = len(str(system_prompt or "")) > pinned_max_chars
        self._persona_voice = str(persona_voice or "")
        self._window_max_chars = max(0, int(window_max_chars))

    def build(self, turns: Sequence[dict[str, Any]]) -> tuple[list[dict[str, str]], dict[str, Any]]:
        messages: list[dict[str, str]] = []
        if self._system:
            messages.append({"role": "system", "content": self._system})
        valid = [
            {"role": str(t.get("role")), "content": str(t.get("content"))}
            for t in (turns or [])
            if isinstance(t, dict) and t.get("role") and t.get("content")
        ]
        kept_rev: list[dict[str, str]] = []
        budget = self._window_max_chars
        for turn in reversed(valid):
            cost = len(turn["content"])
            if cost > budget:
                break
            kept_rev.append(turn)
            budget -= cost
        kept = list(reversed(kept_rev))
        messages.extend(kept)
        meta = {
            "pinned_chars": len(self._system),
            "pinned_truncated": self._pinned_truncated,
            "voice": self._persona_voice,
            "window_turns": len(kept),
            "evicted_turns": len(valid) - len(kept),
        }
        return messages, meta


# ---------------------------------------------------------------------------
# Turn segmentation (VAD + end-of-turn, frame-based)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TurnSegment:
    samples: tuple[int, ...]
    speech_frames: int
    total_frames: int
    forced_split: bool = False


@dataclass(frozen=True)
class VoiceStreamConfig:
    backend_name: str = "null"  # null | tinyasr | voice_service
    sample_rate: int = DEFAULT_SAMPLE_RATE
    frame_seconds: float = FRAME_SECONDS_DEFAULT
    vad_threshold_dbfs: float = -45.0
    eot_hangover_frames: int = 8  # ~0.8s নীরবতা → turn শেষ
    min_speech_frames: int = 3
    max_turn_frames: int = 600  # 60s cap
    pinned_max_chars: int = 4096
    window_max_chars: int = 8192
    language_hints: tuple[str, ...] = ("bn", "en")
    tinyasr_lib: str = ""
    tinyasr_model: str = ""
    tinyasr_vad: str = ""
    tinylid_model: str = ""  # tinylid.bin পথ — না থাকলে hint-language fallback (plan 0.2)

    @property
    def frame_len(self) -> int:
        return max(1, int(round(self.sample_rate * self.frame_seconds)))

    @classmethod
    def from_env(cls, env: Any = None) -> VoiceStreamConfig:
        source = os.environ if env is None else env
        hints = tuple(
            h.strip() for h in str(source.get("SUPREMEAI_BRAIN_VOICE_LANG_HINTS") or "bn,en").split(",") if h.strip()
        ) or ("bn", "en")
        return cls(
            backend_name=(str(source.get("SUPREMEAI_BRAIN_ASR_BACKEND") or "null").strip().lower() or "null"),
            language_hints=hints,
            tinyasr_lib=str(source.get("SUPREMEAI_BRAIN_TINYASR_LIB") or ""),
            tinyasr_model=str(source.get("SUPREMEAI_BRAIN_TINYASR_MODEL") or ""),
            tinyasr_vad=str(source.get("SUPREMEAI_BRAIN_TINYASR_VAD") or ""),
            tinylid_model=str(source.get("SUPREMEAI_BRAIN_TINYLID_MODEL") or ""),
        )


class VoiceTurnSegmenter:
    """Energy-VAD frame machine: speech শুরু → hangover নীরবতা পেরুলে turn emit।"""

    def __init__(self, config: VoiceStreamConfig) -> None:
        self._cfg = config
        # বাংলা মন্তব্য (plan 0.2): PCM16 accumulate করতে array('h') — 60s turn-এ
        # list[int]-এর Python-int অবজেক্টগুলোর (প্রতি sample ~28B) বদলে C buffer।
        self._buf: array[int] = array("h")
        self._speech = 0
        self._frames = 0
        self._silence_run = 0
        self._in_turn = False

    @property
    def in_turn(self) -> bool:
        return self._in_turn

    def _reset(self) -> None:
        self._buf = array("h")
        self._speech = 0
        self._frames = 0
        self._silence_run = 0
        self._in_turn = False

    def _emit(self, *, forced: bool) -> TurnSegment:
        segment = TurnSegment(
            samples=tuple(self._buf),
            speech_frames=self._speech,
            total_frames=self._frames,
            forced_split=forced,
        )
        self._reset()
        return segment

    def push_frame(self, samples: Sequence[int]) -> TurnSegment | None:
        is_speech = frame_dbfs(samples) >= self._cfg.vad_threshold_dbfs
        if not self._in_turn:
            if not is_speech:
                return None
            self._in_turn = True
            self._buf = array("h", samples)
            self._speech = 1
            self._frames = 1
            self._silence_run = 0
            return None
        self._buf.extend(int(s) for s in samples)
        self._frames += 1
        if is_speech:
            self._speech += 1
            self._silence_run = 0
        else:
            self._silence_run += 1
        if self._frames >= self._cfg.max_turn_frames:
            return self._emit(forced=True)
        if self._speech >= self._cfg.min_speech_frames and self._silence_run >= self._cfg.eot_hangover_frames:
            return self._emit(forced=False)
        return None

    def flush(self) -> TurnSegment | None:
        if self._in_turn and self._speech >= self._cfg.min_speech_frames:
            return self._emit(forced=False)
        self._reset()
        return None


# ---------------------------------------------------------------------------
# ASR backends
# ---------------------------------------------------------------------------

class StreamingASRBackend(Protocol):
    def available(self) -> bool: ...
    def begin_turn(self, language: str) -> None: ...
    def push_frame(self, pcm16: Sequence[int]) -> str: ...
    def finish_turn(self) -> dict[str, Any]: ...


def _unavailable(reason: str) -> dict[str, Any]:
    return {"status": "unavailable", "reason": reason, "transcript": ""}


class NullASRBackend:
    """Default: কোনো ASR নেই — সৎ unavailable (কখনো বানানো transcript নয়)।"""

    def available(self) -> bool:
        return False

    def begin_turn(self, language: str) -> None:
        return None

    def push_frame(self, pcm16: Sequence[int]) -> str:
        return ""

    def finish_turn(self) -> dict[str, Any]:
        return _unavailable("ASR_NOT_CONFIGURED")


def _tinylid_detect_with_lib(
    lib: Any, ctypes: Any, model: Any, audio_f32: array[float], candidates: str
) -> str | None:
    """`tinylid_detect` এর ctypes wrapper (plan 0.2) — fake lib দিয়েও testable।

    Signature (upstream tinylid.h):
    `int32_t tinylid_detect(m, audio, n, candidates, lang_out, lang_len, p_out)`
    — return 1 = ভাষা পাওয়া গেছে (lang_out-এ code), 0 = speech নেই, -1 = error।
    কোনো ব্যর্থতাই exception নয়: None মানে caller hint-language-এ fallback করে।
    """
    try:
        lib.tinylid_detect.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_float),
            ctypes.c_size_t,
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_float),
        ]
        lib.tinylid_detect.restype = ctypes.c_int
        lang_out = ctypes.create_string_buffer(32)
        p_out = ctypes.c_float(0.0)
        buffer = (ctypes.c_float * len(audio_f32)).from_buffer(audio_f32)
        rc = lib.tinylid_detect(
            model,
            buffer,
            len(audio_f32),
            candidates.encode("utf-8"),
            lang_out,
            32,
            ctypes.byref(p_out),
        )
        if rc != 1:
            return None
        lang = lang_out.value.decode("utf-8", errors="replace").strip()
        return lang or None
    except Exception:  # noqa: BLE001 - detect ব্যর্থতা = hint fallback, crash নয়
        return None


class TinyASRBackend:
    """TinyASR C-API ctypes bridge (lazy, env-gated)।

    lib/model/vad path না থাকলে বা load ব্যর্থ হলে সবসময় honest unavailable —
    কোনো অবস্থাতেই বানানো text নয়। Streaming calls (`tinyasr_session_push`)
    blocking, তাই caller (websocket route) এটি background thread-এ চালাবে।

    বাংলা মন্তব্য (plan 0.2, .so নির্দেশনা): upstream `Cargo.toml`-এর crate-type
    `["rlib", "staticlib"]` — default build `libtinyasr.a` দেয়, `CDLL` তা লোড
    করতে পারে না। `SUPREMEAI_BRAIN_TINYASR_LIB`-এর জন্য shared library বানান:
    upstream-এর `web/wasm` crate-টি native target-এ build করলে cdylib পাওয়া
    যায় (অথবা crate-type-এ `"cdylib"` যোগ করে `cargo build --release`)।
    `.a` ফাইল দিলে load ব্যর্থ হয়ে সৎ unavailable আসবে — crash নয়।
    """

    def __init__(
        self,
        *,
        lib_path: str = "",
        model_path: str = "",
        vad_path: str = "",
        threads: int = 4,
        tinylid_path: str = "",
        language_hints: Sequence[str] = ("bn", "en"),
        sample_rate: int = DEFAULT_SAMPLE_RATE,
    ) -> None:
        self._lib_path = str(lib_path or "")
        self._model_path = str(model_path or "")
        self._vad_path = str(vad_path or "")
        self._threads = max(1, int(threads))
        self._tinylid_path = str(tinylid_path or "")
        self._language_hints = tuple(str(h).strip() for h in language_hints if str(h).strip())
        self._sample_rate = max(8000, int(sample_rate))
        self._lib: Any = None
        self._ctypes: Any = None
        self._models: Any = None
        self._session: Any = None
        self._tinylid: Any = None
        self._tinylid_error = ""
        self._language = ""
        self._load_error = ""
        # বাংলা মন্তব্য (plan 0.2): tinylid থাকলে session শুরুর আগে প্রথম ~1s
        # audio এখানে জমে; detect-এর পর replay হয়ে আসল session-এ যায়।
        self._pending: array[int] | None = None
        self._eou_seen = False

    def _ensure_lib(self) -> bool:
        if self._lib is not None:
            return True
        if self._load_error:
            return False
        if not (self._lib_path and self._model_path):
            self._load_error = "TINYASR_NOT_CONFIGURED"
            return False
        try:
            import ctypes

            lib = ctypes.CDLL(self._lib_path)
            lib.tinyasr_version.restype = ctypes.c_int
            lib.tinyasr_load_file.restype = ctypes.c_void_p
            lib.tinyasr_load_file.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_size_t]
            err = ctypes.create_string_buffer(512)
            vad_arg = self._vad_path.encode("utf-8") if self._vad_path else None
            models = lib.tinyasr_load_file(self._model_path.encode("utf-8"), vad_arg, err, 512)
            if not models:
                self._load_error = err.value.decode("utf-8", errors="replace") or "tinyasr_load_file failed"
                return False
            if hasattr(lib, "tinyasr_set_threads"):
                try:
                    lib.tinyasr_set_threads.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
                    lib.tinyasr_set_threads.restype = None
                    lib.tinyasr_set_threads(models, self._threads)
                except (AttributeError, ctypes.ArgumentError, OSError):
                    logger.debug("tinyasr_set_threads failed; using library default", exc_info=True)
            self._ctypes = ctypes
            self._lib = lib
            self._models = models
            self._load_tinylid(lib, ctypes)
            return True
        except Exception as exc:  # noqa: BLE001 — honest unavailable, কখনো crash নয়
            self._load_error = f"{type(exc).__name__}: {exc}"
            return False

    def _load_tinylid(self, lib: Any, ctypes: Any) -> None:
        """tinylid.bin load — ব্যর্থ হলে অ-fatal: hint-language পথেই session চলবে।

        বাংলা মন্তব্য (plan 0.2): tinylid upstream-এ আলাদা মডেল ফাইল
        (`tinylid_load(bytes, len)`), একই static library-তে। Silero VAD থাকলে
        `tinylid_set_vad`-এ bytes দিয়ে detect-এর নির্ভুলতা বাড়ে (header সুপারিশ)।
        """
        if not self._tinylid_path:
            return
        try:
            with open(self._tinylid_path, "rb") as fh:
                data = fh.read()
            lib.tinylid_load.argtypes = [ctypes.c_char_p, ctypes.c_size_t]
            lib.tinylid_load.restype = ctypes.c_void_p
            model = lib.tinylid_load(data, len(data))
            if not model:
                self._tinylid_error = "tinylid_load failed"
                return
            lib.tinylid_set_threads.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            lib.tinylid_set_threads.restype = None
            lib.tinylid_set_threads(model, self._threads)
            if self._vad_path:
                try:
                    with open(self._vad_path, "rb") as fh:
                        vad_bytes = fh.read()
                    lib.tinylid_set_vad.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t]
                    lib.tinylid_set_vad.restype = ctypes.c_int
                    lib.tinylid_set_vad(model, vad_bytes, len(vad_bytes))
                except Exception:  # noqa: BLE001 - VAD ছাড়াও detect চলে (raw audio)
                    logger.debug("tinylid_set_vad unavailable; detect on raw audio", exc_info=True)
            self._tinylid = model
        except Exception as exc:  # noqa: BLE001 - tinylid অ-fatal, hint fallback যথেষ্ট
            self._tinylid_error = f"{type(exc).__name__}: {exc}"
            self._tinylid = None

    def _detect_language(self, pending: array[int]) -> str | None:
        if self._tinylid is None or self._lib is None or self._ctypes is None:
            return None
        audio = array("f", (float(s) / 32768.0 for s in pending))
        candidates = ",".join(self._language_hints)
        return _tinylid_detect_with_lib(
            self._lib, self._ctypes, self._tinylid, audio, candidates
        )

    def available(self) -> bool:
        return self._ensure_lib()

    def begin_turn(self, language: str) -> None:
        self._language = str(language or "")
        self._session = None
        self._pending = None
        self._eou_seen = False
        if not self._ensure_lib():
            return
        if self._tinylid is not None and self._language_hints:
            # বাংলা মন্তব্য (plan 0.2): upstream নিয়ম "one language per recognition"
            # আর tinylid-ই ভাষা বেছে নেয় — session এখনই নয়, প্রথম ~1s জমিয়ে
            # detect করে তারপর session (push_frame-এ _start_session_from_pending)।
            self._pending = array("h")
            return
        self._new_session(self._language)

    def _new_session(self, language: str) -> bool:
        ctypes = self._ctypes
        try:
            self._lib.tinyasr_session_new.restype = ctypes.c_void_p
            self._lib.tinyasr_session_new.argtypes = [
                ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_int,
                ctypes.c_char_p, ctypes.c_size_t,
            ]
            err = ctypes.create_string_buffer(512)
            session = self._lib.tinyasr_session_new(
                self._models, language.encode("utf-8"), None, 0, 0, err, 512
            )
            self._session = session or None
            if not session:
                self._load_error = err.value.decode("utf-8", errors="replace") or "tinyasr_session_new failed"
                return False
            return True
        except Exception:  # noqa: BLE001
            self._session = None
            return False

    def push_frame(self, pcm16: Sequence[int]) -> str:
        if self._pending is not None:
            self._pending.extend(int(s) for s in pcm16)
            if len(self._pending) < int(self._sample_rate * TINYLID_DETECT_MIN_SECONDS):
                return ""
            return self._start_session_from_pending()
        return self._push_raw(pcm16)

    def _start_session_from_pending(self) -> str:
        """জমানো audio-তে tinylid detect → session → buffered audio replay।"""
        pending = self._pending
        self._pending = None
        detected = self._detect_language(pending) if pending is not None else None
        fallback = self._language_hints[0] if self._language_hints else "bn"
        self._language = detected or self._language or fallback
        if not self._new_session(self._language):
            return ""
        if pending is not None and len(pending):
            return self._push_raw(pending)
        return ""

    def _push_raw(self, pcm16: Sequence[int]) -> str:
        if self._session is None or self._lib is None:
            return ""
        ctypes = self._ctypes
        try:
            self._lib.tinyasr_session_push.restype = ctypes.c_char_p
            self._lib.tinyasr_session_push.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_float), ctypes.c_size_t]
            # বাংলা মন্তব্য (plan 0.2): Python float list → ctypes var-array unpack-এর
            # বদলে C array('f') buffer — 60s turn-এ লাখো float অবজেক্ট নয়।
            fbuf = array("f", (float(s) / 32768.0 for s in pcm16))
            buffer = (ctypes.c_float * len(fbuf)).from_buffer(fbuf)
            raw = self._lib.tinyasr_session_push(self._session, buffer, len(fbuf))
            if raw and has_eou_event(raw):
                self._eou_seen = True
            return events_to_text(raw) if raw else ""
        except Exception:  # noqa: BLE001
            return ""

    def consume_end_of_turn(self) -> bool:
        """Library-র eou সংকেত একবার পড়ে flag reset করে (processor ব্যবহার করে)।"""
        seen = self._eou_seen
        self._eou_seen = False
        return seen

    def finish_turn(self) -> dict[str, Any]:
        if not self._ensure_lib():
            return _unavailable(self._load_error or "TINYASR_UNAVAILABLE")
        if self._pending is not None:
            # বাংলা মন্তব্য: ছোট turn (<1s) — detect force করে (hint fallback-সহ)
            # session বানিয়ে buffered audio push, তারপর নিচের finish স্বাভাবিক।
            self._start_session_from_pending()
        text = ""
        ctypes = self._ctypes
        try:
            if self._session is not None:
                self._lib.tinyasr_session_finish.restype = ctypes.c_char_p
                self._lib.tinyasr_session_finish.argtypes = [ctypes.c_void_p]
                raw = self._lib.tinyasr_session_finish(self._session)
                text = events_to_text(raw) if raw else ""
                if hasattr(self._lib, "tinyasr_session_free"):
                    self._lib.tinyasr_session_free(self._session)
                self._session = None
        except Exception:  # noqa: BLE001
            text = ""
            self._session = None
        if text:
            return {"status": "ok", "transcript": text, "language": self._language}
        return _unavailable("TINYASR_NO_SPEECH_OR_ERROR")


def _pcm16_to_wav(samples: Sequence[int], sample_rate: int) -> bytes:
    buffer = BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(int(sample_rate))
        frames = bytearray()
        for value in samples:
            clamped = max(-32768, min(32767, int(value)))
            frames += int(clamped).to_bytes(2, "little", signed=True)
        wav.writeframes(bytes(frames))
    return buffer.getvalue()


class VoiceServiceBackend:
    """বিদ্যমান batch cascade (``VoiceService.speech_to_text``) adapter — partial নেই।

    Caller async service-কে sync callable হিসেবে inject করে (যেমন
    ``lambda wav: asyncio.run(voice.speech_to_text(wav))`` — websocket route-এর
    দায়িত্ব, এই module-এ নয়)। Callable না দিলে সৎ unavailable।
    """

    def __init__(self, transcribe_sync: Callable[[bytes], Any] | None = None, *, sample_rate: int = DEFAULT_SAMPLE_RATE) -> None:
        self._transcribe = transcribe_sync
        self._sample_rate = int(sample_rate)
        self._buf: list[int] = []
        self._language = ""

    def available(self) -> bool:
        return callable(self._transcribe)

    def begin_turn(self, language: str) -> None:
        self._language = str(language or "")
        self._buf = []

    def push_frame(self, pcm16: Sequence[int]) -> str:
        self._buf.extend(int(s) for s in pcm16)
        return ""

    def finish_turn(self) -> dict[str, Any]:
        if not callable(self._transcribe):
            return _unavailable("ASR_NOT_CONFIGURED")
        try:
            result = self._transcribe(_pcm16_to_wav(self._buf, self._sample_rate))
        except Exception as exc:  # noqa: BLE001
            return _unavailable(f"STT_ERROR: {type(exc).__name__}")
        finally:
            self._buf = []
        if isinstance(result, dict):
            transcript = str(result.get("transcript") or "").strip()
            if transcript:
                return {"status": "ok", "transcript": transcript, "language": self._language}
            reason = str(result.get("reason") or result.get("error") or result.get("status") or "STT_UNAVAILABLE")
            return _unavailable(reason)
        if isinstance(result, str) and result.strip():
            return {"status": "ok", "transcript": result.strip(), "language": self._language}
        return _unavailable("STT_UNAVAILABLE")


# ---------------------------------------------------------------------------
# Processor
# ---------------------------------------------------------------------------

class VoiceTurnProcessor:
    """Frames → (partial events) → turn segments → transcript → planner।

    Planner default হলো বিদ্যমান deterministic ``build_route_plan`` (lazy import);
    test/route চাইলে যেকোনো callable inject করা যায়। Text path-এ কোনো বদল নেই —
    এটি শুধু voice frame থেকে একই text-in পথে খাওয়ায়।
    """

    def __init__(
        self,
        config: VoiceStreamConfig | None = None,
        *,
        backend: StreamingASRBackend | None = None,
        planner: Callable[[str], Any] | None = None,
        context_builder: PinnedContextBuilder | None = None,
    ) -> None:
        self._cfg = config or VoiceStreamConfig()
        self._backend: StreamingASRBackend = backend or NullASRBackend()
        self._planner = planner
        self._context_builder = context_builder
        self._segmenter = VoiceTurnSegmenter(self._cfg)
        self._turn_open = False
        self._turns: list[dict[str, str]] = []
        self._language = self._cfg.language_hints[0] if self._cfg.language_hints else "bn"

    @property
    def config(self) -> VoiceStreamConfig:
        return self._cfg

    @property
    def backend(self) -> StreamingASRBackend:
        return self._backend

    def _default_planner(self, text: str) -> Any:
        try:
            from .router import build_route_plan
        except ImportError:  # direct-script layout (golden_eval-এর প্যাটার্ন)
            from router import build_route_plan  # type: ignore[no-redef]
        return build_route_plan(text)

    def _plan(self, transcript: str) -> Any:
        if self._planner is not None:
            return self._planner(transcript)
        return self._default_planner(transcript)

    def _turn_event(self, finish: dict[str, Any]) -> dict[str, Any]:
        transcript = str(finish.get("transcript") or "").strip()
        if finish.get("status") == "ok" and transcript:
            event: dict[str, Any] = {
                "type": "turn",
                "status": "ok",
                "transcript": transcript,
                "language": str(finish.get("language") or self._language),
                "plan": None,
            }
            try:
                event["plan"] = self._plan(transcript)
            except Exception as exc:  # noqa: BLE001 — stream মারা যাবে না, সত্যটা event-এই
                event["plan_error"] = f"{type(exc).__name__}: {exc}"
            self._turns.append({"role": "user", "content": transcript})
            plan = event.get("plan")
            if isinstance(plan, dict):
                label = str(plan.get("intent") or plan.get("classification") or "planned")
                self._turns.append({"role": "assistant", "content": f"plan:{label}"})
            if self._context_builder is not None:
                messages, meta = self._context_builder.build(self._turns)
                event["context"] = messages
                event["context_meta"] = meta
            return event
        return {
            "type": "turn",
            "status": "unavailable",
            "reason": str(finish.get("reason") or "ASR_UNAVAILABLE"),
            "transcript": "",
            "plan": None,
        }

    def _consume_frame(self, segmenter: VoiceTurnSegmenter, samples: Sequence[int], events: list[dict[str, Any]]) -> None:
        segment = segmenter.push_frame(samples)
        if segmenter.in_turn or segment is not None:
            if not self._turn_open:
                self._backend.begin_turn(self._language)
                self._turn_open = True
            partial = self._backend.push_frame(samples)
            if partial:
                events.append({"type": "partial", "text": partial})
            # বাংলা মন্তব্য (plan 0.2): library-র নিজের end-of-turn (eou) এলে
            # energy-hangover-এর অপেক্ষা না করে turn শেষ করো। duck-typed —
            # অন্য backend-গুলোতে এই method নেই, আচরণ অপরিবর্তিত।
            consume_eou = getattr(self._backend, "consume_end_of_turn", None)
            if segment is None and callable(consume_eou) and consume_eou() and segmenter.in_turn:
                segment = segmenter.flush()
        if segment is not None:
            finish = self._backend.finish_turn()
            self._turn_open = False
            events.append(self._turn_event(finish))

    def feed_frame(self, samples: Sequence[int]) -> list[dict[str, Any]]:
        """একটি frame (PCM16 mono) খাওয়ান; উৎপন্ন events (partial/turn) ফেরত।"""
        events: list[dict[str, Any]] = []
        self._consume_frame(self._segmenter, samples, events)
        return events

    def flush(self) -> list[dict[str, Any]]:
        """বাকি buffer-এ turn থাকলে শেষ করুন (min-speech না হলে নীরবে বাতিল)।"""
        events: list[dict[str, Any]] = []
        segment = self._segmenter.flush()
        if segment is not None:
            if not self._turn_open:
                self._backend.begin_turn(self._language)
                self._turn_open = True
            finish = self._backend.finish_turn()
            self._turn_open = False
            events.append(self._turn_event(finish))
        elif self._turn_open:
            self._backend.finish_turn()
            self._turn_open = False
        return events

    def process_pcm(self, samples: Sequence[int]) -> list[dict[str, Any]]:
        """One-shot: পুরো PCM16 buffer frame-এ ভাগ করে process + flush।"""
        events: list[dict[str, Any]] = []
        segmenter = VoiceTurnSegmenter(self._cfg)
        frame_len = self._cfg.frame_len
        data = list(samples)
        for start in range(0, len(data), frame_len):
            self._consume_frame(segmenter, data[start:start + frame_len], events)
        tail = segmenter.flush()
        if tail is not None:
            if not self._turn_open:
                self._backend.begin_turn(self._language)
                self._turn_open = True
            finish = self._backend.finish_turn()
            self._turn_open = False
            events.append(self._turn_event(finish))
        elif self._turn_open:
            self._backend.finish_turn()
            self._turn_open = False
        return events


def build_processor_from_env(
    *,
    planner: Callable[[str], Any] | None = None,
    context_builder: PinnedContextBuilder | None = None,
    transcribe_sync: Callable[[bytes], Any] | None = None,
    env: Any = None,
) -> VoiceTurnProcessor:
    """Env থেকে processor বানান (default backend=null → কোনো আচরণ বদল নেই)।"""
    config = VoiceStreamConfig.from_env(env)
    if config.backend_name == "tinyasr":
        backend: StreamingASRBackend = TinyASRBackend(
            lib_path=config.tinyasr_lib,
            model_path=config.tinyasr_model,
            vad_path=config.tinyasr_vad,
            tinylid_path=config.tinylid_model,
            language_hints=config.language_hints,
            sample_rate=config.sample_rate,
        )
    elif config.backend_name == "voice_service":
        backend = VoiceServiceBackend(transcribe_sync=transcribe_sync, sample_rate=config.sample_rate)
    else:
        backend = NullASRBackend()
    return VoiceTurnProcessor(config, backend=backend, planner=planner, context_builder=context_builder)
