"""
SupremeAI Core Agent Tools
বাংলা মন্তব্য: এই মডিউলে AI এজেন্টের তিনটি মূল টুল রয়েছে।
আগে এগুলো সম্পূর্ণ mock/hardcoded ছিল — এখন সম্পূর্ণ production-ready রিয়েল ইমপ্লিমেন্টেশন।
"""

import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import httpx
from core.config import settings
from core.monitoring.logging_config import logger
from core.tower_tool_response import parse_tower_response


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# ১. Database Search Tool — Supabase REST API
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
async def search_database(query: str) -> str:
    """
    Supabase PostgreSQL-এ full-text search করে।
    বাংলা মন্তব্য: আগে hardcoded "Found 3 matching records" রিটার্ন করা হতো।
    এখন Supabase REST API-এ আসল কোয়েরি পাঠানো হয় এবং সত্যিকারের রেজাল্ট ফেরত দেওয়া হয়।
    Use: ইউজার historical tasks, project records বা user data জিজ্ঞেস করলে।
    """
    logger.info(f"🔍 [TOOL] Searching Supabase for: {query!r}")

    supabase_url = settings.supabase_url
    supabase_key = os.getenv("SUPABASE_KEY", "")

    if not supabase_url or not supabase_key:
        logger.warning("Supabase credentials missing — cannot perform real DB search.")
        return "Database search unavailable: SUPABASE_URL/SUPABASE_KEY not configured."

    # বাংলা মন্তব্য: Supabase REST ilike দিয়ে case-insensitive full-text match
    headers = {
        "apikey": supabase_key,
        "Authorization": f"Bearer {supabase_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    results: list[dict[str, Any]] = []
    tables_to_search = ["tasks", "messages", "projects"]

    async with httpx.AsyncClient(timeout=15.0) as client:
        for table in tables_to_search:
            try:
                url = f"{supabase_url}/rest/v1/{table}"
                params = {
                    "select": "*",
                    "or": f"(title.ilike.*{query}*,description.ilike.*{query}*,content.ilike.*{query}*)",
                    "limit": "10",
                }
                resp = await client.get(url, headers=headers, params=params)
                if resp.status_code == 200:
                    data = resp.json()
                    if isinstance(data, list) and data:
                        results.extend([{"table": table, **row} for row in data[:5]])
                elif resp.status_code == 404:
                    # বাংলা মন্তব্য: টেবিল না থাকলে শান্তভাবে এড়িয়ে যাও
                    pass
                else:
                    logger.debug(f"Table '{table}' search returned HTTP {resp.status_code}")
            except httpx.RequestError as exc:
                logger.warning(f"Supabase search error for table '{table}': {exc}")

    if not results:
        return f"No records found matching '{query}' in database."

    # বাংলা মন্তব্য: রেজাল্ট ফরম্যাট করে স্ট্রিং হিসেবে রিটার্ন
    summary_lines = [f"Found {len(results)} record(s) matching '{query}':"]
    for i, row in enumerate(results[:10], 1):
        table_name = row.pop("table", "unknown")
        row_id = row.get("id", row.get("uuid", "N/A"))
        title = row.get("title", row.get("name", row.get("content", str(row))[:80]))
        summary_lines.append(f"  {i}. [{table_name}] ID={row_id}: {title}")

    return "\n".join(summary_lines)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# ২. System Health Tool — psutil + Redis + DB
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def check_system_health() -> str:
    """
    রিয়েল সিস্টেম স্বাস্থ্য পরীক্ষা করে: CPU, RAM, Redis, Supabase DB।
    বাংলা মন্তব্য: আগে hardcoded "CPU: 12%, RAM: 45%" রিটার্ন হতো।
    এখন psutil দিয়ে আসল CPU/RAM পড়া হয় এবং Redis ও DB ping করা হয়।
    Use: সিস্টেম স্ট্যাটাস, ডাউনটাইম বা পারফরম্যান্স সম্পর্কে জিজ্ঞেস করলে।
    """
    logger.info("🩺 [TOOL] Checking real system health...")
    health: dict[str, Any] = {}

    # ── CPU & RAM (psutil) ──────────────────────────
    try:
        import psutil

        cpu_pct = psutil.cpu_percent(interval=0.5)
        mem = psutil.virtual_memory()
        disk = psutil.disk_usage("/")
        health["cpu_percent"] = cpu_pct
        health["ram_used_pct"] = mem.percent
        health["ram_available_gb"] = round(mem.available / (1024**3), 2)
        health["disk_used_pct"] = disk.percent
    except ImportError:
        health["cpu_percent"] = "psutil_not_installed"
        health["ram_used_pct"] = "psutil_not_installed"
    except Exception as exc:
        health["system_error"] = str(exc)

    # ── Redis Ping ──────────────────────────────────
    redis_url = os.getenv("REDIS_URL") or os.getenv("UPSTASH_REDIS_URL", "")
    if redis_url:
        try:
            import redis as redis_lib

            r = redis_lib.from_url(redis_url, socket_connect_timeout=3, socket_timeout=3)
            r.ping()
            health["redis"] = "ONLINE"
            info = r.info("memory")
            health["redis_used_memory_mb"] = round(info.get("used_memory", 0) / (1024**2), 2)
        except Exception as exc:
            health["redis"] = f"OFFLINE ({exc})"
    else:
        health["redis"] = "NOT_CONFIGURED"

    # ── Supabase DB Ping ────────────────────────────
    supabase_url = settings.supabase_url
    supabase_key = os.getenv("SUPABASE_KEY", "")
    if supabase_url and supabase_key:
        try:
            resp = httpx.get(
                f"{supabase_url}/rest/v1/",
                headers={"apikey": supabase_key, "Authorization": f"Bearer {supabase_key}"},
                timeout=5.0,
            )
            health["database"] = (
                "ONLINE" if resp.status_code < 500 else f"ERROR ({resp.status_code})"
            )
        except Exception as exc:
            health["database"] = f"OFFLINE ({exc})"
    else:
        health["database"] = "NOT_CONFIGURED"

    # ── Format output ───────────────────────────────
    redis_ok = health.get("redis") == "ONLINE"
    db_ok = "ONLINE" in str(health.get("database", ""))
    status = "ONLINE" if redis_ok and db_ok else "DEGRADED"

    lines = [
        f"System Status: {status}",
        f"CPU: {health.get('cpu_percent', 'N/A')}%",
        f"RAM Used: {health.get('ram_used_pct', 'N/A')}% (Available: {health.get('ram_available_gb', 'N/A')} GB)",
        f"Disk: {health.get('disk_used_pct', 'N/A')}% used",
        f"Redis: {health.get('redis', 'N/A')}",
        f"Database: {health.get('database', 'N/A')}",
    ]
    if "redis_used_memory_mb" in health:
        lines.append(f"Redis Memory: {health['redis_used_memory_mb']} MB")
    return " | ".join(lines)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# ৩. Execute Code Tool — Real DockerSandbox
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def _render_execution_result(result: dict[str, Any], mode: str | None = None) -> str:
    """run/provider ফলাফল → টুল উত্তর (local ও cloud দুই পথের একমাত্র rendering)।"""
    if result.get("success"):
        output = str(result.get("stdout", "")).strip()
        stderr = str(result.get("stderr", "")).strip()
        if mode is None:
            mode = "simulated" if result.get("simulated") else "docker"
        response = f"[{mode.upper()}] Execution successful."
        if output:
            response += f"\nOutput:\n{output}"
        if stderr:
            response += f"\nStderr:\n{stderr}"
        return response
    return f"Execution failed: {result.get('error', 'Unknown error')}"


async def _run_local_execution(sandbox: Any, code: str) -> str:
    """DockerSandbox.run_secure — to_thread-এ event loop ব্লক ছাড়া।"""
    try:
        # Security Fix: run_secure() কোড temp file-এ লেখে read-only mount করে —
        # "python -c" shell string-এ LLM code বসানো command-injection risk এড়াতে।
        result = await asyncio.to_thread(sandbox.run_secure, code, timeout=30)
    except Exception as exc:
        logger.error(f"Code execution error: {exc}")
        return f"Execution error: {exc}"
    return _render_execution_result(result)


async def _execute_python_via_cloud(code: str) -> str | None:
    """#1796 ধাপ ৩: Docker না থাকলে configured cloud (E2B) provider-ে dispatch।

    ফেরত ``None`` মানে cloud unconfigured/unhealthy — caller legacy path-এ
    যায় (dev-local subprocess / production honest refusal)। কোড যাওয়ার আগে
    AST + firewall gate host-এই চলে: model-generated code কখনো ungated
    remote-এ পৌঁছায় না, আর configured-but-failed অবস্থায় সৎ failure ফেরত হয়।
    """
    import core.sandbox as sandbox_pkg

    provider = sandbox_pkg.sandbox_registry.get("e2b")
    if provider is None or not await provider.health_check():
        return None  # unconfigured — caller-এর legacy fallback সিদ্ধান্ত নিবে

    # Gate 1: AST — os/subprocess/eval/exec block, math-জাতীয় safe import allow
    from core.security.scanning.ast_scanner import validate_code_for_sandbox

    is_safe, reason = validate_code_for_sandbox(code)
    if not is_safe:
        return f"Execution blocked by sandbox policy: {reason}"

    # Gate 2: destructive-shell firewall (docker_sandbox.run_secure-এর সমান)
    lowered = code.lower()
    if any(kw in lowered for kw in ("rm -rf", "mkfs", "dd if=", "shutdown", "reboot")):
        return "Execution blocked: Security Firewall — forbidden patterns in code."

    # সেবা-স্তরের fallback chain (Docker retry → cloud) ও সেরা rendering ব্যবহার
    from core.services.sandbox_service import sandbox_service

    outcome = await sandbox_service.execute_in_docker(code, language="python")
    label = str(outcome.get("provider") or "cloud").lower()
    if outcome.get("status") == "SUCCESS":
        return _render_execution_result(
            {
                "success": True,
                "stdout": outcome.get("stdout") or "",
                "stderr": outcome.get("stderr") or "",
            },
            mode=label,
        )
    detail = (
        outcome.get("stderr")
        or outcome.get("message")
        or outcome.get("error")
        or "unknown error"
    )
    return f"Execution failed: {detail}"


async def execute_python_code(code: str) -> str:
    """
    DockerSandbox-এ নিরাপদভাবে Python code চালায়; Docker না থাকলে (#1796 ধাপ ৩)
    configured E2B cloud provider-এ; দুটোই না থাকলে legacy dev-local subprocess
    অথবা production honest refusal — কোনো অবস্থায় ভুয়া success নয়।
    Use: ইউজার explicitly code run বা complex math calculate করতে বললে।
    """
    logger.info(f"⚙️ [TOOL] Executing Python code in sandbox (length={len(code)} chars)")

    sandbox = None
    try:
        from core.tools.devops.docker_sandbox import DockerSandbox

        # constructor `docker info` চালায় — তাই to_thread-এ (loop ব্লক নয়)।
        sandbox = await asyncio.to_thread(DockerSandbox, image="python:3.11-slim")
    except ImportError:
        logger.warning("DockerSandbox module not available — cloud fallback will be tried.")

    if sandbox is not None and sandbox.docker_available:
        return await _run_local_execution(sandbox, code)

    # Render-এর মতো Docker নেই → #1796 ধাপ ৩: configured cloud (E2B) dispatch
    cloud_response = await _execute_python_via_cloud(code)
    if cloud_response is not None:
        return cloud_response

    # Cloud unconfigured → আগের আচরণ অক্ষত: dev-local subprocess / prod refusal
    if sandbox is not None:
        return await _run_local_execution(sandbox, code)
    return "Code execution unavailable: DockerSandbox module not found."


# ── R1 Sandbox Lane (২০২৬-১২-৩০) ─────────────────────────────
# বাংলা: raw execute (R5, Docker/E2B, approval ছাড়া chat-এ unavailable) থেকে
# আলাদা confined lane — এজেন্ট নিজের লেখা কোড চালিয়ে test করতে পারে।
# Policy: tool_provider_action sandbox_execute → agent_tools/sandbox_execute = R1।
# সৎ সীমা: LocalSandboxRunner process-local policy enforcement (cwd-জেল +
# env-scrub + dangerous-pattern screen + timeout + output cap)। OS-স্তরের
# network/process confinement নয় — সেটা Docker/E2B provider-এর কাজ (R5 পথ)।
# বাংলা (২০২৬-১২-৩০, P1-8): production-এ lane এখন Docker→E2B chain ডিফল্ট
# (_sandbox_lane_mode); local শুধু dev/opt-in fallback — কোন পথে চলল তা
# output-এর isolation= লাইনে স্পষ্ট (docker|e2b|process-local)।
# Kill-switch: SUPREMEAI_SANDBOX_LANE_DISABLED=1 সঙ্গে সঙ্গে lane বন্ধ করে।
_SANDBOX_LANE_MAX_TIMEOUT_S = 60.0
_SANDBOX_LANE_MAX_CODE_CHARS = 20_000


def _sandbox_lane_root() -> Path:
    env_root = os.getenv("SUPREMEAI_SANDBOX_ROOT", "").strip()
    if env_root:
        return Path(env_root).expanduser().resolve()
    return (_WORKSPACE_ROOT / ".sandbox-lane").resolve()


def _sandbox_lane_mode() -> str:
    """Lane নির্বাচন (plan P1-8): স্পষ্ট env > production chain > local।

    ``SUPREMEAI_SANDBOX_PROVIDER`` (docker|e2b|codesandbox|local) থাকলে সেটাই;
    নইলে production-এ Docker→cloud chain, dev-এ process-local। কোনো পথেই
    lane মিথ্যা দাবি করে না — output-এ সবসময় ``isolation=`` লেবেল থাকে।
    """
    explicit = os.getenv("SUPREMEAI_SANDBOX_PROVIDER", "").strip().lower()
    if explicit:
        return explicit
    try:
        from core.degraded_mode import is_production

        if is_production():
            return "production"
    except Exception:
        logger.debug("_sandbox_env_mode: is_production probe failed; defaulting to local", exc_info=True)
    return "local"


def _sandbox_gate_code(code: str) -> str | None:
    """Remote/docker dispatch-এর আগের host-side gate (cloud পথের সমান): AST + firewall।"""
    try:
        from core.security.scanning.ast_scanner import validate_code_for_sandbox

        is_safe, reason = validate_code_for_sandbox(code)
        if not is_safe:
            return f"Execution blocked by sandbox policy: {reason}"
    except Exception:
        return "Execution blocked: sandbox validator unavailable."
    lowered = code.lower()
    if any(kw in lowered for kw in ("rm -rf", "mkfs", "dd if=", "shutdown", "reboot")):
        return "Execution blocked: Security Firewall — forbidden patterns in code."
    return None


def _format_sandbox_lane_result(
    isolation: str, stdout: str, stderr: str, exit_code: int, error: str | None = None
) -> str:
    parts = [f"isolation={isolation}", f"exit_code={exit_code}"]
    if stdout:
        parts.append(f"stdout:\n{stdout}")
    if stderr:
        parts.append(f"stderr:\n{stderr}")
    if error:
        parts.append(f"error: {error}")
    return "\n".join(parts)


async def _sandbox_execute_via_docker(code: str, timeout_s: float) -> str | None:
    """Docker lane (execute_python_code-এর একই DockerSandbox)। None = docker অনুপলব্ধ।"""
    try:
        from core.tools.devops.docker_sandbox import DockerSandbox

        sandbox = await asyncio.to_thread(DockerSandbox, image="python:3.11-slim")
    except Exception:
        return None
    if sandbox is None or not getattr(sandbox, "docker_available", False):
        return None
    try:
        result = await asyncio.to_thread(sandbox.run_secure, code, int(max(1, timeout_s)))
    except Exception as exc:
        logger.warning(f"sandbox_execute docker lane failed: {exc}")
        return None
    if not isinstance(result, dict):
        return None
    success = bool(result.get("success"))
    return _format_sandbox_lane_result(
        "docker",
        str(result.get("stdout") or ""),
        str(result.get("stderr") or ""),
        0 if success else 1,
        (str(result.get("error") or "") or None) if not success else None,
    )


async def _sandbox_execute_via_cloud_provider(
    code: str, timeout_s: float, lane: str
) -> str | None:
    """Registry cloud provider (e2b/codesandbox) lane। None = unconfigured/unhealthy।"""
    try:
        import core.sandbox as sandbox_pkg
        from core.sandbox.base import SandboxConfig

        provider = sandbox_pkg.sandbox_registry.get(lane)
        if provider is None or not await provider.health_check():
            return None
        result = await provider.execute(
            code,
            language="python",
            config=SandboxConfig(timeout_seconds=int(max(1, timeout_s))),
        )
    except Exception as exc:
        logger.warning(f"sandbox_execute cloud lane ({lane}) failed: {exc}")
        return None
    return _format_sandbox_lane_result(
        provider.provider_name,
        result.stdout or "",
        result.stderr or "",
        result.exit_code,
    )


async def _sandbox_execute_routed(code: str, timeout_s: float, mode: str) -> str | None:
    """Docker/cloud dispatch: gate → lane chain। None = সব lane অনুপলব্ধ।"""
    blocked = _sandbox_gate_code(code)
    if blocked is not None:
        return blocked
    candidates = ["docker", "e2b"] if mode == "production" else [mode]
    for lane in candidates:
        if lane == "docker":
            rendered = await _sandbox_execute_via_docker(code, timeout_s)
        elif lane in ("e2b", "codesandbox"):
            rendered = await _sandbox_execute_via_cloud_provider(code, timeout_s, lane)
        else:
            rendered = None
        if rendered is not None:
            return rendered
    return None


async def sandbox_execute(code: str, timeout_s: float = 30.0) -> str:
    """Run agent-written Python in the R1 confined lane (LocalSandboxRunner).

    Workspace-write tier inside a dedicated sandbox root: environment is
    scrubbed to a minimal allowlist (no secrets leak into guest code), cwd is
    jailed to the sandbox root, dangerous argv patterns are screened, and
    output/time are capped. Use this to execute and self-test generated code;
    production-grade execution (Docker/E2B) remains ``execute_python_code`` (R5).
    """
    if os.getenv("SUPREMEAI_SANDBOX_LANE_DISABLED", "").strip().lower() in (
        "1", "true", "yes",
    ):
        return "Refused: sandbox lane disabled (SUPREMEAI_SANDBOX_LANE_DISABLED)."
    if not code or not code.strip():
        return "Refused: code is required."
    if len(code) > _SANDBOX_LANE_MAX_CODE_CHARS:
        return f"Refused: code exceeds {_SANDBOX_LANE_MAX_CODE_CHARS} chars limit."
    try:
        timeout = max(1.0, min(float(timeout_s or 30.0), _SANDBOX_LANE_MAX_TIMEOUT_S))
    except (TypeError, ValueError):
        timeout = 30.0
    # বাংলা (২০২৬-১২-৩০, plan P1-8): production-এ Docker/cloud lane ডিফল্ট;
    # local শুধু dev-এ (বা operator-এর স্পষ্ট opt-in fallback)। স্পষ্ট
    # SUPREMEAI_SANDBOX_PROVIDER হলে সেটাই — অনুপলব্ধ হলে নীরব fallback নয়।
    mode = _sandbox_lane_mode()
    if mode != "local":
        routed = await _sandbox_execute_routed(code, timeout, mode)
        if routed is not None:
            logger.info(f"🧪 [TOOL] sandbox_execute via {mode} lane (timeout={timeout}s, {len(code)} chars)")
            return routed
        if mode == "production":
            if os.getenv("SUPREMEAI_SANDBOX_ALLOW_LOCAL_FALLBACK", "").strip().lower() in (
                "1", "true", "yes",
            ):
                logger.warning(
                    "sandbox_execute: production Docker/cloud lanes unavailable — "
                    "operator-enabled process-local fallback (SUPREMEAI_SANDBOX_ALLOW_LOCAL_FALLBACK=1)."
                )
            else:
                return (
                    "Refused: production sandbox lanes unavailable (no Docker daemon and no healthy cloud provider). "
                    "Process-local fallback stays disabled in production; set SUPREMEAI_SANDBOX_ALLOW_LOCAL_FALLBACK=1 to allow it explicitly."
                )
        else:
            return (
                f"Refused: requested sandbox provider '{mode}' is unavailable or unconfigured "
                "(SUPREMEAI_SANDBOX_PROVIDER)."
            )
    try:
        from core.policy.capability_seam import SandboxTier
        from core.sandbox.runner import LocalSandboxRunner, SandboxViolation
    except ImportError as exc:
        return f"Sandbox lane unavailable: runner module missing ({exc})."

    root = _sandbox_lane_root()
    root.mkdir(parents=True, exist_ok=True)
    script = root / "guest.py"
    script.write_text(code, encoding="utf-8")
    runner = LocalSandboxRunner(root)
    argv = [sys.executable, "-I", str(script)]
    logger.info(f"🧪 [TOOL] sandbox_execute (timeout={timeout}s, {len(code)} chars)")
    try:
        result = await asyncio.to_thread(
            runner.run, argv, SandboxTier.WORKSPACE_WRITE, root, timeout,
        )
    except SandboxViolation as exc:
        return f"Refused by sandbox policy: {exc}"
    except subprocess.TimeoutExpired:
        return f"Sandbox execution timed out after {timeout:.0f}s (killed)."
    except Exception as exc:  # fail-honest: ভুয়া success কখনোই নয়
        return f"Sandbox execution failed: {exc}"
    # সৎ লেবেল: এই পথ process-local policy enforcement (OS confinement নয়)।
    parts = ["isolation=process-local", f"exit_code={result.returncode}"]
    if result.stdout:
        parts.append(f"stdout:\n{result.stdout}")
    if result.stderr:
        parts.append(f"stderr:\n{result.stderr}")
    return "\n".join(parts)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# সব টুলের তালিকা — AI-কে দেওয়া হবে
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# ৪. MCP Control Tower Bridge — chat agent → Tower tools
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# বাংলা: এই তিনটি টুল chat agent-কে MCP Control Tower-এর ~৯০–১৭০টি টুলের সাথে
# যুক্ত করে — আলাদা টুল লিখতে হয় না। Tower-এর নিজস্ব progressive disclosure
# (tower_catalog / tower_describe / tower_invoke) ব্যবহার করি। নিরাপত্তা: invoke
# সবসময় confirm=False পাঠায় (ডেস্ট্রাকটিভ টুল Tower-এর নিয়মেই রিফিউজ করে), আর
# সন্দেহজনক নাম-ফ্র্যাগমেন্ট ও মেটা-টুল রিকার্শন আমরাই আগেই রিফিউজ করি।

_TOWER_URL_ENV = ("RENDER_MCP_URL", "MCP_TOWER_URL")
_TOWER_TOKEN_ENV = ("MCP_TOWER_TOKEN", "MCP_API_KEY")
_TOWER_DESTRUCTIVE_FRAGMENTS = (
    "restart", "deploy", "delete", "drop", "suspend", "kill", "flushall",
    "purge", "reset", "destroy", "revoke", "remove", "wipe", "hard_reset",
    # বাংলা (২০২৬-১২-৩০): merge/rollback — chat-এ approval পথ নেই, তাই bridge-স্তরেই
    # block। github.merge_pr ও render.rollback শুধু admin HITL flow-এ (Tier R2);
    # agent PR খুলতে (create_pr, R1) ও rollback-এর তথ্য দেখতে (list_deploys, R0) পারে।
    "merge", "rollback",
)
_TOWER_META_TOOLS = {"tower_catalog", "tower_describe", "tower_invoke"}

# বাংলা (২০২৬-১২-৩০): bridge-এর একমাত্র argument-aware ব্যতিক্রম — agent-namespace
# branch-এ github.delete_file। Tower টুলের নিজের governance (pushFileHitlReasons)
# foreign branch-এ HITL দেয়, তাই bridge branch-এর নামমাত্র যাচাই করে পাস করে;
# আসল সুরক্ষা টুল-স্তরেই (bridge-কে বাইপাস করে Tower-সরাসরি কলেও প্রযোজ্য)।
# Prefix তালিকা integrations.tools.ts PUSH_FILE_AUTONOMOUS_BRANCH_PREFIXES-এর সমকক্ষ।
_AGENT_NAMESPACE_PREFIXES = (
    "agent/", "bridge/", "feature/", "chore/", "fix/", "docs/", "refactor/",
)


def _is_agent_namespace_delete(tool: str, arguments: dict | None) -> bool:
    if tool.lower() not in ("github.delete_file", "github_delete_file"):
        return False
    branch = str((arguments or {}).get("branch") or "").strip().lower()
    if branch.startswith("refs/heads/"):
        branch = branch[len("refs/heads/"):]
    return any(branch.startswith(p) for p in _AGENT_NAMESPACE_PREFIXES)


def _is_deploy_preview(tool: str, arguments: dict | None) -> bool:
    """Argument-aware ব্যতিক্রম (plan P1-6): action.render_deploy dry_run preview।

    কঠোর শর্ত: ``dry_run is True`` (string "true" নয়), arguments-এ confirm=True
    নেই, overrideRequestId নেই (approval smuggling বন্ধ)। Tower dry_run কিছুই
    execute করে না — live service/deploy সারসংক্ষেপ ফেরত দেয় (agent+ স্তরে);
    execute এখনো fragment-block + Tower R2 HITL-এই থাকে।
    """
    if tool.lower() not in ("action.render_deploy", "action_render_deploy"):
        return False
    args = arguments or {}
    return (
        args.get("dry_run") is True
        and args.get("confirm") is not True
        and not args.get("overrideRequestId")
    )


async def _call_tower_tool(name: str, arguments: dict | None = None) -> dict:
    """Streamable-HTTP MCP handshake + tools/call against the Control Tower.

    Mirrors ``core.api.routes.mcp_tower._call_tower_tool`` but is self-contained
    (no circular import). Raises ``RuntimeError`` with a friendly message on any
    transport or Tower failure; never lets a raw exception escape to the model.
    """
    url = ""
    for env in _TOWER_URL_ENV:
        url = os.getenv(env, "").strip()
        if url:
            break
    if not url:
        raise RuntimeError(
            "MCP Tower URL not configured (set RENDER_MCP_URL or MCP_TOWER_URL)"
        )
    url = url.rstrip("/")
    if not url.endswith("/mcp"):
        url += "/mcp"

    token = ""
    for env in _TOWER_TOKEN_ENV:
        token = os.getenv(env, "").strip()
        if token:
            break

    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json,text/event-stream",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    async with httpx.AsyncClient(timeout=30.0) as client:
        init = await client.post(
            url,
            json={
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18", "capabilities": {},
                    "clientInfo": {"name": "supremeai-agent-bridge", "version": "1.0.0"},
                },
            },
            headers=headers,
        )
        init.raise_for_status()
        session = init.headers.get("mcp-session-id")
        if session:
            headers["mcp-session-id"] = session
        try:
            notify = await client.post(
                url,
                json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                headers=headers,
            )
            notify.raise_for_status()
        except httpx.HTTPError as exc:
            raise RuntimeError("Tower initialization failed") from exc

        call = await client.post(
            url,
            json={
                "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": name, "arguments": arguments or {}},
            },
            headers=headers,
        )
        call.raise_for_status()

    # SSE/JSON parse + fail-closed unwrap — shared with the Core proxy route
    # (core/tower_tool_response.py); TowerResponseError is a RuntimeError, so the
    # bridge's fail-closed contract is unchanged.
    return parse_tower_response(call)


def _format_tower_result(result: dict, limit: int = 8000) -> str:
    """Compact, truncated stringification of a Tower tool result."""
    text = json.dumps(result, ensure_ascii=False, default=str)
    if len(text) > limit:
        text = text[:limit] + f"... [truncated, {len(text) - limit} chars omitted]"
    return text


async def mcp_tower_catalog(query: str = "", category: str = "") -> str:
    """Searchable index of Tower tools the caller may actually call (read-only).

    Progressive disclosure: instead of dumping ~170 tool schemas into context, the
    agent calls this to discover relevant tools, then ``mcp_tower_describe`` for
    the exact contract, then ``mcp_tower_invoke`` to run one.
    """
    logger.info(f"[TOWER] catalog query={query!r} category={category!r}")
    args: dict = {}
    if query:
        args["query"] = query
    if category:
        args["category"] = category
    try:
        result = await _call_tower_tool("tower_catalog", args)
    except RuntimeError as exc:
        return f"Tower catalog unavailable: {exc}"
    return _format_tower_result(result)


async def mcp_tower_describe(tool: str) -> str:
    """Return the exact parameter contract + risk of ONE Tower tool (read-only)."""
    logger.info(f"[TOWER] describe {tool!r}")
    if not tool or tool in _TOWER_META_TOOLS:
        return f"Refused: cannot describe meta-tool '{tool}' through the agent bridge."
    try:
        result = await _call_tower_tool("tower_describe", {"tool": tool})
    except RuntimeError as exc:
        return f"Tower describe unavailable: {exc}"
    return _format_tower_result(result)


async def mcp_tower_invoke(tool: str, arguments: dict | None = None, confirm: bool = False) -> str:
    """Invoke ONE Tower tool through the governed agent bridge (the agent's Tower key).

    Safety (fail-closed):
      * meta-tool recursion (tower_catalog/describe/invoke) is refused;
      * ``confirm`` is NEVER forwarded — destructive Tower tools require an
        admin/human approval path the chat agent does not have;
      * target names containing destructive fragments are refused up front.
    The Tower itself also refuses destructive tools without confirm, so this is
    belt-and-suspenders. Non-destructive Tower tools run autonomously.
    """
    logger.info(f"[TOWER] invoke {tool!r}")
    if not tool:
        return "Refused: 'tool' is required."
    if tool in _TOWER_META_TOOLS:
        return "Refused: cannot invoke the Tower meta-tools through the agent bridge (no meta-recursion)."
    if confirm:
        return "Refused: the agent bridge never forwards 'confirm: true'. Destructive Tower tools require an admin/human approval flow."
    low = tool.lower()
    if any(frag in low for frag in _TOWER_DESTRUCTIVE_FRAGMENTS):
        # বাংলা: agent-namespace delete_file + deploy dry_run preview — দুটি
        # argument-aware ব্যতিক্রম (উপরে helpers); অন্য সব fragment
        # (merge/rollback/deploy-execute/...) আগের মতোই fail-closed block।
        if not (_is_agent_namespace_delete(tool, arguments) or _is_deploy_preview(tool, arguments)):
            return (
                f"Refused: target tool '{tool}' looks destructive and is blocked by the "
                "agent bridge (fail-closed). Route through an admin approval flow."
            )
    # বাংলা (#2374 MCP credentials): Tower-এর আগে DB-backed tenant/category যাচাই।
    # fail-closed: owner/tenant না থাকলে, নিষ্ক্রিয় হলে, বা DB না পেলে কল যায় না।
    from core.mcp_runtime.tower_authz import TowerAuthzDenied, authorize_tower_invoke

    try:
        await authorize_tower_invoke(CURRENT_TOOL_OWNER.get() or "", tool)
    except TowerAuthzDenied as exc:
        return f"Refused: {exc}"
    except Exception as exc:
        logger.warning("[TOWER-AUTHZ] authorization unavailable (%s)", type(exc).__name__)
        return "Refused: Tower authorization is unavailable; the call was not forwarded."
    try:
        result = await _call_tower_tool(
            "tower_invoke",
            {"tool": tool, "arguments": arguments or {}, "confirm": False},
        )
    except RuntimeError as exc:
        return f"Tower invocation failed: {exc}"
    return _format_tower_result(result)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# ৫. Local Agent Data Tools — supabase/read/file/memory/task/approval
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# বাংলা: এই টুলগুলো এজেন্টকে রিড/রাইট ও প্ল্যানিং ক্ষমতা দেয়। সবই fail-closed
# ও পাথ-গার্ডেড; লোকাল JSONL স্টোর বা Supabase REST ব্যবহার করে, নিরাপদ।

def _agent_data_dir() -> Path:
    """Root for the agent's local JSONL stores (memory/tasks/approvals)."""
    return Path(os.getenv("SUPREMEAI_AGENT_DATA_DIR", ".agents/agent-data"))


def _require_store_owner() -> str:
    """Resolve authenticated tenant/owner context for local stores (fail-closed)."""
    owner = (CURRENT_TOOL_OWNER.get() or "").strip()
    if not owner or owner == "*":
        raise PermissionError(
            "Authenticated tenant/owner context is required for local agent store isolation"
        )
    return owner


def _store_path(name: str, owner: str) -> Path:
    bucket = hashlib.sha256(owner.encode("utf-8")).hexdigest()[:24]
    p = _agent_data_dir() / "tenants" / bucket / f"{name}.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _store_append(name: str, record: dict, owner: str) -> None:
    with _store_path(name, owner).open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")


def _store_all(name: str, owner: str) -> list:
    p = _store_path(name, owner)
    if not p.exists():
        return []
    rows: list = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(rec, dict) and rec.get("owner") == owner:
                rows.append(rec)
    return rows


def _store_rewrite(name: str, rows: list, owner: str) -> None:
    with _store_path(name, owner).open("w", encoding="utf-8") as f:
        for r in rows:
            if isinstance(r, dict) and r.get("owner") == owner:
                f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


# ── Supabase read-only query (PostgREST) ────────────────
async def supabase_query(
    table: str, columns: str = "*", filters: dict | None = None,
    limit: int = 20, order: str = "",
) -> str:
    """Read rows from a Supabase Postgres table via the REST (PostgREST) API.

    Read-only: builds a SELECT/equality-filtered GET. Never executes raw SQL, so
    there is no injection surface. Use for analytics/lookups the agent needs.
    """
    if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", table or ""):
        return "Refused: table name must be a single identifier."
    supabase_url = settings.supabase_url
    supabase_key = os.getenv("SUPABASE_KEY", "")
    if not supabase_url or not supabase_key:
        return "Supabase not configured (set SUPABASE_URL / SUPABASE_KEY)."
    params: dict = {"select": columns, "limit": str(max(1, min(int(limit), 1000)))}
    if filters:
        for k, v in filters.items():
            if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", str(k)):
                return f"Refused: invalid filter key '{k}'."
            params[str(k)] = str(v)
    if order:
        params["order"] = order
    headers = {"apikey": supabase_key, "Authorization": f"Bearer {supabase_key}"}
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(f"{supabase_url}/rest/v1/{table}", headers=headers, params=params)
        if resp.status_code != 200:
            return f"Supabase error {resp.status_code}: {resp.text[:300]}"
        return json.dumps(resp.json(), ensure_ascii=False, default=str)[:8000]
    except Exception as exc:
        return f"Supabase query failed: {exc}"


# ── Web fetch (read-only) ──────────────────────────────
_MAX_FETCH_REDIRECTS = 5


def _is_safe_fetch_url(target: str) -> bool:
    """Validate scheme and destination host/IP via the platform SSRF policy."""
    if not re.match(r"^https?://", target or ""):
        return False
    from core.security import is_safe_url

    return bool(is_safe_url(target))


async def web_fetch(url: str, max_chars: int = 8000) -> str:
    """Fetch a web page's text content (read-only research, SSRF-guarded on every hop)."""
    current = (url or "").strip()
    # বাংলা (#1990): advisory threat-feed gate সবার আগে — cheap membership,
    # কোনো DNS নয় (জানা-খারাপ হোস্ট রিজল্ভই করা হয় না); ফিড অপ্রাপ্য হলে
    # fail-open ("অজানা" → চলতেই থাকে)। তারপর SSRF গেট।
    from core.security.url_threat_feed import ensure_fresh_async, is_known_threat

    await ensure_fresh_async()
    if is_known_threat(current):
        return (
            "Refused: URL matches a known malware/phishing threat feed "
            "(URLhaus/OpenPhish) — advisory block."
        )
    if not _is_safe_fetch_url(current):
        return "Refused: URL is disallowed by security policy (non-http(s) or internal/private target)."
    try:
        async with httpx.AsyncClient(
            timeout=15.0,
            follow_redirects=False,
            headers={"User-Agent": "SupremeAI-Agent/1.0"},
        ) as client:
            for _ in range(_MAX_FETCH_REDIRECTS + 1):
                resp = await client.get(current)
                if 300 <= resp.status_code < 400:
                    headers = getattr(resp, "headers", None) or {}
                    loc = headers.get("location") or headers.get("Location") or ""
                    if not loc:
                        return "Refused: redirect missing Location header."
                    current = urljoin(current, str(loc))
                    if not _is_safe_fetch_url(current):
                        return "Refused: redirect target blocked by SSRF security policy."
                    if is_known_threat(current):
                        return (
                            "Refused: redirect target matches a known malware/phishing "
                            "threat feed — advisory block."
                        )
                    continue
                resp.raise_for_status()
                return (resp.text or "")[: int(max_chars)]
            return "Refused: too many redirects."
    except Exception as exc:
        return f"Fetch failed: {exc}"


# ── Workspace file tools (path-guarded) ────────────────
_WORKSPACE_ROOT = Path(os.getenv("SUPREMEAI_WORKSPACE_ROOT", ".")).resolve()
# বাংলা (allowlist hardening ২০২৬-১২-৩০): key-material suffix/segment যোগ —
# আগে .pem/.key/.p12/.pfx/.ssh/.aws/private_key পথ file_write (R1)-এ পাস করত।
_SECRET_FRAGMENTS = (
    ".env", "credentials", ".git", "id_rsa", "service-account",
    ".netrc", "secret",
    ".pem", ".key", ".p12", ".pfx", ".keystore",
    ".ssh", ".aws", ".gnupg", "private_key", "private-key",
)
# বাংলা: এক লেখায় সর্বোচ্চ আকার — অসীম content দিয়ে workspace ভরাট প্রতিরোধ (DoS-guard)।
_MAX_WRITE_CHARS = 1_000_000


def _safe_workspace_path(path: str):
    if not path:
        return None
    low = path.lower()
    if any(frag in low for frag in _SECRET_FRAGMENTS):
        return None
    try:
        resolved = (_WORKSPACE_ROOT / path).resolve()
    except Exception:
        logger.debug("_safe_workspace_path: exception suppressed", exc_info=True)
        return None
    if str(resolved) != str(_WORKSPACE_ROOT) and not str(resolved).startswith(str(_WORKSPACE_ROOT) + os.sep):
        return None
    return resolved


async def file_read(path: str) -> str:
    """Read a file inside the workspace (read-only, path-guarded)."""
    safe = _safe_workspace_path(path)
    if safe is None:
        return "Refused: path is outside the workspace or matches a secret pattern."
    if not safe.exists():
        return f"File not found: {path}"
    try:
        return safe.read_text(encoding="utf-8", errors="replace")[:8000]
    except Exception as exc:
        return f"Read failed: {exc}"


async def file_write(path: str, content: str) -> str:
    """Write a file inside the workspace (path-guarded; refuses secrets/escape)."""
    if len(content or "") > _MAX_WRITE_CHARS:
        return f"Refused: content exceeds {_MAX_WRITE_CHARS} chars limit."
    safe = _safe_workspace_path(path)
    if safe is None:
        return "Refused: path is outside the workspace or matches a secret pattern."
    try:
        safe.parent.mkdir(parents=True, exist_ok=True)
        safe.write_text(content, encoding="utf-8")
        return f"Wrote {len(content)} chars to {path}"
    except Exception as exc:
        return f"Write failed: {exc}"


# ── Memory (local JSONL knowledge store) ───────────────
async def memory_store(content: str, kind: str = "fact", tags: str = "") -> str:
    """Persist a memory entry (fact/note/instruction) for later recall (tenant-scoped)."""
    if not content:
        return "Refused: content is required."
    try:
        owner = _require_store_owner()
    except PermissionError as exc:
        return f"Refused: {exc}"
    rid = f"mem_{uuid.uuid4().hex[:10]}"
    rec = {
        "id": rid,
        "owner": owner,
        "kind": kind,
        "tags": [t.strip() for t in tags.split(",") if t.strip()],
        "content": content,
        "created_at": _now_iso(),
    }
    _store_append("memory", rec, owner)
    return json.dumps({"stored": True, "id": rid, "kind": kind}, ensure_ascii=False)


async def memory_recall(query: str = "", limit: int = 10) -> str:
    """Recall stored memories for the caller's tenant, optionally filtered by substring."""
    try:
        owner = _require_store_owner()
    except PermissionError as exc:
        return f"Refused: {exc}"
    rows = [r for r in _store_all("memory", owner) if r.get("owner") == owner]
    if query:
        q = query.lower()
        rows = [r for r in rows if q in (r.get("content", "") + " " + " ".join(r.get("tags", []))).lower()]
    rows = rows[-int(limit):]
    if not rows:
        return "No memories found."
    return json.dumps(rows, ensure_ascii=False, default=str)[:8000]


# ── Tasks (local planner) ──────────────────────────────
async def task_create(title: str, description: str = "", priority: str = "normal") -> str:
    """Create a tracked task with status 'open' for the caller's tenant."""
    if not title:
        return "Refused: title is required."
    try:
        owner = _require_store_owner()
    except PermissionError as exc:
        return f"Refused: {exc}"
    tid = f"task_{uuid.uuid4().hex[:8]}"
    rec = {
        "id": tid, "owner": owner, "title": title, "description": description,
        "priority": priority, "status": "open", "created_at": _now_iso(), "notes": [],
    }
    _store_append("tasks", rec, owner)
    return json.dumps({"created": True, "id": tid, "status": "open"}, ensure_ascii=False)


async def task_update(task_id: str, status: str = "", note: str = "") -> str:
    """Update a task's status and/or append a progress note (caller's tenant only)."""
    try:
        owner = _require_store_owner()
    except PermissionError as exc:
        return f"Refused: {exc}"
    rows = _store_all("tasks", owner)
    found = False
    for r in rows:
        if r.get("id") == task_id and r.get("owner") == owner:
            found = True
            if status:
                r["status"] = status
            if note:
                r.setdefault("notes", []).append({"at": _now_iso(), "note": note})
    if not found:
        return f"Task not found: {task_id}"
    _store_rewrite("tasks", rows, owner)
    return json.dumps(
        {"updated": True, "id": task_id, "status": status or "(unchanged)"}, ensure_ascii=False
    )


# ── Approval request (HITL hook mechanism) ─────────────
async def approval_request(title: str, detail: str = "", risk: str = "R2") -> str:
    """Record a pending human-approval request. No side effect is taken until a
    human approves — this is the hook the R2-R5 tools route through.

    বাংলা: এই টুলটি শুধু approval request রেকর্ড করে; আসল কাজ মানুষ অনুমোদন করলেই হয়।
    """
    if not title:
        return "Refused: title is required."
    try:
        owner = _require_store_owner()
    except PermissionError as exc:
        return f"Refused: {exc}"
    aid = f"apr_{uuid.uuid4().hex[:8]}"
    rec = {
        "id": aid, "owner": owner, "title": title, "detail": detail,
        "risk": risk, "status": "pending", "created_at": _now_iso(),
    }
    _store_append("approvals", rec, owner)
    return json.dumps(
        {
            "approval_id": aid,
            "status": "pending",
            "card": rec,
            "note": "Awaiting human approval — no action taken yet. Approve via the admin approval flow to proceed.",
        },
        ensure_ascii=False,
    )


SUPREME_TOOLS = [
    search_database,
    check_system_health,
    execute_python_code,
    sandbox_execute,
    mcp_tower_catalog,
    mcp_tower_describe,
    mcp_tower_invoke,
    supabase_query,
    web_fetch,
    file_read,
    file_write,
    memory_store,
    memory_recall,
    task_create,
    task_update,
    approval_request,
]


# ── M09 P-G first-fleet (issue #453 Wave 4) ────────────────────────────────
# বাংলা: ৪৪ dormant টুলের মধ্যে প্রথম জাগরণ — cot_reasoner-এর সৎ-
# deterministic অংশ (sympy যাচাই)। কোড-নির্বাহ নয়, পার্শ্বপ্রতিক্রিয়া-শূন্য
# গণনা — তাই নীতিতে R0। জাগরণ flag-gated: SUPREMEAI_TOOL_FLEET=false =
# আজকের আচরণ (registry-তে ৩টি বেস টুল)।
def cot_verify_math(expression: str, claimed_result: str) -> str:
    """Verify a claimed mathematical result symbolically (deterministic, R0).

    বাংলা: LLM-এর দাবি-করা গাণিতিক ফল sympy দিয়ে সত্য-যাচাই —
    hallucinated arithmetic ধরার governed প্রথম-ফ্লিট টুল।
    """
    from core.tools.code.cot_reasoner import verify_symbolic_math

    result = verify_symbolic_math(str(expression), str(claimed_result))
    verdict = "VERIFIED" if result.get("is_verified") else "REFUTED"
    return f"[{verdict}] {result}"


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# ৪. Browser Automation Tools (Personal Executive — Owner-Scoped)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
import contextvars

# বাংলা মন্তব্য: প্রতিটি টেন্যান্ট/ইউজারের ব্রাউজার সেশন কঠোরভাবে আইসোলেটেড থাকবে;
# গ্লোবাল শেয়ার্ড সেশন সম্পূর্ণ নিষিদ্ধ (ক্রস-টেন্যান্ট কুকি লিক প্রতিরোধ)।
CURRENT_TOOL_OWNER: contextvars.ContextVar[str] = contextvars.ContextVar(
    "CURRENT_TOOL_OWNER", default=""
)


def _require_browser_owner() -> str:
    """Resolve the caller's isolated browser owner_id, failing closed if absent."""
    owner = (CURRENT_TOOL_OWNER.get() or "").strip()
    if not owner or owner == "*":
        raise PermissionError(
            "Authenticated tenant/owner context is required for browser session isolation"
        )
    return f"agent_exec:{owner}"


async def _get_or_create_browser_session():
    """Retrieve the caller's isolated browser session or create one scoped to their tenant."""
    from core.tools.browser.session_manager import session_manager

    owner_id = _require_browser_owner()
    snapshot = session_manager.snapshot()
    for s in snapshot:
        if s.get("owner_id") == owner_id:
            try:
                return await session_manager.get(s["id"], owner_id)
            except Exception as exc:
                logger.debug(f"[agent_tools] stale browser session {s.get('id')} skipped: {exc}")
    return await session_manager.create(owner_id, label="Autonomous Executive Browser")


async def browser_open(url: str) -> str:
    """Open a web page in the caller's isolated browser session (R0 safe read)."""
    # বাংলা মন্তব্য: ওনার-স্কোপড স্বয়ংক্রিয় ব্রাউজার সেশনে নিরাপদ URL পরিদর্শন (SSRF গার্ডসহ)
    from core.security import is_safe_url

    url_clean = (url or "").strip()
    if not url_clean:
        return "Error: URL is required"
    if not is_safe_url(url_clean):
        return f"Error: URL '{url_clean}' is blocked by security policy (SSRF/private IP protection)"
    try:
        session = await _get_or_create_browser_session()
        page = session.page
        resp = await page.goto(url_clean, timeout=20_000, wait_until="domcontentloaded")
        status = resp.status if resp else "unknown"
        title = await page.title()
        return f"Opened {url_clean} (HTTP {status}). Page title: {title!r}"
    except PermissionError as exc:
        return f"Browser session denied: {exc}"
    except Exception as exc:
        logger.warning(f"[agent_tools] browser_open failed: {exc}")
        return f"Browser open failed: {exc}"


async def browser_inspect(selector: str = "") -> str:
    """Inspect page text content or a specific element matching a CSS selector (R0 safe read)."""
    # বাংলা মন্তব্য: ব্রাউজারের বর্তমান পৃষ্ঠার কন্টেন্ট বা নির্দিষ্ট এলিমেন্ট পরিদর্শন এবং ক্যাপচা/ওটিপি শনাক্তকরণ
    try:
        session = await _get_or_create_browser_session()
        page = session.page
        sel = (selector or "").strip()
        if sel:
            locator = page.locator(sel)
            count = await locator.count()
            if count == 0:
                return f"No element matching selector '{sel}' found on current page ({page.url})."
            text = await locator.first.inner_text(timeout=5_000)
            return f"Element '{sel}' text (first of {count}):\n{text[:2000]}"
        content = await page.inner_text("body", timeout=5_000)
        title = await page.title()
        lowered = f"{title}\n{content[:1500]}".lower()
        if any(gate in lowered for gate in ("captcha", "recaptcha", "hcaptcha", "turnstile", "verify you are human", "enter otp", "verification code")):
            return (
                f"[USER_HANDOFF_REQUIRED: captcha_or_otp] Page '{title}' ({page.url}) "
                "requires human OTP/CAPTCHA verification. Automated bypass is prohibited."
            )
        return f"Page '{title}' ({page.url}) content preview:\n{content[:2000]}"
    except PermissionError as exc:
        return f"Browser session denied: {exc}"
    except Exception as exc:
        logger.warning(f"[agent_tools] browser_inspect failed: {exc}")
        return f"Browser inspect failed: {exc}"


async def browser_screenshot(full_page: bool = False) -> str:
    """Capture a screenshot of the current browser page (R0 safe read)."""
    # বাংলা মন্তব্য: ব্রাউজার পৃষ্ঠার পোস্ট-কন্ডিশন স্ক্রিনশট প্রমাণ ধারণ
    try:
        session = await _get_or_create_browser_session()
        page = session.page
        b64 = await page.screenshot(full_page=bool(full_page))
        return f"Screenshot captured successfully ({len(b64)} bytes) for {page.url}"
    except PermissionError as exc:
        return f"Browser session denied: {exc}"
    except Exception as exc:
        logger.warning(f"[agent_tools] browser_screenshot failed: {exc}")
        return f"Browser screenshot failed: {exc}"


async def browser_verify_result(expected_selector_or_url: str) -> str:
    """Verify post-condition proof (URL substring or visible DOM selector) before claiming completion."""
    # বাংলা মন্তব্য: কোনো ব্রাউজার টাস্ক সম্পন্ন দাবি করার আগে বাস্তব DOM/URL প্রমাণ যাচাই
    target = (expected_selector_or_url or "").strip()
    if not target:
        return "Error: expected_selector_or_url is required"
    try:
        session = await _get_or_create_browser_session()
        page = session.page
        current_url = str(page.url or "")
        if target in current_url:
            return f"[VERIFIED] Current URL '{current_url}' matches expected '{target}'."
        locator = page.locator(target)
        count = await locator.count()
        if count > 0 and await locator.first.is_visible():
            snippet = (await locator.first.inner_text(timeout=3_000)).strip()[:240]
            return f"[VERIFIED] Selector '{target}' is visible on '{current_url}': {snippet!r}"
        return f"[UNVERIFIED] Neither URL '{current_url}' nor visible DOM matched '{target}'."
    except PermissionError as exc:
        return f"Browser session denied: {exc}"
    except Exception as exc:
        logger.warning(f"[agent_tools] browser_verify_result failed: {exc}")
        return f"[UNVERIFIED] Verification failed: {exc}"


async def browser_click(selector: str) -> str:
    """Click an element on the current page (R2 write — requires HITL approval)."""
    # বাংলা মন্তব্য: ব্রাউজারে বাটন বা লিংক ক্লিক — স্টেট পরিবর্তনকারী অপারেশন।
    # সততা চুক্তি (হালনাগাদ): (১) free-text বর্ণনা ("AI Mode button") হলে CSS-এ
    # মিস করলে text/role fallback চেষ্টা হয়; (২) click-এর পরে বাস্তব effect
    # যাচাই হয় — URL বদলায় বা DOM বদলায় কি না; effect না দেখালে উত্তর সৎ
    # `[CLICKED_NO_EFFECT]` — মডেল আর ভান করে "success" বলতে পারে না।
    sel = (selector or "").strip()
    if not sel:
        return "Error: selector is required to click an element"
    try:
        session = await _get_or_create_browser_session()
        page = session.page
        pre_url = str(page.url or "")
        locator = page.locator(sel).first
        try:
            await locator.wait_for(state="visible", timeout=10_000)
        except Exception:
            # বাংলা: CSS মিস — free-text বর্ণনা হলে text-ভিত্তিক fallback (সৎ চেষ্টা)।
            if len(sel.split()) > 1 or not sel.replace(" ", "").isalnum():
                locator = page.get_by_text(sel).first
                await locator.wait_for(state="visible", timeout=10_000)
            else:
                raise
        await locator.click(timeout=10_000)
        # বাংলা: effect-যাচাই — navigation, DOM-পরিবর্তন, নয়তো সৎ no-effect।
        async def _dom_sig() -> int:
            try:
                return int(
                    await page.evaluate(
                        "(() => (document.body ? document.body.innerText.length : 0))"
                    )
                )
            except Exception:
                return -1

        pre_sig = await _dom_sig()
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=5_000)
        except Exception as exc:
            # বাংলা: load-state অপেক্ষা best-effort — SPA কখনো settle না হলে
            # timeout স্বাভাবিক; নিচে URL/DOM তুলনা দিয়েই সৎ সিদ্ধান্ত হবে।
            logger.debug(f"[agent_tools] post-click load-state wait ended: {exc}")
        post_url = str(page.url or "")
        if post_url != pre_url:
            effect = "navigation"
        else:
            post_sig = await _dom_sig()
            if pre_sig >= 0 and post_sig >= 0 and post_sig != pre_sig:
                effect = "dom_update"
            else:
                return (
                    f"[CLICKED_NO_EFFECT] '{sel}' was clicked on {pre_url}, but no "
                    "navigation or observable change followed — the click may have "
                    "landed on a non-interactive or JS-blocked element. Do NOT claim "
                    "the action succeeded."
                )
        return f"Clicked element '{sel}' on {pre_url}; post-click URL: {post_url} ({effect})."
    except PermissionError as exc:
        return f"Browser session denied: {exc}"
    except Exception as exc:
        logger.warning(f"[agent_tools] browser_click failed: {exc}")
        return f"Browser click failed on '{sel}': {exc}"


async def browser_fill(selector: str, value: str) -> str:
    """Fill an input field on the current page (R2 write — requires HITL approval)."""
    # বাংলা মন্তব্য: ফর্ম ইনপুট ফিলাপ — স্টেট পরিবর্তনকারী অপারেশন
    sel = (selector or "").strip()
    if not sel:
        return "Error: selector is required"
    try:
        session = await _get_or_create_browser_session()
        page = session.page
        locator = page.locator(sel).first
        await locator.wait_for(state="visible", timeout=10_000)
        await locator.fill(str(value), timeout=10_000)
        return f"Filled element '{sel}' with value on {page.url}"
    except PermissionError as exc:
        return f"Browser session denied: {exc}"
    except Exception as exc:
        logger.warning(f"[agent_tools] browser_fill failed: {exc}")
        return f"Browser fill failed on '{sel}': {exc}"


async def contacts_send(query: str, kind: str, message: str = "") -> str:
    """Prepare a call/WhatsApp/email — R2, approval required (T3).

    বাংলা: resolve (T1) → ambiguous হলে choice-card (T2 bridge), এক HIGH মিল
    হলে send-preview suspension। দুই পথেই HITL মানব-অনুমোদন ছাড়া কিছু যায়
    না; approve-এর পর deterministic deep-link তৈরি হয় (ব্যাকএন্ড নিজে
    পাঠায় না)। এই ফাংশন কখনো সরাসরি কিছু পাঠায় না।
    """
    import json

    from core.services.contacts.resolver import resolve_contact
    from core.services.contacts.store import load_contacts

    clean_kind = str(kind or "").strip().lower()
    if clean_kind not in ("call", "whatsapp", "mail"):
        return json.dumps(
            {"status": "invalid_kind", "error": f"kind must be call|whatsapp|mail, got {clean_kind!r}"},
            ensure_ascii=False,
        )
    contacts = load_contacts()
    if not contacts:
        return json.dumps(
            {"status": "empty_store", "query": str(query or ""), "needs_choices": False,
             "note": "contacts store is empty - nothing to contact"},
            ensure_ascii=False,
        )
    endpoint_kind = "phone" if clean_kind in ("call", "whatsapp") else "mail"
    result = resolve_contact(str(query or ""), contacts, kind=endpoint_kind)
    if result["status"] == "not_found":
        return json.dumps(
            {"status": "not_found", "query": str(query or ""), "kind": clean_kind,
             "candidates": [], "needs_choices": False,
             "note": "no contact matched - add the contact first"},
            ensure_ascii=False,
        )
    if result["status"] == "ambiguous":
        from core.services.contacts.hitl_bridge import request_recipient_choice

        req = request_recipient_choice(result, actor_id="chat-session", tenant_id=None,
                                       action_label=clean_kind)
        return json.dumps(
            {"status": "needs_choices", "kind": clean_kind, "record_id": req["record_id"],
             "card": req["card"], "needs_choices": True,
             "note": "recipient is ambiguous - human must pick; approve via the HITL doors"},
            ensure_ascii=False,
        )
    from core.services.contacts.hitl_bridge import request_send_approval

    req = request_send_approval(result, action=clean_kind, message=str(message or ""),
                                actor_id="chat-session")
    return json.dumps(
        {"status": "awaiting_approval", "kind": clean_kind, "record_id": req["record_id"],
         "preview": req["preview"], "needs_choices": False,
         "note": "single HIGH-confidence recipient - R2 approval required before the deep-link is produced"},
        ensure_ascii=False,
    )


async def contacts_resolve(query: str, kind: str = "any") -> str:
    """Resolve a person reference against the contacts store (read-only, R1).

    বাংলা (T1): "mom"/"আম্মু"/নাম-ইত্যাদি প্রশ্ন → candidate কন্টাক্ট ও endpoints।
    Deterministic alias graph + resolver — LLM গেস করে না, গেট নিজেই বলে
    choices দরকার কি না। খালি/ভাঙা স্টোর = সৎ শূন্য ফল, কখনো বানানো নয়।
    """
    import json

    from core.services.contacts.resolver import resolve_contact
    from core.services.contacts.store import load_contacts

    clean_kind = str(kind or "any").strip().lower()
    if clean_kind not in ("any", "phone", "mail", "telegram"):
        return json.dumps(
            {"status": "invalid_kind", "error": f"kind must be any|phone|mail|telegram, got {clean_kind!r}"},
            ensure_ascii=False,
        )
    contacts = load_contacts()
    if not contacts:
        return json.dumps(
            {"status": "empty_store", "query": str(query or ""), "candidates": [], "needs_choices": False,
             "note": "contacts store is empty - add contacts first (no mutation tool in T1)"},
            ensure_ascii=False,
        )
    result = resolve_contact(str(query or ""), contacts, kind=clean_kind)
    return json.dumps(result, ensure_ascii=False)

FLEET_TOOLS = [
    cot_verify_math,
    browser_open,
    browser_inspect,
    browser_screenshot,
    browser_verify_result,
    browser_click,
    browser_fill,
    contacts_resolve,
    contacts_send,
]


def fleet_enabled() -> bool:
    """Flag-gate: ``SUPREMEAI_TOOL_FLEET=true`` হলেই কেবল সত্য (default OFF)।"""
    import os

    return os.environ.get("SUPREMEAI_TOOL_FLEET", "").strip().lower() == "true"


def governed_tools() -> list:
    """Flag-aware governed registry — base SUPREME_TOOLS + fleet (flag-on)।

    বাংলা: flag-off-এ রিটার্ন SUPREME_TOOLS-এর হুবহু প্রতিলিপি —
    আজকের আচরণ byte-সমতুল্য; অজানা অবস্থায় কোনো টুল নীরবে ঢোকে না।
    """
    tools_list = list(SUPREME_TOOLS)
    if fleet_enabled():
        tools_list.extend(FLEET_TOOLS)
    return tools_list
