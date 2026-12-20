"""#1796 ধাপ ৩: agent tool `execute_python_code` → E2B cloud fallback chain.

Locks: async contract (tool_loop coroutine branch), Docker-first path with
cloud untouched, AST + firewall gates BEFORE any cloud dispatch, honest legacy
refusal when cloud is unconfigured, and the service's accurate
dispatch-failure message (never a false "no provider configured").
"""

import asyncio
import os
import sys
from unittest.mock import AsyncMock

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402
from core.tools import agent_tools  # noqa: E402


class _FakeDockerSandbox:
    """DockerSandbox প্রতিরূপ — docker_available + run_secure ধরে রাখে।"""

    def __init__(self, available: bool, run_result: dict | None = None) -> None:
        self.docker_available = available
        self._run_result = run_result or {"success": True, "stdout": "4.0", "stderr": ""}
        self.run_calls: list[tuple[str, int]] = []

    def run_secure(self, code: str, timeout: int = 30) -> dict:
        self.run_calls.append((code, timeout))
        return dict(self._run_result)


class _FakeE2BProvider:
    """Registry provider প্রতিরূপ — health gate-এর জন্য যথেষ্ট।"""

    provider_name = "e2b"

    def __init__(self, configured: bool = True) -> None:
        self._configured = configured

    async def health_check(self) -> bool:
        return self._configured


@pytest.fixture()
def fake_docker(monkeypatch):
    """DockerSandbox কনস্ট্রাক্টরকে fake দিয়ে বসায়; holder['config'] দিয়ে নিয়ন্ত্রণ।"""
    holder: dict = {"config": {"available": True}, "instance": None}

    def factory(image: str = ""):
        inst = _FakeDockerSandbox(**holder["config"])
        holder["instance"] = inst
        return inst

    monkeypatch.setattr("core.tools.devops.docker_sandbox.DockerSandbox", factory)
    return holder


def _patch_cloud(monkeypatch, configured: bool, outcome: dict | None = None):
    """Registry health gate + service dispatch — দুটোই mock; mock ফেরত।"""
    import core.sandbox as sandbox_pkg
    from core.services.sandbox_service import sandbox_service

    provider = _FakeE2BProvider(configured=configured)
    monkeypatch.setattr(sandbox_pkg.sandbox_registry, "get", lambda name=None: provider)
    mock_execute = AsyncMock(return_value=outcome or {"status": "SUCCESS", "stdout": "", "stderr": ""})
    monkeypatch.setattr(sandbox_service, "execute_in_docker", mock_execute)
    return mock_execute


def _cloud_tripwire(monkeypatch):
    """Cloud নিষিদ্ধ পথে registry.get ডাক হলেই test fail হবে।"""

    def _trip(name=None):
        raise AssertionError("cloud registry consulted on the local-Docker path")

    import core.sandbox as sandbox_pkg

    monkeypatch.setattr(sandbox_pkg.sandbox_registry, "get", _trip)


# ── contract ──────────────────────────────────────────────────────────────────


def test_execute_python_code_is_async_for_tool_loop():
    # tool_loop শুধু coroutine function হলে await করে — সেই contract।
    assert asyncio.iscoroutinefunction(agent_tools.execute_python_code)


# ── Docker-first path (cloud untouched) ──────────────────────────────────────


async def test_docker_available_runs_locally_and_never_touches_cloud(fake_docker, monkeypatch):
    fake_docker["config"] = {
        "available": True,
        "run_result": {"success": True, "stdout": "4.0", "stderr": ""},
    }
    _cloud_tripwire(monkeypatch)

    res = await agent_tools.execute_python_code("print(4)")
    assert res == "[DOCKER] Execution successful.\nOutput:\n4.0"
    assert fake_docker["instance"].run_calls == [("print(4)", 30)]


async def test_docker_run_failure_is_honest_not_retried_on_cloud(fake_docker, monkeypatch):
    fake_docker["config"] = {
        "available": True,
        "run_result": {"success": False, "error": "Security Firewall: forbidden patterns."},
    }
    _cloud_tripwire(monkeypatch)

    res = await agent_tools.execute_python_code("print(1)")
    assert res == "Execution failed: Security Firewall: forbidden patterns."


# ── cloud dispatch (#1796 ধাপ ৩) ─────────────────────────────────────────────


async def test_docker_unavailable_dispatches_to_configured_e2b(fake_docker, monkeypatch):
    fake_docker["config"] = {
        "available": False,
        "run_result": {"success": False, "error": "legacy refusal"},
    }
    outcome = {"status": "SUCCESS", "stdout": "cloud-4", "stderr": "", "provider": "e2b"}
    mock_execute = _patch_cloud(monkeypatch, configured=True, outcome=outcome)

    res = await agent_tools.execute_python_code("print(4)")
    mock_execute.assert_awaited_once_with("print(4)", language="python")
    assert res == "[E2B] Execution successful.\nOutput:\ncloud-4"
    assert "legacy refusal" not in res  # cloud থাকলে legacy refusal নয়


async def test_ast_gate_blocks_dangerous_code_before_cloud_dispatch(fake_docker, monkeypatch):
    fake_docker["config"] = {"available": False, "run_result": {"success": False, "error": "x"}}
    mock_execute = _patch_cloud(monkeypatch, configured=True)

    res = await agent_tools.execute_python_code("import os")
    assert res.startswith("Execution blocked by sandbox policy")
    mock_execute.assert_not_awaited()  # দূষিত কোড cloud-এ যায়ই না


async def test_firewall_blocks_destructive_shell_pattern_before_cloud(fake_docker, monkeypatch):
    fake_docker["config"] = {"available": False, "run_result": {"success": False, "error": "x"}}
    mock_execute = _patch_cloud(monkeypatch, configured=True)

    res = await agent_tools.execute_python_code('print("rm -rf /")')
    assert "Security Firewall" in res
    mock_execute.assert_not_awaited()


async def test_cloud_unconfigured_keeps_legacy_prod_refusal(fake_docker, monkeypatch):
    refusal = {
        "available": False,
        "run_result": {
            "success": False,
            "error": "Docker is not running and local execution is disabled for safety.",
        },
    }
    fake_docker["config"] = refusal
    _patch_cloud(monkeypatch, configured=False)

    res = await agent_tools.execute_python_code("print(1)")
    assert res == (
        "Execution failed: Docker is not running and local execution is "
        "disabled for safety."
    )


async def test_cloud_execution_failure_is_honest(fake_docker, monkeypatch):
    fake_docker["config"] = {"available": False, "run_result": {"success": False, "error": "x"}}
    outcome = {"status": "FAILED", "stderr": "E2B execution timed out after 30s."}
    _patch_cloud(monkeypatch, configured=True, outcome=outcome)

    res = await agent_tools.execute_python_code("print(1)")
    assert res == "Execution failed: E2B execution timed out after 30s."


# ── service-level honesty (dispatch exception ≠ unconfigured) ────────────────


async def test_service_dispatch_exception_reports_accurate_failure(monkeypatch):
    import core.sandbox as sandbox_pkg
    from core.services.sandbox_service import SandboxService

    class _BoomProvider:
        provider_name = "e2b"

        async def health_check(self) -> bool:
            return True

        async def execute(self, *args, **kwargs):  # noqa: ANN002, ANN003
            raise RuntimeError("connection reset by peer")

    monkeypatch.setattr(
        sandbox_pkg.sandbox_registry, "get", lambda name=None: _BoomProvider()
    )
    svc = SandboxService()
    svc.client = None  # Render-এর মতো Docker daemon নেই

    result = await svc.execute_in_docker("print(1)", language="python")
    assert result["status"] == "FAILED"
    # কারণ সঠিক: provider ছিল কিন্তু dispatch মারা গেছে — "no provider" মিথ্যা নয়
    assert "dispatch failed" in result["stderr"]
    assert "connection reset" in result["stderr"]
    assert "NOT executed" in result["stderr"]
