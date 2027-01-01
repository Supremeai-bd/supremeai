---
title: SupremeAI Tiny Brain
emoji: 🧠
colorFrom: blue
colorTo: indigo
sdk: gradio
sdk_version: 5.0.0
app_file: app.py
pinned: false
---

# SupremeAI Tiny Brain + Hybrid Top AI Detector

Standalone Gradio + FastAPI service on Hugging Face Spaces:
- Interactive UI at `/`
- `GET /health`
- `GET /model-status` — startup training source, dataset digest and held-out metrics
- `GET /top-ai`
- `POST /route` — the small CPU-trained security-intent model is advisory only; security test requests never dispatch tools

Tiny Brain trains a standard-library word/character n-gram classifier from the checked-in synthetic Bangla/Banglish/English dataset at process startup. Run `python tiny_brain.py` in this directory to repeat training and print the held-out metrics. The held-out set is small and is not a general-language benchmark. This is not a generative LLM fine-tune; Tiny Brain training performs no model-provider inference. The existing Top AI provider-health probes are separate. There is no public caller-supplied training endpoint or scan executor.

## Stage-2 LoRA adapters (multi-adapter, 2026-12-31)

- `TINY_BRAIN_ENABLE_LORA=1` — Stage-2 local planner চালু (default off; gateway primary থাকে)।
- `TINY_BRAIN_BASE_MODEL` — base model repo (default `Qwen/Qwen2.5-0.5B-Instruct`)।
- `TINY_BRAIN_ADAPTER_REPO` — default adapter repo (allowlist-এর `default`)।
- `TINY_BRAIN_ADAPTERS="planner=<repo>,security=<repo>"` — কাজভেদে adapter allowlist।
  `POST /route`-এ `"adapter": "security"` পাঠালে সেই adapter দিয়ে plan হয়;
  অজানা নাম হলে `default`-এ fallback (caller-এর দেওয়া repo কখনো সরাসরি load হয় না)।
  একটাই base model RAM-এ থাকে — adapter বদলাতে base reload লাগে না (`load_adapter`)।
- Space hardware `zero-a10g` (ZeroGPU A10G): CUDA থাকলে base `bfloat16` দিয়ে load হয়।
  512MB RAM সীমা HF Space-এর নয় — সেটি Render-এর `apps/core` brain service-এর।
