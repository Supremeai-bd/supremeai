"""
Tests for services/sandbox_service.py
"""

from __future__ import annotations

from unittest.mock import patch

from core.services.sandbox_service import SandboxService


def test_create_sandbox_returns_id():
    svc = SandboxService()
    with patch.object(svc, "active_sandboxes", {}):
        sandbox_id = svc.create_sandbox("task_1", "python")
    assert isinstance(sandbox_id, str)


def test_execute_returns_result_dict():
    svc = SandboxService()
    with patch.object(svc, "active_sandboxes", {"sb1": {}}):
        result = svc.execute("sb1", "print('hello')")
    assert isinstance(result, dict)


def test_destroy_removes_sandbox():
    svc = SandboxService()
    sb = {"id": "sb1"}
    with patch.object(svc, "active_sandboxes", {"sb1": sb}):
        ok = svc.destroy("sb1")
    assert ok is True


def test_list_sandboxes_returns_list():
    svc = SandboxService()
    with patch.object(svc, "active_sandboxes", {"a": {}, "b": {}}):
        result = svc.list_sandboxes()
    assert isinstance(result, list)


def test_get_sandbox_returns_dict_or_none():
    svc = SandboxService()
    with patch.object(svc, "active_sandboxes", {"sb1": {"lang": "python"}}):
        assert svc.get_sandbox("sb1") is not None
        assert svc.get_sandbox("missing") is None


# ── #1796 ধাপ ৩: Docker অনুপস্থিত হলে cloud (E2B) fallback ──────────────────


class _FakeCloudProvider:
    provider_name = "e2b"

    def __init__(self, configured: bool) -> None:
        self._configured = configured

    async def health_check(self) -> bool:
        return self._configured

    async def execute(self, code, language="python", config=None):  # noqa: ANN001, ANN202
        from core.sandbox.base import ExecutionResult

        return ExecutionResult(
            success=True,
            exit_code=0,
            stdout="cloud-ran",
            stderr="",
            duration_ms=7,
            sandbox_id="sb-cloud",
        )


def _dockerless_service():
    svc = SandboxService()
    svc.client = None  # Render-এর মতো Docker daemon নেই
    return svc


async def test_execute_in_docker_falls_back_to_cloud_provider():
    import core.sandbox as sandbox_pkg

    svc = _dockerless_service()
    with patch.object(
        sandbox_pkg.sandbox_registry, "get", return_value=_FakeCloudProvider(configured=True)
    ):
        result = await svc.execute_in_docker("print('hi')", language="python")
    assert result["status"] == "SUCCESS"
    assert result["stdout"] == "cloud-ran"
    assert result["provider"] == "e2b"


async def test_execute_in_docker_honest_failure_when_cloud_unconfigured():
    import core.sandbox as sandbox_pkg

    svc = _dockerless_service()
    with patch.object(
        sandbox_pkg.sandbox_registry, "get", return_value=_FakeCloudProvider(configured=False)
    ):
        result = await svc.execute_in_docker("print('hi')", language="python")
    assert result["status"] == "FAILED"
    assert "NOT executed" in result["stderr"]
