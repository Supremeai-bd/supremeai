"""SupremeAI Tiny Brain + Hybrid Top AI Detector (Hugging Face Gradio + FastAPI Space)."""

from __future__ import annotations

import os
import re
import time
from typing import Any

import gradio as gr
import httpx
import tiny_brain
from fastapi import FastAPI
from pydantic import BaseModel, Field

PROBE_INTERVAL_SECONDS = 1800
COOLDOWN_SECONDS = 300

PROBE_ENDPOINTS: dict[str, tuple[str, str]] = {
    "groq": ("GROQ_API_KEY", "https://api.groq.com/openai/v1/models"),
    "gemini": ("GEMINI_API_KEY", "https://generativelanguage.googleapis.com/v1beta/models"),
    "deepseek": ("DEEPSEEK_API_KEY", "https://api.deepseek.com/v1/models"),
    "huggingface": ("HF_API_KEY", "https://huggingface.co/api/whoami-v2"),
}

_STATE: dict[str, Any] = {"last_probe": 0.0, "providers": {}}


async def refresh_top_ai(force: bool = False) -> list[str]:
    now = time.time()
    if not force and (now - _STATE["last_probe"]) < PROBE_INTERVAL_SECONDS and _STATE["providers"]:
        return get_top_ai()

    results = {}
    async with httpx.AsyncClient(timeout=5.0) as client:
        for pid, (env_var, url) in PROBE_ENDPOINTS.items():
            key = os.getenv(env_var, "").strip()
            if not key:
                results[pid] = {"configured": False, "healthy": False, "latency_ms": 9999.0, "cooldown_until": 0.0}
                continue
            # বাংলা (রিভিউ-ফিক্স): Gemini key আর query string-এ নয় —
            # ``x-goog-api-key`` header-এ (URL proxy/log-এ লিক হয় না)।
            headers = {"x-goog-api-key": key} if pid == "gemini" else {"Authorization": f"Bearer {key}"}
            probe_url = url
            t0 = time.perf_counter()
            try:
                r = await client.get(probe_url, headers=headers)
                lat = round((time.perf_counter() - t0) * 1000.0, 2)
                results[pid] = {"configured": True, "healthy": r.status_code == 200, "latency_ms": lat, "cooldown_until": 0.0}
            except Exception:
                results[pid] = {"configured": True, "healthy": False, "latency_ms": 9999.0, "cooldown_until": 0.0}

    _STATE["providers"] = results
    _STATE["last_probe"] = time.time()
    return get_top_ai()


def get_top_ai() -> list[str]:
    now = time.time()
    avail = [
        (pid, info["latency_ms"])
        for pid, info in _STATE["providers"].items()
        if info["configured"] and info["healthy"] and now >= info["cooldown_until"]
    ]
    avail.sort(key=lambda x: x[1])
    return [pid for pid, _ in avail]


def route_stage1_fast(prompt: str, context: str = "") -> dict[str, Any]:
    """Tiny trained security-intent route first, then the existing fast rules."""
    # বাংলা: classifier শুধু নিরাপদ routing hint দেয়; context-কে authorization ধরা হয় না।
    combined_text = f"{prompt[:4_000]} {context[:4_000]}"
    security_decision = tiny_brain.classify_security_prompt(combined_text)
    if security_decision is not None:
        return security_decision

    text = combined_text[:8_000].lower().strip()
    if re.search(r"\b(hi|hello|salam|kemon acho|assalamu)\b", text):
        return {
            "stage": "stage1_fast",
            "intent": "general_chat",
            "capability_tier": "local_reply",
            "dispatch_mode": "direct_prompt",
            "tools_needed": [],
        }
    if re.search(r"\b(server|down|health|logs|deploy|render|kaggle|mcp)\b", text):
        return {
            "stage": "stage1_fast",
            "intent": "system_action",
            "capability_tier": "mcp_tower",
            "dispatch_mode": "tool_call",
            "tools_needed": ["health_check"],
        }
    if re.search(r"\b(code|bug|error|python|js|ts|fix|api|sql|429)\b", text):
        return {
            "stage": "stage1_fast",
            "intent": "code_debug",
            "capability_tier": "deep_coding",
            "dispatch_mode": "direct_prompt",
            "tools_needed": [],
        }
    return {
        "stage": "stage2_tiny_brain_pending",
        "intent": "general_chat",
        "capability_tier": "fast_chat",
        "dispatch_mode": "direct_prompt",
        "tools_needed": [],
    }


class RouteRequest(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=4_000)
    context: str = Field("", max_length=4_000)


app = FastAPI(title="SupremeAI Tiny Brain + Top AI Detector")


@app.get("/health")
async def health():
    return {"status": "healthy", "service": "hf-tiny-brain-space"}


@app.get("/top-ai")
async def top_ai(force: bool = False):
    ranked = await refresh_top_ai(force=force)
    return {"top_providers": ranked, "providers": _STATE["providers"]}


@app.post("/route")
async def route_api(req: RouteRequest):
    decision = route_stage1_fast(req.prompt, req.context)
    if decision.get("stage") == "stage1_trained_security_intent":
        return decision
    top = await refresh_top_ai()
    decision["top_available_ai"] = top
    return decision


@app.get("/model-status")
async def model_status_api():
    """Expose the actual startup training run and its small held-out evaluation."""
    return tiny_brain.model_status()


async def gradio_route(prompt: str, context: str) -> dict[str, Any]:
    decision = route_stage1_fast(prompt, context)
    if decision.get("stage") == "stage1_trained_security_intent":
        return decision
    top = await refresh_top_ai()
    decision["top_available_ai"] = top
    return decision


demo = gr.Interface(
    fn=gradio_route,
    inputs=[
        gr.Textbox(label="User Prompt (Bangla / Banglish / English)", placeholder="bhai server down hoye gese check koro"),
        gr.Textbox(label="Short Context (Optional)", placeholder="Previous turn summary..."),
    ],
    outputs=gr.JSON(label="Tiny Brain Routing + Top AI Decision"),
    title="SupremeAI Tiny Brain + Hybrid Top AI Detector",
    description="Test 2-stage routing and 30-min proactive / instant reactive Top AI detection.",
)

@app.get("/release")
def release_info():
    import os
    try:
        from core.release_info import build_release_payload
        return build_release_payload()
    except ImportError:
        return {
            "service": "brain",
            "commit": (os.getenv("RENDER_GIT_COMMIT") or os.getenv("GITHUB_SHA") or "").strip(),
        }


app = gr.mount_gradio_app(app, demo, path="/")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=7860)
