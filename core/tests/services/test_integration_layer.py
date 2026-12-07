# backend/tests/services/test_integration_layer.py
"""SupremeAI Unified Integration Layer — environment-independent contracts.

Tests:
1. SupremeAIIntegrator initialization and health validation
2. Background processes (Auto-Evolution, Memory Consolidation) start & graceful shutdown

বাংলা (M17): process_* লাইভ-LLM DAG probe টেস্টগুলো
``test_integration_layer_live_llm.py``-তে — লাইভ provider key-নির্ভর, তাই
``core/tests/conftest.py`` collection-gate দিয়ে গেট করা (নতুন skip-marker
constitution test_guard-ব্লকড, তাই গেটিং collection-লেভেলে)।
"""

import pytest
from core.integration_layer import SupremeAIIntegrator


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
async def test_supremeai_integrator_background_and_shutdown():
    integrator = SupremeAIIntegrator()
    await integrator.initialize()
    await integrator.start_background_processes()
    assert integrator._background_running is True

    await integrator.shutdown()
    assert integrator._background_running is False
