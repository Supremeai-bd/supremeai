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
