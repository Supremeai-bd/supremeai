# Plan 1.5 — Bangla TTS decision record (spike protocol + interim state)

Status: **spike defined, evaluation pending** — no candidate has been run or
listened to yet in this environment, so no RTF/naturalness numbers are claimed
here. Shipping a "winner" without that evidence would fabricate results; this
document pins the protocol and the interim production lane instead.

## Interim production lane (unchanged)

Bangla TTS today is served behind the `/api/tts` contract by:

- gateway `fe_tts_edge` (`apps/gateway/service/compat/workspace.py` —
  `POST /api/tts`, `POST /api/tts/edge`), and
- core `MultilingualTTS` (`apps/core/tools/media/multilingual_tts.py` —
  ElevenLabs → edge-tts → gTTS chain), now also the single engine behind
  `/api/tts/generate` after the plan-0.5 cleanup.

**ToS risk (recorded per plan):** edge-tts speaks to Microsoft's consumer
TTS endpoint. Keeping it as a fallback is acceptable for a free product
class, but it is not a contractually guaranteed production dependency —
the spike below exists to replace it with a self-hostable model. gTTS has
the same class of risk. ElevenLabs is the only contractually clean lane
when a key is configured.

## Candidates to evaluate (20-sentence Bengali set)

| Candidate | License (verify at spike time) | Notes |
|---|---|---|
| facebook/mms-tts-ben (VITS) | MIT (MMS model license) | Bengali in MMS language set; small CPU footprint expected |
| Piper bn voice | MIT (engine) | Voice quality varies by checkpoint; check bn voice availability |
| Kokoro-82M | Apache-2.0 | Verify a Bengali voice exists before including; strong EN/HI |
| Indic coqui bn checkpoint | per-checkpoint (verify) | bn-IN IndicTTS lineage; Coqui training code MPL |

## Evaluation protocol (exit criteria)

1. Fixed 20-sentence set: 10 standard Bengali, 5 Banglish/code-switched
   (English tech terms inline), 5 UI/short phrases.
2. For each candidate: synthesize all 20 on 1 CPU; record RTF (pass: < 1.0),
   peak RSS, and cold-start latency.
3. Blind-ish listening pass by a Bengali speaker: naturalness 1–5,
   code-switched word pronunciation, ড়/ঢ়/ণ retroflex correctness.
4. Winner must be Apache-2.0/MIT (or equivalent permissive) and RTF < 1 on
   1 CPU; it then goes behind the existing `/api/tts` contract
   (gateway `fe_tts_edge` shape preserved) with edge-tts demoted to
   documented fallback.

## Why not decided now

This sandbox has no Bengali listener, no model downloads (egress is limited
to github/npm/pypi), and no audio-rendering path — any RTF or naturalness
claim produced here would be invented. The spike (~2 days per plan) should
be executed where the 20 sentences can actually be heard and timed.
