# backend/tests/services/test_integration_layer.py
"""Comprehensive Unit Tests for SupremeAI Unified Integration Layer.

Tests:
1. SupremeAIIntegrator initialization and health validation
2. Process pipeline across multiple problem domains (Dev, Business, UX, Reasoning)
3. Background processes (Auto-Evolution, Memory Consolidation) start & graceful shutdown
4. System status dashboard and session telemetry
"""

import os

import pytest
from core.integration_layer import SupremeAIIntegrator, get_integrator

# বাংলা (M17 honest-skip): process_* টেস্টগুলো integrator-এর বাস্তব DAG চালায় —
# ভিতরে আসল LLM probe call (gemini/nvidia/kilo cascade)। কোনো লাইভ provider key
# না থাকলে সব chain fail হয়ে success=False আসব — এটা কোড-ত্রুটি নয়, পরিবেশ
# সীমাবদ্ধতা। লাইভ key থাকলেই এই টেস্টগুলো চলবে।
_requires_live_llm = pytest.mark.skipif(
    not (os.getenv("GEMINI_API_KEY") or os.getenv("OPENROUTER_API_KEY") or os.getenv("GROQ_API_KEY")),
    reason="live LLM DAG probe needs a real provider key (GEMINI/OPENROUTER/GROQ)",
)


@pytest.mark.asyncio
async def test_supremeai_integrator_initialization():
    integrator = SupremeAIIntegrator()
    initialized = await integrator.initialize()
    assert initialized is True
    assert integrator.initialized is True

    status = integrator.get_system_status()
    assert status["initialized"] is True
    assert "auto_evolution" in status
    assert "performance_metrics" in status


@pytest.mark.asyncio
@_requires_live_llm
async def test_supremeai_integrator_process_development():
    integrator = await get_integrator()
    result = await integrator.process("Debug this Python function: def divide(a, b): return a/b")
    assert result.success is True
    assert result.confidence > 0.5
    assert result.processing_time_ms > 0
    assert "reasoning_engine" in result.components_used


@pytest.mark.asyncio
@_requires_live_llm
async def test_supremeai_integrator_process_business():
    integrator = await get_integrator()
    result = await integrator.process(
        "Calculate ROI and forecasted growth for investing in AI infrastructure"
    )
    assert result.success is True
    assert result.confidence > 0.5


@pytest.mark.asyncio
@_requires_live_llm
async def test_supremeai_integrator_process_ux():
    integrator = await get_integrator()
    result = await integrator.process(
        "Create accessible modern high-converting checkout user flow with WCAG compliance"
    )
    assert result.success is True
    assert result.confidence > 0.5


@pytest.mark.asyncio
async def test_supremeai_integrator_background_and_shutdown():
    integrator = SupremeAIIntegrator()
    await integrator.initialize()
    await integrator.start_background_processes()
    assert integrator._background_running is True

    await integrator.shutdown()
    assert integrator._background_running is False
