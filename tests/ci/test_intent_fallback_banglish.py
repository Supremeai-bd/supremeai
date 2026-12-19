"""সীমিত Banglish fallback এবং confirmation চুক্তি, offline।"""
from unittest.mock import AsyncMock

import pytest

from core.routing.intent_router_v2 import IntentRouterV2


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["regex", "llm"])
@pytest.mark.parametrize("prompt, expected", [
    ("ide khoro", "ide_open"),
    ("please ide kholo!", "ide_open"),
    ("আইডিই খোলো", "ide_open"),
    ("এডিটর খোলো", "ide_open"),
    ("editor dekhao", "ide_open"),
    ("current situation of Bangladesh", "research"),
    ("current situation in Bangladesh?", "research"),
    ("Bangladesher current situation", "research"),
    ("বাংলাদেশের বর্তমান পরিস্থিতি", "research"),
    ("hello kemon acho", "chat"),
    ("current situation", "chat"),
    ('say "ide khoro"', "chat"),
    ('"editor dekhao"', "chat"),
    ("editor dekhao na", "chat"),
    ("don't editor dekhao", "chat"),
    ("ide khoro na", "chat"),
    ("current situation of Bangladesh na", "chat"),
    ("video kato", "video_edit"),
    ("code likho ekta function", "code_generate"),
    ("deploy", "deploy"),
])
async def test_fallback(mode, prompt, expected, monkeypatch):
    monkeypatch.setenv("INTENT_ROUTER_MODE", mode)
    llm = AsyncMock(return_value=None)
    monkeypatch.setattr("core.routing.intent_router_v2._llm_classify", llm)
    result = await IntentRouterV2().route(prompt)
    assert result.action_type == expected
    if expected in {"video_edit", "deploy"}:
        assert result.requires_confirmation is True
    if mode == "regex":
        llm.assert_not_awaited()
    else:
        llm.assert_awaited_once_with(prompt)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [TimeoutError(), RuntimeError("gateway unavailable")])
async def test_real_gatekeeper_failure_uses_fallback(monkeypatch, failure):
    import sys
    from types import ModuleType, SimpleNamespace

    monkeypatch.setenv("INTENT_ROUTER_MODE", "llm")
    fake_module = ModuleType("core.llm.llm_gateway")
    completion = AsyncMock(side_effect=failure)
    fake_module.llm_gateway = SimpleNamespace(acompletion=completion)
    monkeypatch.setitem(sys.modules, "core.llm.llm_gateway", fake_module)
    result = await IntentRouterV2().route("ide khoro")
    assert result.action_type == "ide_open"
    completion.assert_awaited_once()
