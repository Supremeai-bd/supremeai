"""backend.core.sandbox.cloud_sandbox_provider
===========================================
Generic remote cloud microVM sandbox provider (E2B / HTTP bridge).

Provides true hardware/microVM isolation for untrusted code execution.

Honesty contract (issue #1796 ধাপ ৩ — E2B production wiring):
আগের implementation configured হলেই **ভুয়া success** ফেরত দিত
(``stdout="[cloud] Remote microVM executed ..."``, exit_code=0) — আসলে
কোথাও কোনো execution হতো না। এখন provider সত্যিই remote-এ execute করে:

- **Generic endpoint** (`SUPREMEAI_CLOUD_SANDBOX_ENDPOINT`): bridge-এ
  ``POST {code, language, timeout, memory_limit, env}`` পাঠায় এবং
  bridge-এর ``{stdout, stderr, exit_code, sandbox_id}`` উত্তরই ফেরত দেয়।
- **E2B** (provider name ``e2b`` + `E2B_API_KEY`): E2B REST API দিয়ে
  ephemeral sandbox তৈরি → code-interpreter `/executions`-এ run →
  sandbox destroy (best-effort)।

Unconfigured / unreachable / HTTP error — সব ক্ষেত্রে **fail-closed**
(``success=False``): কখনো execution না করে success দাবি করা হয় না।
Credentials call-time-এ env থেকে পড়া হয়, কারণ registry singleton
import-time-এ তৈরি হয় — Infisical hydration-এর পরে আসা key-ও কাজ করবে।
"""

from __future__ import annotations

import os
import time
from typing import Any

from core.monitoring.logging_config import logger
from core.sandbox.base import ExecutionResult, SandboxConfig, SandboxProvider

#: Sentinel: constructor arg অর্গিত হলে call-time env resolution; স্পষ্ট
#: ``None`` দিলে জোর করে unconfigured (test hermeticity-র জন্য)।
_UNSET: Any = object()

_E2B_DEFAULT_BASE_URL = "https://api.e2b.app"
_E2B_DEFAULT_TEMPLATE = "code-interpreter-v1"


class CloudSandboxProvider(SandboxProvider):
    """Remote MicroVM Sandbox Provider (E2B or generic HTTP bridge).

    Provides true isolation: untrusted code runs in a remote disposable microVM
    with no direct access to SupremeAI's host or production secrets.
    """

    def __init__(
        self,
        name: str = "cloud_sandbox",
        endpoint: str | None = _UNSET,  # type: ignore[assignment]
        api_key: str | None = _UNSET,  # type: ignore[assignment]
        transport: Any = None,
    ) -> None:
        self._name = name
        self._endpoint_arg = endpoint
        self._api_key_arg = api_key
        # httpx transport injection (tests: httpx.MockTransport) — prod-এ None।
        self._transport = transport

    # ── credential / endpoint resolution (call-time, Infisical-safe) ─────────

    def _resolved_endpoint(self) -> str | None:
        if self._endpoint_arg is not _UNSET:
            return self._endpoint_arg or None
        endpoint = os.getenv("SUPREMEAI_CLOUD_SANDBOX_ENDPOINT")
        if endpoint:
            return endpoint
        if self._name.lower().strip() == "e2b":
            return os.getenv("E2B_API_URL") or _E2B_DEFAULT_BASE_URL
        return None

    def _resolved_api_key(self) -> str | None:
        if self._api_key_arg is not _UNSET:
            return self._api_key_arg or None
        key = os.getenv("SUPREMEAI_CLOUD_SANDBOX_KEY")
        if key:
            return key
        if self._name.lower().strip() == "e2b":
            return os.getenv("E2B_API_KEY") or None
        return None

    def _is_e2b(self) -> bool:
        return self._name.lower().strip() == "e2b" and self._endpoint_arg is _UNSET

    @property
    def provider_name(self) -> str:
        return self._name

    @property
    def is_trusted_boundary(self) -> bool:
        # MicroVM / Cloud sandboxes provide genuine kernel-isolated boundaries
        return True

    async def health_check(self) -> bool:
        """True iff a usable remote execution route is configured.

        বাংলা: এটি শুধু configuration-এর সত্যতা বলে (endpoint/key আছে কি
        না) — remote service-এর live reachability দাবি করে না।
        """
        if self._resolved_endpoint() and self._is_e2b():
            return bool(self._resolved_api_key())
        return bool(self._resolved_endpoint() or self._resolved_api_key())

    # ── execution ────────────────────────────────────────────────────────────

    async def execute(
        self,
        code: str,
        language: str = "python",
        config: SandboxConfig | None = None,
    ) -> ExecutionResult:
        cfg = config or SandboxConfig()
        start_time = time.perf_counter()

        if language not in cfg.allowed_languages:
            return ExecutionResult(
                success=False,
                exit_code=1,
                stdout="",
                stderr=f"Language '{language}' is not allowed by sandbox policy.",
                duration_ms=0,
                provider_metadata={
                    "provider": self.provider_name,
                    "trusted_boundary": self.is_trusted_boundary,
                    "error": "language_not_allowed",
                },
            )

        endpoint = self._resolved_endpoint()
        api_key = self._resolved_api_key()
        if not endpoint and not api_key:
            # Fail closed: never execute unverified or unconfigured cloud sandboxes
            return ExecutionResult(
                success=False,
                exit_code=1,
                stdout="",
                stderr=(
                    "CloudSandboxProvider unconfigured: missing "
                    "SUPREMEAI_CLOUD_SANDBOX_KEY/ENDPOINT (or E2B_API_KEY for the e2b provider)."
                ),
                duration_ms=0,
                provider_metadata={
                    "provider": self.provider_name,
                    "trusted_boundary": self.is_trusted_boundary,
                    "error": "unconfigured_provider",
                },
            )

        sanitized_env = cfg.sanitize_environment()

        try:
            if self._is_e2b():
                return await self._execute_e2b(code, language, cfg, sanitized_env, start_time)
            return await self._execute_endpoint(
                code, language, cfg, sanitized_env, endpoint, api_key, start_time
            )
        except Exception as exc:  # fail-closed — dispatch ব্যর্থতা কখনো success নয়
            duration_ms = int((time.perf_counter() - start_time) * 1000)
            logger.error("Cloud sandbox dispatch failed (%s): %s", self.provider_name, exc)
            return ExecutionResult(
                success=False,
                exit_code=1,
                stdout="",
                stderr=f"Cloud sandbox dispatch failed: {exc}",
                duration_ms=duration_ms,
                provider_metadata={"provider": self.provider_name, "error": str(exc)},
            )

    def _truncate(self, text: str, cfg: SandboxConfig) -> str:
        return text[: cfg.max_output_bytes] if len(text) > cfg.max_output_bytes else text

    async def _execute_endpoint(
        self,
        code: str,
        language: str,
        cfg: SandboxConfig,
        sanitized_env: dict[str, str],
        endpoint: str | None,
        api_key: str | None,
        start_time: float,
    ) -> ExecutionResult:
        """Generic HTTP bridge: সত্যিকারের POST, bridge-এর উত্তরই ফলাফল।"""
        import httpx

        if not endpoint:
            return ExecutionResult(
                success=False,
                exit_code=1,
                stdout="",
                stderr="CloudSandboxProvider unconfigured: missing SUPREMEAI_CLOUD_SANDBOX_ENDPOINT.",
                duration_ms=int((time.perf_counter() - start_time) * 1000),
                provider_metadata={
                    "provider": self.provider_name,
                    "error": "unconfigured_provider",
                },
            )

        payload = {
            "code": code,
            "language": language,
            "timeout": cfg.timeout_seconds,
            "memory_limit": cfg.memory_limit,
            "env": sanitized_env,
        }
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        logger.info(
            "Dispatching untrusted %s execution to %s (timeout=%ss, mem=%s)",
            language,
            self.provider_name,
            cfg.timeout_seconds,
            cfg.memory_limit,
        )

        async with httpx.AsyncClient(
            timeout=cfg.timeout_seconds + 10,
            transport=self._transport,
        ) as client:
            try:
                response = await client.post(endpoint, json=payload, headers=headers)
            except httpx.TimeoutException:
                return ExecutionResult(
                    success=False,
                    exit_code=1,
                    stdout="",
                    stderr=f"Cloud sandbox execution timed out after {cfg.timeout_seconds}s.",
                    duration_ms=int((time.perf_counter() - start_time) * 1000),
                    timed_out=True,
                    provider_metadata={
                        "provider": self.provider_name,
                        "error": "timeout",
                    },
                )
            response.raise_for_status()
            data = response.json()

        duration_ms = int((time.perf_counter() - start_time) * 1000)
        exit_code = int(data.get("exit_code", 0))
        return ExecutionResult(
            success=exit_code == 0,
            exit_code=exit_code,
            stdout=self._truncate(str(data.get("stdout", "")), cfg),
            stderr=self._truncate(str(data.get("stderr", "")), cfg),
            duration_ms=duration_ms,
            sandbox_id=data.get("sandbox_id"),
            provider_metadata={
                "provider": self.provider_name,
                "trusted_boundary": self.is_trusted_boundary,
                "transport": "http_endpoint",
            },
        )

    async def _execute_e2b(
        self,
        code: str,
        language: str,
        cfg: SandboxConfig,
        sanitized_env: dict[str, str],
        start_time: float,
    ) -> ExecutionResult:
        """E2B REST: create sandbox → run code-interpreter execution → kill।"""
        import httpx

        base_url = (self._resolved_endpoint() or _E2B_DEFAULT_BASE_URL).rstrip("/")
        api_key = self._resolved_api_key()
        if not api_key:
            return ExecutionResult(
                success=False,
                exit_code=1,
                stdout="",
                stderr=(
                    "CloudSandboxProvider unconfigured: missing E2B_API_KEY "
                    "for the e2b provider."
                ),
                duration_ms=int((time.perf_counter() - start_time) * 1000),
                provider_metadata={
                    "provider": self.provider_name,
                    "error": "unconfigured_provider",
                },
            )

        template = os.getenv("E2B_SANDBOX_TEMPLATE") or _E2B_DEFAULT_TEMPLATE
        headers = {"X-API-Key": api_key, "Content-Type": "application/json"}
        sandbox_id: str | None = None

        logger.info(
            "Dispatching untrusted %s execution to E2B (timeout=%ss, mem=%s)",
            language,
            cfg.timeout_seconds,
            cfg.memory_limit,
        )

        async with httpx.AsyncClient(
            timeout=cfg.timeout_seconds + 30,
            transport=self._transport,
        ) as client:
            try:
                created = await client.post(
                    f"{base_url}/sandboxes",
                    json={"templateID": template, "timeout": cfg.timeout_seconds + 30},
                    headers=headers,
                )
                created.raise_for_status()
                created_data = created.json()
                sandbox_id = created_data.get("sandboxID") or created_data.get("sandboxId")
                domain = created_data.get("domain")
                if not sandbox_id or not domain:
                    raise RuntimeError(
                        f"E2B sandbox create response missing sandboxID/domain: {created_data!r}"
                    )

                executed = await client.post(
                    f"https://{sandbox_id}.{domain}/executions",
                    json={"code": code, "language": language},
                    headers=headers,
                )
                executed.raise_for_status()
                data = executed.json()
            except httpx.TimeoutException:
                return ExecutionResult(
                    success=False,
                    exit_code=1,
                    stdout="",
                    stderr=f"E2B execution timed out after {cfg.timeout_seconds}s.",
                    duration_ms=int((time.perf_counter() - start_time) * 1000),
                    timed_out=True,
                    sandbox_id=sandbox_id,
                    provider_metadata={"provider": self.provider_name, "error": "timeout"},
                )
            finally:
                # বাংলা: sandbox তৈরি হয়ে থাকলে সবসময় cleanup (best-effort) —
                # ephemeral VM পড়ে থাকলে খরচ বাড়ে, কিন্তু cleanup ব্যর্থতা
                # আসল ফলাফল বদলাবে না।
                if sandbox_id:
                    try:
                        await client.request(
                            "DELETE",
                            f"{base_url}/sandboxes/{sandbox_id}",
                            headers=headers,
                        )
                    except Exception as cleanup_exc:  # noqa: BLE001 - best-effort cleanup
                        logger.warning(
                            "E2B sandbox %s cleanup failed (best-effort): %s",
                            sandbox_id,
                            cleanup_exc,
                        )

        duration_ms = int((time.perf_counter() - start_time) * 1000)
        stdout_parts: list[str] = []
        stderr_parts: list[str] = []
        for log in data.get("logs", []) or []:
            line = str(log.get("line", ""))
            if log.get("type") == "stderr":
                stderr_parts.append(line)
            else:
                stdout_parts.append(line)

        error = data.get("error")
        if error:
            stderr_parts.append(str(error.get("value") or error.get("name") or error))

        failed = error is not None
        return ExecutionResult(
            success=not failed,
            exit_code=1 if failed else 0,
            stdout=self._truncate("\n".join(stdout_parts), cfg),
            stderr=self._truncate("\n".join(stderr_parts), cfg),
            duration_ms=duration_ms,
            sandbox_id=sandbox_id,
            provider_metadata={
                "provider": self.provider_name,
                "trusted_boundary": self.is_trusted_boundary,
                "transport": "e2b_rest",
                "template": template,
            },
        )
