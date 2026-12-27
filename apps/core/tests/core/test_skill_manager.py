import json
import sys
import types
from unittest.mock import AsyncMock

import pytest
from core.security.codegen_gate import ALLOW_INPROCESS_CODEGEN_ENV
from core.skill_manager import SkillManager


@pytest.fixture(autouse=True)
def _fake_supabase_mcp_module(monkeypatch):
    """Audit §6 hermetic fix: আসল tools.mcp.mcp_supabase import করলে module-level
    FastMCP(...) sandbox/CI পরিবেশভেদে ভাঙতে পারে (pre-existing known-fail-এর মূল)।
    get_skill-এর lazy import যাতে fake module পায় — এখানে sys.modules-এ stub বসাই।"""
    fake = types.ModuleType("tools.mcp.mcp_supabase")
    fake.supabase_execute_sql = AsyncMock(return_value=json.dumps({"rows": []}))

    class _StubInput:
        JSON = "json"  # ResponseFormat.JSON — skill_manager DB query payload-এ ব্যবহার করে
        CSV = "csv"

        def __init__(self, *args, **kwargs):
            pass

    fake.ExecuteQueryInput = _StubInput  # skill_manager import করে; fake SQL fn যেকোনো arg নেয়
    fake.ResponseFormat = _StubInput
    # Dual-path trap: skill_manager `core.tools.mcp.mcp_supabase` থেকে import করে,
    # এই টেস্টগুলো `tools.mcp.mcp_supabase` patch করে — PYTHONPATHভেদে দুটোই একই
    # ফাইলের আলাদা module object। দুই নামেই একই fake বসালে যেকোনো পথেই hermetic।
    import importlib

    for mod_name in ("tools.mcp.mcp_supabase", "core.tools.mcp.mcp_supabase"):
        monkeypatch.setitem(sys.modules, mod_name, fake)
    for parent_name, leaf in (("tools.mcp", "mcp_supabase"), ("core.tools.mcp", "mcp_supabase")):
        if parent_name not in sys.modules:
            try:
                monkeypatch.setitem(sys.modules, parent_name, importlib.import_module(parent_name))
            except Exception:
                stub_pkg = types.ModuleType(parent_name)
                stub_pkg.__path__ = []  # type: ignore[attr-defined]
                monkeypatch.setitem(sys.modules, parent_name, stub_pkg)
        monkeypatch.setattr(sys.modules[parent_name], leaf, fake, raising=False)
    yield fake


@pytest.mark.anyio
async def test_skill_manager_blocks_unsafe_code(monkeypatch):
    mgr = SkillManager()

    unsafe_code = (
        "import os\n"
        "class X(BaseSkill):\n"
        "    name='x'\n"
        "    async def run(self, **kwargs):\n"
        "        return os.getcwd()\n"
    )

    # Patch the local import used inside get_skill
    monkeypatch.setattr(
        "tools.mcp.mcp_supabase.supabase_execute_sql",
        AsyncMock(return_value=json.dumps({"rows": [{"code": unsafe_code}]})),
        raising=False,
    )

    def _raise(_):
        raise Exception("blocked")

    monkeypatch.setattr("core.skill_manager.run_sandbox_ast_check", _raise, raising=False)
    # Issue #682: opt in so this test keeps exercising the AST-vetting gate
    # (gate 1) instead of being short-circuited by the new fail-closed gate 0.
    monkeypatch.setenv(ALLOW_INPROCESS_CODEGEN_ENV, "true")

    with pytest.raises(ValueError):
        await mgr.get_skill("skill_x")


@pytest.mark.anyio
async def test_skill_manager_loads_safe_code_from_db(monkeypatch):
    mgr = SkillManager()

    safe_code = (
        "\n"
        "class MySkill(BaseSkill):\n"
        "    name = 'skill_y'\n"
        "    async def run(self, **kwargs):\n"
        "        return {'ok': True}\n"
    )

    monkeypatch.setattr(
        "tools.mcp.mcp_supabase.supabase_execute_sql",
        AsyncMock(return_value=json.dumps({"rows": [{"code": safe_code}]})),
        raising=False,
    )
    monkeypatch.setattr("core.skill_manager.run_sandbox_ast_check", lambda _: True, raising=False)
    # Issue #682: in-process skill exec is fail-closed by default; this coverage
    # test exercises the explicitly-enabled (local dev) path.
    monkeypatch.setenv(ALLOW_INPROCESS_CODEGEN_ENV, "true")

    skill = await mgr.get_skill("skill_y")
    assert skill is not None
    assert getattr(skill, "name", None) == "skill_y"


@pytest.mark.anyio
async def test_skill_manager_db_miss_uses_mcp_discovery_generic_tool(monkeypatch):
    mgr = SkillManager()

    monkeypatch.setattr(
        "tools.mcp.mcp_supabase.supabase_execute_sql",
        AsyncMock(return_value=json.dumps({"rows": []})),
        raising=False,
    )
    monkeypatch.setattr("core.skill_manager.run_sandbox_ast_check", lambda _: True, raising=False)
    monkeypatch.setattr(mgr.mcp_client, "discover_tools", AsyncMock(return_value=["generic_tool"]))

    with pytest.raises(ValueError):
        await mgr.get_skill("unknown_skill")
