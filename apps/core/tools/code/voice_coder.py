import os
import sys
import tempfile
from array import array
from typing import Any

from core.monitoring.logging_config import logger
from core.security.upload_validator import validate_upload
from fastapi import APIRouter, File, UploadFile, WebSocket, WebSocketDisconnect

router = APIRouter(prefix="/voice", tags=["voice-coder"])


class VoiceCoder:
    def __init__(self, stt_engine: str = "whisper", tts_engine: str = "auto"):
        # Plan 0.5 (dead-voice cleanup): VoiceInterface (tools/media/voice.py,
        # Coqui/gTTS/Google-TTS scraper chain) is deleted. STT/TTS now route
        # through the canonical MultilingualTTS engine (ElevenLabs → edge-tts
        # → gTTS file lane; Whisper STT lives in voice_stream/brain).
        from tools.media.multilingual_tts import MultilingualTTS

        self.tts = MultilingualTTS()
        self.stt_engine = stt_engine
        self.tts_engine = tts_engine
        logger.info(f"Initialized VoiceCoder with STT: {stt_engine}, TTS: {tts_engine}")

    async def _transcribe(self, audio_filepath: str) -> str:
        """STT via the streaming brain voice stack; empty string on failure.

        voice_stream backends are frame-based (PCM16 in, transcript out) and
        honestly report unavailable when no tinyasr lib/model is configured,
        so file transcription reads the WAV and runs the processor's
        one-shot ``process_pcm`` lane, joining turn transcripts. An
        unavailable backend yields no turn events -> "" (caller returns the
        honest error dict).
        """
        try:
            import wave

            from core.services.brain.voice_stream import build_processor_from_env

            processor = build_processor_from_env()
            with wave.open(audio_filepath, "rb") as wav:
                frames = wav.readframes(wav.getnframes())
                width = wav.getsampwidth()
                channels = wav.getnchannels()
            if width != 2 or channels != 1:
                logger.warning(
                    "VoiceCoder STT needs mono 16-bit WAV (got width=%s channels=%s)",
                    width,
                    channels,
                )
                return ""
            pcm = array("h")
            pcm.frombytes(frames)
            if sys.byteorder != "little":
                pcm.byteswap()
            events = processor.process_pcm(pcm)
            parts = [
                str(e.get("transcript", "")).strip()
                for e in events
                if isinstance(e, dict) and e.get("type") == "turn" and e.get("transcript")
            ]
            return " ".join(p for p in parts if p)
        except Exception:
            logger.debug("VoiceCoder transcription failed", exc_info=True)
            return ""

    async def process_voice_command(self, audio_filepath: str) -> dict[str, Any]:
        logger.info(f"Processing voice command from {audio_filepath}")
        try:
            transcript = await self._transcribe(audio_filepath)
            if not transcript:
                return {"status": "error", "error": "Transcription failed or empty."}
            logger.info(f"Transcribed: '{transcript}'")

            action, code = await self._classify_and_execute(transcript)

            feedback_text = f"Done. {action}."
            try:
                tts_result = await self.tts.synthesize(text=feedback_text)
                audio_feedback = tts_result.get("audio_url") if isinstance(tts_result, dict) else None
            except Exception:
                logger.debug("VoiceCoder TTS feedback failed", exc_info=True)
                audio_feedback = None

            return {
                "status": "success",
                "transcript": transcript,
                "action": action,
                "code": code,
                "feedback_audio": audio_feedback,
            }
        except Exception as e:
            logger.error(f"Voice coding failed: {e!s}")
            # বাংলা (CodeQL stack-trace-exposure): response-এ শ্রেণি-নাম; বিস্তারিত logger-এ।
            return {"status": "error", "error": type(e).__name__}

    async def _classify_and_execute(self, transcript: str):
        """Classify intent and generate code or explain."""
        lower = transcript.lower()

        if any(w in lower for w in ["generate", "write", "create", "build", "make"]):
            code = await self._generate_code_from_instruction(transcript)
            return "generate_code", code
        elif any(w in lower for w in ["explain", "what is", "how does"]):
            explanation = await self._explain(transcript)
            return "explanation", explanation
        elif any(w in lower for w in ["fix", "debug", "error"]):
            code = await self._generate_code_from_instruction(f"Fix the following: {transcript}")
            return "fix_code", code
        else:
            code = await self._generate_code_from_instruction(transcript)
            return "generate_code", code

    async def _generate_code_from_instruction(self, instruction: str) -> str:
        try:
            from brain.model_router import ModelRouter

            router = ModelRouter()
            prompt = (
                "You are an expert developer. Generate clean, production-ready code for the "
                "following request. Return only the code, no explanations.\n\n"
                f"Request: {instruction}"
            )
            result = await router.async_route_and_generate(
                prompt, task_type="coding", max_cost=0.03
            )
            text = result.get("text", "") if isinstance(result, dict) else ""
            if not text:
                return f"# Could not generate code for: {instruction}\n"
            return text
        except Exception as e:
            logger.error(f"Code generation failed: {e}")
            return f"# Error generating code: {e}\n"

    async def _explain(self, question: str) -> str:
        try:
            from brain.model_router import ModelRouter

            router = ModelRouter()
            result = await router.async_route_and_generate(
                question, task_type="general", max_cost=0.01
            )
            return result.get("text", "") if isinstance(result, dict) else ""
        except Exception as e:
            return f"Could not explain: {e}"


voice_coder = VoiceCoder()


@router.post("/process-audio")
async def process_audio(file: UploadFile = File(...)):
    """Upload an audio file and get code generated from it."""
    await validate_upload(file)
    try:
        suffix = os.path.splitext(file.filename or "audio.wav")[1] or ".wav"
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp.write(await file.read())
            tmp_path = tmp.name

        result = await voice_coder.process_voice_command(tmp_path)
        os.unlink(tmp_path)
        return result
    except Exception as e:
        logger.error(f"Audio processing failed: {e}")
        # বাংলা (CodeQL stack-trace-exposure): response-এ শ্রেণি-নাম; বিস্তারিত logger.error-এ।
        return {"status": "error", "error": type(e).__name__}


@router.websocket("/ws")
async def voice_ws(websocket: WebSocket):
    """Short-lived WebSocket for single-shot voice coding (trigger-based).

    বাংলা মন্তব্য: ফ্রি-টায়ার কস্ট অপ্টিমাইজেশনের জন্য কানেকশনটি শুধুমাত্র
    একটি অডিও চাংক প্রসেস করার পর বন্ধ হয় এবং আউটবাউন্ড স্ট্রিমিংয়ের জন্য
    SSE (/api/task/stream) ব্যবহার করা হবে।
    """
    await websocket.accept()
    logger.info("Voice coder WebSocket connected (short-lived)")
    try:
        data = await websocket.receive_bytes()
        with tempfile.NamedTemporaryFile(delete=False, suffix=".wav") as tmp:
            tmp.write(data)
            tmp_path = tmp.name
        result = await voice_coder.process_voice_command(tmp_path)
        os.unlink(tmp_path)
        await websocket.send_json(result)
    except WebSocketDisconnect:
        logger.info("Voice coder WebSocket disconnected before response")
    except Exception as e:
        logger.error(f"Voice WebSocket error: {e}")
        await websocket.close()
    finally:
        await websocket.close()
        logger.info("Voice coder WebSocket closed (short-lived)")
