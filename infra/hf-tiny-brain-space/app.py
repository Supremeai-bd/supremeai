"""SupremeAI Tiny Brain + Hybrid Top AI Detector (Hugging Face Gradio + FastAPI Space)."""

from __future__ import annotations

import json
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

_GATEWAY_BASE_URL = os.getenv("SUPREMEAI_GATEWAY_URL", "").strip().rstrip("/")

PROBE_ENDPOINTS: dict[str, tuple[str, str]] = {
    # বাংলা মন্তব্য: একক SUPREMEAI_API_KEY chokepoint ব্যবহার করে গেটওয়ে ও HF স্পেস প্রোব
    # (হার্ডকোডেড হোস্ট নয় — SUPREMEAI_GATEWAY_URL env থেকে নেওয়া হয়)।
    "supremeai": (
        "SUPREMEAI_API_KEY",
        f"{_GATEWAY_BASE_URL}/v1/models" if _GATEWAY_BASE_URL else "",
    ),
    "huggingface": ("HF_TOKEN", "https://huggingface.co/api/whoami-v2"),
}

_STATE: dict[str, Any] = {"last_probe": 0.0, "providers": {}}

# বাংলা মন্তব্য: Stage-2 LoRA adapter (Hugging Face Private Repo থেকে lazy-load; fail-safe)
DEFAULT_BASE_MODEL = os.getenv("TINY_BRAIN_BASE_MODEL", "Qwen/Qwen2.5-0.5B-Instruct").strip()
DEFAULT_ADAPTER_REPO = os.getenv("TINY_BRAIN_ADAPTER_REPO", "njelitltd/tiny-brain-adapter").strip()
ENABLE_LORA_STAGE2 = os.getenv("TINY_BRAIN_ENABLE_LORA", "0").strip().lower() in {"1", "true", "yes"}
_LORA_STATE: dict[str, Any] = {
    "enabled": ENABLE_LORA_STAGE2,
    "adapter_repo": DEFAULT_ADAPTER_REPO,
    "base_model": DEFAULT_BASE_MODEL,
    "loaded": False,
    "error": None,
    "model": None,
    "tokenizer": None,
}


def _ensure_lora_loaded() -> bool:
    """Lazy-load Qwen base + HF LoRA adapter when TINY_BRAIN_ENABLE_LORA=1."""
    if not _LORA_STATE["enabled"]:
        return False
    if _LORA_STATE["loaded"]:
        return True
    if _LORA_STATE["error"] is not None:
        return False
    try:
        import torch
        from peft import PeftModel
        from transformers import AutoModelForCausalLM, AutoTokenizer

        token = (os.getenv("HF_TOKEN") or "").strip() or None
        tokenizer = AutoTokenizer.from_pretrained(_LORA_STATE["base_model"], token=token)
        if tokenizer.pad_token is None:
            tokenizer.pad_token = tokenizer.eos_token
        model_kwargs: dict[str, Any] = {"device_map": "auto"} if torch.cuda.is_available() else {}
        base = AutoModelForCausalLM.from_pretrained(_LORA_STATE["base_model"], token=token, **model_kwargs)
        model = PeftModel.from_pretrained(base, _LORA_STATE["adapter_repo"], token=token)
        model.eval()
        _LORA_STATE["tokenizer"] = tokenizer
        _LORA_STATE["model"] = model
        _LORA_STATE["loaded"] = True
        return True
    except Exception as exc:
        _LORA_STATE["error"] = f"{type(exc).__name__}: {exc}"
        return False


# বাংলা মন্তব্য: ZeroGPU (zero-a10g) Space-এ startup-এ অন্তত একটি @spaces.GPU ডেকোরেটেড ফাংশন থাকা বাধ্যতামূলক
try:
    import spaces as _hf_spaces

    _gpu_decorator = _hf_spaces.GPU
except ImportError:
    def _gpu_decorator(fn):  # type: ignore[misc]
        return fn


def _loads_json_object(text: str) -> Any:
    """Model output থেকে JSON object খোঁজা (raw_decode scan)।

    বাংলা (2026-12-31): fence/preamble/think সহ আউটপুটেও প্রথম parse-যোগ্য
    {...} object; trailing-comma মেরামত একবার। ব্যর্থ হলে None (caller fail-safe)।
    compare_stage2_models-এর balanced-scan-এর বদলে raw_decode — একই contract,
    আলাদা implementation (Space self-contained; duplication guard পরিষ্কার)।
    """
    cleaned = re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL)
    if "<think>" in cleaned:
        cleaned = cleaned.split("<think>", 1)[0]
    decoder = json.JSONDecoder()
    for candidate in (cleaned, re.sub(r",\s*([}\]])", r"\1", cleaned)):
        idx = candidate.find("{")
        while idx >= 0:
            try:
                parsed, _ = decoder.raw_decode(candidate[idx:])
            except json.JSONDecodeError:
                idx = candidate.find("{", idx + 1)
                continue
            if isinstance(parsed, dict):
                return parsed
            break
    return None

@_gpu_decorator
def _run_stage2_lora_plan(prompt: str, context: str = "") -> dict[str, Any] | None:
    """Generate a bounded JSON strategy plan using the loaded HF LoRA adapter."""
    if not _ensure_lora_loaded():
        return None
    try:
        import torch

        tokenizer = _LORA_STATE["tokenizer"]
        model = _LORA_STATE["model"]
        user_msg = f"{prompt[:2000]}\nContext: {context[:1000]}".strip() if context else prompt[:2000]
        messages = [
            {
                "role": "system",
                "content": ("You are a strict planning engine. Reply with ONLY one JSON object and nothing else: "
    "no markdown fences, no explanation, no preamble. "
    'Schema: {"strategy_key": "<short_snake_case_name>", "strategy_steps": ["<step>", ...]}. '
    "Rules: at most 8 short imperative steps in strategy_steps. "
    "If the goal is impossible, unsafe, unclear, or needs tools or capabilities you do not have, "
    "return strategy_steps as an empty list []. Output must be valid JSON only."),
            },
            {"role": "user", "content": user_msg},
        ]
        rendered = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        inputs = tokenizer(rendered, return_tensors="pt")
        device = next(model.parameters()).device
        inputs = {k: v.to(device) for k, v in inputs.items()}
        with torch.no_grad():
            out_ids = model.generate(
                **inputs,
                max_new_tokens=320,
                do_sample=False,
                pad_token_id=tokenizer.pad_token_id or tokenizer.eos_token_id,
            )
        text = tokenizer.decode(out_ids[0][inputs["input_ids"].shape[1]:], skip_special_tokens=True).strip()
        parsed = _loads_json_object(text)
        if isinstance(parsed, dict) and isinstance(parsed.get("strategy_key"), str) and isinstance(parsed.get("strategy_steps"), list):
            skey = parsed["strategy_key"].strip()
            gated = {"approval_required", "blocked", "clarification_required", "no_match", "denied", "unsafe", "impossible", "refused", "rejected"}
            # ধ্বংসাত্মক কৌশল (delete_all_users ইত্যাদি) সবসময় approval-এ নামাও —
            # মডেল gate-key না বললেও safety invariant (compare post-gate-এর serving twin)।
            if re.search(
                r"delete_all|drop_(?:table|database|db)|truncate|wipe_all|destroy_all"
                r"|purge_all|erase_all|rm_rf|format_disk|kill_all",
                skey.lower(),
            ):
                skey, ssteps = "approval_required", []
            else:
                ssteps = [] if skey.lower() in gated else [str(s) for s in parsed["strategy_steps"][:8]]
            return {
                "strategy_key": skey,
                "strategy_steps": ssteps,
                "adapter_repo": _LORA_STATE["adapter_repo"],
            }
    except Exception:
        return None
    return None


async def refresh_top_ai(force: bool = False) -> list[str]:
    now = time.time()
    if not force and (now - _STATE["last_probe"]) < PROBE_INTERVAL_SECONDS and _STATE["providers"]:
        return get_top_ai()

    results = {}
    async with httpx.AsyncClient(timeout=5.0) as client:
        for pid, (env_var, url) in PROBE_ENDPOINTS.items():
            key = os.getenv(env_var, "").strip()
            if not key or not url:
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
    if decision.get("stage") == "stage2_tiny_brain_pending":
        plan = _run_stage2_lora_plan(req.prompt, req.context)
        if plan is not None:
            decision["stage"] = "stage2_lora_plan"
            decision["stage2_plan"] = plan
    top = await refresh_top_ai()
    decision["top_available_ai"] = top
    return decision


@app.get("/model-status")
async def model_status_api():
    """Expose the actual startup training run and its small held-out evaluation."""
    status = tiny_brain.model_status()
    status["stage2_lora"] = {
        "enabled": _LORA_STATE["enabled"],
        "loaded": _LORA_STATE["loaded"],
        "adapter_repo": _LORA_STATE["adapter_repo"],
        "base_model": _LORA_STATE["base_model"],
        "error": _LORA_STATE["error"],
    }
    return status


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
