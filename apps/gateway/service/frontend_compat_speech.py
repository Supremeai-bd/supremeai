"""Speech routes of the frontend-compat router: Edge TTS and STT cascade.

Split out of ``frontend_compat.py`` (P2 large-file split). The functions are
plain coroutines; ``frontend_compat`` registers them on its router at their
original position, so route order and paths are unchanged.

Dependencies are stdlib + FastAPI only; this module never imports
``frontend_compat`` (one-way, no cycle).
"""

from __future__ import annotations

import logging
import os

from fastapi import HTTPException, Request, Response

__all__ = ["_collect_gateway_stt_keys", "fe_transcribe", "fe_tts_edge"]


async def fe_tts_edge(request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    text = (body.get("text") or body.get("input") or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Missing 'text' field for speech synthesis.")

    voice = body.get("voice") or "en-US-AriaNeural"
    if any("\u0980" <= c <= "\u09ff" for c in text):
        voice = body.get("voice") or "bn-BD-PradeepNeural"

    try:
        import io

        import edge_tts

        communicate = edge_tts.Communicate(text, voice)
        mp3_buffer = io.BytesIO()
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio":
                mp3_buffer.write(chunk.get("data", b""))
        audio_bytes = mp3_buffer.getvalue()
        if not audio_bytes:
            raise HTTPException(status_code=502, detail="Edge TTS produced empty audio stream.")
        return Response(content=audio_bytes, media_type="audio/mpeg")
    except HTTPException:
        raise
    except Exception as exc:
        logging.getLogger("supremeai.gateway.compat").warning(f"TTS synthesis error: {exc}")
        # বাংলা মন্তব্য: আসল upstream কারণ উপরে লগে গেছে; body-তে ফিক্সড contract বার্তা (CWE-209, issue #1840)।
        raise HTTPException(status_code=503, detail="Voice synthesis service unavailable")


def _collect_gateway_stt_keys(prefixes: tuple[str, ...]) -> list[str]:
    # বাংলা মন্তব্য: পরিবেশ চলক ও পুল থেকে STT API কী সংগ্রহ করা হয়
    found: list[str] = []
    seen: set[str] = set()
    for prefix in prefixes:
        candidates = [os.getenv(prefix, ""), os.getenv(f"{prefix}S", "")]
        for idx in range(1, 11):
            candidates.append(os.getenv(f"{prefix}_{idx}", ""))
        for raw in candidates:
            for part in (raw or "").split(","):
                clean = part.strip().strip("'\"")
                if len(clean) >= 12 and clean not in seen:
                    seen.add(clean)
                    found.append(clean)
    return found


async def fe_transcribe(request: Request):
    # বাংলা মন্তব্য: ভয়েস মেসেজ ট্রান্সক্রিপশনের জন্য Groq Whisper -> OpenAI Whisper -> Gemini Flash ক্যাসকেড
    import base64
    import binascii

    import httpx

    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}

    raw_audio = str(body.get("audioData") or "").strip()
    if not raw_audio:
        if not (os.getenv("GROQ_API_KEY") or os.getenv("OPENAI_API_KEY")):
            raise HTTPException(
                status_code=503,
                detail="Speech-to-text service is unconfigured on this gateway. Set GROQ_API_KEY or OPENAI_API_KEY to enable Whisper transcription.",
            )
        raise HTTPException(status_code=400, detail="Missing 'audioData' field for speech transcription.")

    groq_keys = _collect_gateway_stt_keys(("GROQ_API_KEY",))
    openai_keys = _collect_gateway_stt_keys(("OPENAI_API_KEY",))
    gemini_keys = _collect_gateway_stt_keys(("GEMINI_API_KEY", "GOOGLE_API_KEY"))
    if not (groq_keys or openai_keys or gemini_keys):
        raise HTTPException(
            status_code=503,
            detail="Speech-to-text service is unconfigured on this gateway. Set GROQ_API_KEY, OPENAI_API_KEY, or GEMINI_API_KEY.",
        )

    if raw_audio.startswith("data:") and "," in raw_audio:
        raw_audio = raw_audio.split(",", 1)[1]
    clean_b64 = "".join(raw_audio.split())
    if len(clean_b64) > 16_000_000:
        raise HTTPException(status_code=413, detail="Audio payload exceeds 12 MB transcription limit.")
    try:
        audio_bytes = base64.b64decode(clean_b64, validate=False)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Invalid base64 audioData payload.") from exc
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Decoded audio payload is empty.")

    raw_mime = str(body.get("mimeType") or "audio/webm").split(";")[0].strip().lower()
    ext_map = {
        "audio/webm": "webm",
        "audio/mp4": "m4a",
        "audio/m4a": "m4a",
        "audio/x-m4a": "m4a",
        "audio/ogg": "ogg",
        "audio/mpeg": "mp3",
        "audio/mp3": "mp3",
        "audio/wav": "wav",
        "audio/flac": "flac",
    }
    ext = ext_map.get(raw_mime, "webm")
    clean_mime = "audio/mpeg" if raw_mime == "audio/mp3" else (raw_mime if raw_mime in ext_map else "audio/webm")
    iso_lang = str(body.get("language") or "").strip().lower().split("-")[0]

    last_err = "All configured STT providers failed."
    async with httpx.AsyncClient(timeout=28.0) as client:
        for provider_name, api_url, model_name, key_list in (
            ("groq", "https://api.groq.com/openai/v1/audio/transcriptions", "whisper-large-v3-turbo", groq_keys[:2]),
            ("openai", "https://api.openai.com/v1/audio/transcriptions", "whisper-1", openai_keys[:2]),
        ):
            for key in key_list:
                form_data: dict[str, str] = {"model": model_name, "response_format": "json"}
                if len(iso_lang) == 2 and iso_lang.isalpha():
                    form_data["language"] = iso_lang
                files = {"file": (f"voice.{ext}", audio_bytes, clean_mime)}
                try:
                    resp = await client.post(
                        api_url,
                        headers={"Authorization": f"Bearer {key}"},
                        data=form_data,
                        files=files,
                    )
                    if resp.status_code == 200:
                        text_out = str((resp.json() or {}).get("text") or "").strip()
                        if text_out:
                            return {"transcript": text_out, "model": model_name, "source": provider_name}
                    last_err = f"{provider_name} HTTP {resp.status_code}"
                except Exception as exc:
                    last_err = f"{provider_name}: {exc!s}"

        for gkey in gemini_keys[:2]:
            for gmodel in ("gemini-2.5-flash", "gemini-2.0-flash"):
                gurl = f"https://generativelanguage.googleapis.com/v1beta/models/{gmodel}:generateContent"
                payload = {
                    "contents": [
                        {
                            "role": "user",
                            "parts": [
                                {"inlineData": {"mimeType": clean_mime, "data": clean_b64}},
                                {
                                    "text": (
                                        "Transcribe the spoken words in this audio accurately verbatim in its original "
                                        "language (Bengali in বাংলা script, English in English). Output ONLY the transcript."
                                    )
                                },
                            ],
                        }
                    ],
                    "generationConfig": {"temperature": 0.1},
                }
                try:
                    resp = await client.post(
                        gurl,
                        headers={"Content-Type": "application/json", "x-goog-api-key": gkey},
                        json=payload,
                    )
                    if resp.status_code == 200:
                        cands = (resp.json() or {}).get("candidates") or []
                        parts = ((cands[0] if cands else {}).get("content") or {}).get("parts") or []
                        text_out = "".join(str(p.get("text") or "") for p in parts).strip()
                        if text_out:
                            return {"transcript": text_out, "model": gmodel, "source": "gemini"}
                    last_err = f"{gmodel} HTTP {resp.status_code}"
                except Exception as exc:
                    last_err = f"{gmodel}: {exc!s}"

    raise HTTPException(status_code=502, detail=f"Speech transcription failed ({last_err}).")
