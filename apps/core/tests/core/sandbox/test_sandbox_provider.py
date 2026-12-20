"""Unit tests for SupremeAI Governed Execution Plane & SandboxProvider.
========================================================================
"""

from __future__ import annotations

import os

import pytest

from core.sandbox import (
    CloudSandboxProvider,
    LocalDevSandboxProvider,
    SandboxConfig,
    SandboxRegistry,
)


def test_sandbox_config_defaults() -> None:
    config = SandboxConfig()
    assert config.timeout_seconds == 30
    assert config.max_output_bytes == 100_000
    assert "python" in config.allowed_languages
    assert config.network_policy == "blocked"


def test_sanitize_environment_strips_secrets() -> None:
    config = SandboxConfig()
    dirty_env = {
        "PATH": "/usr/bin:/bin",
        "DATABASE_URL": "postgresql://user:pass@secret-db:5432/supreme",
        "SUPREMEAI_API_KEY": "sk-secret-token",
        "JWT_SECRET": "top-secret-signing-key",
        "REDIS_URL": "redis://:secret@redis-cache:6379",
        "OPENAI_API_KEY": "sk-openai-token",
        "PUBLIC_APP_ENV": "development",
    }

    clean_env = config.sanitize_environment(dirty_env)

    assert "PATH" in clean_env
    assert "PUBLIC_APP_ENV" in clean_env
    assert "DATABASE_URL" not in clean_env
    assert "SUPREMEAI_API_KEY" not in clean_env
    assert "JWT_SECRET" not in clean_env
    assert "REDIS_URL" not in clean_env
    assert "OPENAI_API_KEY" not in clean_env


@pytest.mark.asyncio
async def test_local_dev_provider_execution() -> None:
    provider = LocalDevSandboxProvider()
    assert provider.provider_name == "local_dev"
    assert provider.is_trusted_boundary is False

    code = "import sys; print('hello from sandbox'); sys.exit(0)"
    result = await provider.execute(code, language="python")

    assert result.success is True
    assert result.exit_code == 0
    assert "hello from sandbox" in result.stdout
    assert result.timed_out is False
    assert result.duration_ms >= 0


@pytest.mark.asyncio
async def test_local_dev_provider_disallowed_language() -> None:
    provider = LocalDevSandboxProvider()
    config = SandboxConfig(allowed_languages=("python",))

    result = await provider.execute("console.log('hi')", language="javascript", config=config)
    assert result.success is False
    assert "not allowed by sandbox policy" in result.stderr


@pytest.mark.asyncio
async def test_local_dev_provider_timeout() -> None:
    provider = LocalDevSandboxProvider()
    config = SandboxConfig(timeout_seconds=1)

    code = "import time; time.sleep(5); print('done')"
    result = await provider.execute(code, language="python", config=config)

    assert result.success is False
    assert result.timed_out is True
    assert "Timed Out" in result.stderr


@pytest.mark.asyncio
async def test_local_dev_provider_output_cap() -> None:
    provider = LocalDevSandboxProvider()
    config = SandboxConfig(max_output_bytes=30)

    code = "print('A' * 200)"
    result = await provider.execute(code, language="python", config=config)

    assert result.success is True
    assert len(result.stdout) <= 30


def test_sandbox_registry_resolution() -> None:
    registry = SandboxRegistry()
    dev_provider = LocalDevSandboxProvider()
    cloud_provider = CloudSandboxProvider(name="mock_cloud")

    registry.register(dev_provider, set_default=True)
    registry.register(cloud_provider)

    assert registry.get() == dev_provider
    assert registry.get("mock_cloud") == cloud_provider
    assert "local_dev" in registry.list_providers()
    assert "mock_cloud" in registry.list_providers()

    # Test environment override
    os.environ["SUPREMEAI_SANDBOX_PROVIDER"] = "mock_cloud"
    try:
        assert registry.get() == cloud_provider
    finally:
        os.environ.pop("SUPREMEAI_SANDBOX_PROVIDER", None)


@pytest.mark.asyncio
async def test_cloud_sandbox_provider_fail_closed() -> None:
    # Unconfigured provider must fail closed
    provider = CloudSandboxProvider(name="test_unconfigured", api_key=None, endpoint=None)
    assert provider.is_trusted_boundary is True

    result = await provider.execute("print('test')", language="python")
    assert result.success is False
    assert "unconfigured" in result.stderr.lower()


# ── #1796 ধাপ ৩: real execution, never fabricated success ───────────────────


def _mock_transport(handler):  # type: ignore[no-untyped-def]
    import httpx

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_cloud_endpoint_returns_real_stdout() -> None:
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/exec"
        assert request.headers["Authorization"] == "Bearer bridge-key"
        return httpx.Response(
            200, json={"stdout": "real-out", "stderr": "", "exit_code": 0, "sandbox_id": "vm-1"}
        )

    provider = CloudSandboxProvider(
        name="bridge",
        endpoint="https://bridge.example/exec",
        api_key="bridge-key",
        transport=_mock_transport(handler),
    )
    result = await provider.execute("print('x')", language="python")
    assert result.success is True
    assert result.exit_code == 0
    assert result.stdout == "real-out"
    assert result.sandbox_id == "vm-1"


@pytest.mark.asyncio
async def test_cloud_endpoint_http_error_fails_closed_not_fabricated() -> None:
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "bridge down"})

    provider = CloudSandboxProvider(
        name="bridge",
        endpoint="https://bridge.example/exec",
        api_key="k",
        transport=_mock_transport(handler),
    )
    result = await provider.execute("print('x')", language="python")
    # Regression pin (#1796): আগে configured হলেই ভুয়া success ফেরত হতো।
    assert result.success is False
    assert result.exit_code == 1
    assert "Remote microVM executed" not in result.stdout


@pytest.mark.asyncio
async def test_cloud_endpoint_nonzero_exit_is_failure() -> None:
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"stdout": "", "stderr": "boom", "exit_code": 3})

    provider = CloudSandboxProvider(
        name="bridge",
        endpoint="https://bridge.example/exec",
        api_key="k",
        transport=_mock_transport(handler),
    )
    result = await provider.execute("raise SystemExit(3)", language="python")
    assert result.success is False
    assert result.exit_code == 3
    assert result.stderr == "boom"


@pytest.mark.asyncio
async def test_e2b_provider_real_create_exec_delete_flow(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    monkeypatch.delenv("SUPREMEAI_CLOUD_SANDBOX_ENDPOINT", raising=False)
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url.host}{request.url.path}")
        if request.method == "POST" and request.url.path == "/sandboxes":
            assert request.headers["X-API-Key"] == "e2b-test-key"
            return httpx.Response(201, json={"sandboxID": "sb-test", "domain": "sandbox.e2b.app"})
        if request.method == "POST" and request.url.path == "/executions":
            assert request.url.host == "sb-test.sandbox.e2b.app"
            return httpx.Response(
                200,
                json={
                    "logs": [{"type": "stdout", "line": "hello-e2b"}],
                    "results": [],
                    "error": None,
                },
            )
        if request.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(404)

    provider = CloudSandboxProvider(
        name="e2b", api_key="e2b-test-key", transport=_mock_transport(handler)
    )
    result = await provider.execute("print('hello-e2b')", language="python")
    assert result.success is True
    assert result.stdout == "hello-e2b"
    assert result.sandbox_id == "sb-test"
    assert any(c.startswith("DELETE") for c in calls)  # cleanup happened


@pytest.mark.asyncio
async def test_e2b_execution_error_is_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    monkeypatch.delenv("SUPREMEAI_CLOUD_SANDBOX_ENDPOINT", raising=False)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/sandboxes":
            return httpx.Response(201, json={"sandboxID": "sb-test", "domain": "sandbox.e2b.app"})
        if request.method == "POST" and request.url.path == "/executions":
            return httpx.Response(
                200,
                json={
                    "logs": [],
                    "results": [],
                    "error": {"name": "ValueError", "value": "bad input"},
                },
            )
        return httpx.Response(204)

    provider = CloudSandboxProvider(
        name="e2b", api_key="e2b-test-key", transport=_mock_transport(handler)
    )
    result = await provider.execute("raise ValueError('bad input')", language="python")
    assert result.success is False
    assert result.exit_code == 1
    assert "bad input" in result.stderr


@pytest.mark.asyncio
async def test_cloud_provider_resolves_env_at_call_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Registry singleton import-time-এ তৈরি হয়; Infisical পরে key দিলেও
    # call-time resolution-এ কাজ করতে হবে (#1796 ধাপ ৩ wiring)।
    monkeypatch.delenv("SUPREMEAI_CLOUD_SANDBOX_KEY", raising=False)
    monkeypatch.delenv("SUPREMEAI_CLOUD_SANDBOX_ENDPOINT", raising=False)
    provider = CloudSandboxProvider(name="e2b")
    assert await provider.health_check() is False

    monkeypatch.setenv("E2B_API_KEY", "late-arriving-key")
    assert await provider.health_check() is True

    # স্পষ্ট None = জোর করে unconfigured (env থাকলেও) — test hermeticity।
    forced = CloudSandboxProvider(name="e2b", api_key=None, endpoint=None)
    assert await provider.health_check() is True
    assert await forced.health_check() is False
