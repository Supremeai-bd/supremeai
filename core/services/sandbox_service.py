import asyncio
from typing import Any

try:
    import docker
    from docker.errors import ContainerError
except ImportError:  # pragma: no cover - exercised only without docker SDK
    # বাংলা: docker SDK না থাকলেও module লোড হতে হবে — তখন execution
    # cloud-provider fallback-এ যায় (নিচে execute_in_docker দেখুন)।
    docker = None  # type: ignore[assignment]

    class ContainerError(Exception):  # type: ignore[no-redef]
        """Fallback so `except ContainerError` clauses stay valid."""

from core.monitoring.logging_config import logger


class SandboxService:
    """
    Server-side Docker sandbox for executing heavy data analysis or GitHub tasks.
    """

    def __init__(self, timeout: int = 30):
        self.timeout = timeout
        self.active_sandboxes: dict[str, dict[str, Any]] = {}
        if docker is None:
            logger.warning(
                "Docker SDK not installed — local Docker execution unavailable; "
                "execute_in_docker() will fall back to the configured cloud "
                "sandbox provider (E2B) when present."
            )
            self.client = None
            return
        try:
            self.client = docker.from_env()
            logger.info("Docker client initialized successfully.")
        except Exception as e:
            logger.error(f"Failed to initialize Docker client: {e}")
            self.client = None

    def create_sandbox(self, task_id: str, language: str = "python") -> str:
        """Create and track a new sandbox instance."""
        import uuid

        sandbox_id = f"sb_{uuid.uuid4().hex[:8]}"
        self.active_sandboxes[sandbox_id] = {
            "id": sandbox_id,
            "task_id": task_id,
            "language": language,
            "status": "created",
        }
        return sandbox_id

    def execute(self, sandbox_id: str, code: str) -> dict[str, Any]:
        """Execute code in a sandbox (synchronous helper wrapper).

        Issue #446/#448 doctrine (real work or loud failure, never fabricated
        success): the old implementation returned a fabricated
        ``status: SUCCESS`` with fake stdout without executing anything.
        Real execution lives in :meth:`execute_in_docker` (requires a Docker
        daemon); this wrapper now reports an honest NOT_EXECUTED result and
        never claims success it did not earn.
        """
        sandbox = self.active_sandboxes.get(sandbox_id)
        if not sandbox:
            return {"status": "FAILED", "error": "Sandbox not found"}
        if self.client is None:
            logger.warning(
                "SandboxService.execute refused: Docker daemon unavailable — "
                "code was NOT executed (honest failure, issue #446). "
                "Async path execute_in_docker() falls back to the cloud "
                "sandbox provider (E2B) when configured (#1796 ধাপ ৩)."
            )
            return {
                "status": "NOT_EXECUTED",
                "error": "SANDBOX_RUNTIME_UNAVAILABLE",
                "message": (
                    "No Docker runtime is available on this instance, so the code "
                    "was not executed. Use the async execute_in_docker() path, "
                    "which falls back to the configured cloud sandbox provider "
                    "(E2B via E2B_API_KEY) when Docker is unavailable."
                ),
                "sandbox_id": sandbox_id,
            }
        logger.warning(
            "SandboxService.execute is a metadata-only wrapper and does not run "
            "code — use execute_in_docker() for real execution (issue #446)."
        )
        return {
            "status": "NOT_EXECUTED",
            "error": "MOCK_NOT_EXECUTED",
            "message": (
                "This wrapper never executes code. Real execution requires "
                "execute_in_docker() with a healthy Docker daemon."
            ),
            "sandbox_id": sandbox_id,
        }

    def destroy(self, sandbox_id: str) -> bool:
        """Destroy and remove a sandbox instance."""
        if sandbox_id in self.active_sandboxes:
            del self.active_sandboxes[sandbox_id]
            return True
        return False

    def list_sandboxes(self) -> list[dict[str, Any]]:
        """List all active sandbox metadata dicts."""
        return list(self.active_sandboxes.values())

    def get_sandbox(self, sandbox_id: str) -> dict[str, Any] | None:
        """Get sandbox metadata dict if exists."""
        return self.active_sandboxes.get(sandbox_id)

    async def _execute_via_cloud_provider(
        self, code: str, language: str
    ) -> dict[str, Any] | None:
        """Docker অনুপস্থিত হলে configured cloud provider (E2B) দিয়ে চালাও।

        বাংলা (#1796 ধাপ ৩): Render-এ Docker daemon নেই, তাই আগে এই পথ
        সবসময় FAILED দিত — অথচ Infisical prod-এ E2B_API_KEY ছিল। এখন
        registry-র `e2b` provider configured থাকলে সত্যিকারের remote
        execution হয়; unconfigured/unhealthy → None (caller honest FAILED
        দেবে); dispatch-ব্যর্থতা → নিজেই accurate FAILED ফেরত — কখনো
        "no provider configured" মিথ্যা কারণ দেখায় না যখন provider আসলে ছিল।
        """
        try:
            from core.sandbox import SandboxConfig, sandbox_registry

            provider = sandbox_registry.get("e2b")
            if provider is None:
                return None
            if not await provider.health_check():
                logger.info(
                    "Cloud sandbox fallback unavailable: e2b provider not "
                    "configured (set E2B_API_KEY to enable)."
                )
                return None
            config = SandboxConfig(timeout_seconds=self.timeout)
            result = await provider.execute(code, language=language, config=config)
        except Exception as exc:  # noqa: BLE001 - accurate honest FAILED (কারণসহ)
            logger.warning(f"Cloud sandbox fallback failed: {exc}")
            return {
                "status": "FAILED",
                "stdout": "",
                "stderr": (
                    f"Cloud sandbox dispatch failed: {exc} — code was NOT executed."
                ),
                "execution_time_ms": 0,
            }

        return {
            "status": "SUCCESS" if result.success else "FAILED",
            "stdout": result.stdout,
            "stderr": result.stderr,
            "execution_time_ms": result.duration_ms,
            "sandbox_id": result.sandbox_id,
            "provider": provider.provider_name,
        }

    async def execute_in_docker(self, code: str, language: str = "python") -> dict[str, Any]:
        """
        Executes code in an isolated Docker container with strict timeouts
        to prevent infinite loops.

        বাংলা: Docker daemon অনুপস্থিত হলে (যেমন Render free-tier)
        configured cloud provider (E2B) fallback চেষ্টা করে; দুটোই না
        থাকলে honest FAILED — কখনো ভুয়া SUCCESS নয়।
        """
        if not self.client:
            cloud_result = await self._execute_via_cloud_provider(code, language)
            if cloud_result is not None:
                return cloud_result
            return {
                "status": "FAILED",
                "stdout": "",
                "stderr": (
                    "Docker is not running or accessible, and no cloud sandbox "
                    "provider is configured (set E2B_API_KEY to enable the "
                    "E2B fallback). Code was NOT executed."
                ),
                "execution_time_ms": 0,
            }

        logger.info(f"Executing {language} code in Docker Sandbox (timeout: {self.timeout}s)...")

        image = "python:3.11-slim"
        if language != "python":
            return {
                "status": "FAILED",
                "stderr": f"Unsupported language: {language}",
                "execution_time_ms": 0,
            }

        start_time = asyncio.get_running_loop().time()

        try:
            # Run blocking docker call in thread pool to not block asyncio
            loop = asyncio.get_running_loop()

            def run_container():
                return self.client.containers.run(
                    image,
                    command=["python", "-c", code],
                    remove=True,
                    stderr=True,
                    stdout=True,
                    mem_limit="128m",
                    network_mode="none",  # Strict isolation
                    # In python docker SDK, timeout is handled via wait() or similar,
                    # but here we rely on asyncio.wait_for
                )

            # Execute with timeout
            output_bytes = await asyncio.wait_for(
                loop.run_in_executor(None, run_container), timeout=self.timeout
            )

            execution_time = int((asyncio.get_running_loop().time() - start_time) * 1000)

            return {
                "status": "SUCCESS",
                "stdout": (
                    output_bytes.decode("utf-8")
                    if isinstance(output_bytes, bytes)
                    else str(output_bytes)
                ),
                "stderr": "",
                "execution_time_ms": execution_time,
            }

        except TimeoutError:
            logger.error(f"Execution exceeded timeout of {self.timeout}s")
            return {
                "status": "TIMEOUT",
                "stdout": "",
                "stderr": f"Execution exceeded {self.timeout}s timeout.",
                "execution_time_ms": int((asyncio.get_running_loop().time() - start_time) * 1000),
            }
        except ContainerError as e:
            logger.error(f"Container execution error: {e}")
            return {
                "status": "FAILED",
                "stdout": "",
                "stderr": (str(e.stderr.decode("utf-8")) if getattr(e, "stderr", None) else str(e)),
                "execution_time_ms": int((asyncio.get_running_loop().time() - start_time) * 1000),
            }
        except Exception as e:
            logger.error(f"Sandbox execution failed: {e}")
            return {
                "status": "FAILED",
                "stdout": "",
                "stderr": str(e),
                "execution_time_ms": int((asyncio.get_running_loop().time() - start_time) * 1000),
            }


sandbox_service = SandboxService()
