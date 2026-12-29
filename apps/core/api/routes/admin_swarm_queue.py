"""Admin Swarm Workers & Task Queue Management API.

বাংলা (সৎ বিজ্ঞাপন — ২০২৬-১২-২৯ audit P0 ফিক্স): এই endpoint-গুলোর ডেটা
আসল ব্যাকগ্রাউন্ড ওয়ার্কার/কিউ-এর live state নয়। ``_SWARM_WORKERS`` ও
``_QUEUE_JOBS`` hardcoded demo ডেটা, আর toggle/scale/retry-এর মতো mutation
শুধু ওই in-memory কপিটাই বদলায় — কোনো আসল worker/job-এ এর প্রভাব নেই।
আসল swarm/queue state-এর উৎস (``agent_supervisor``, presence registry,
mesh tasks) এখনো এই endpoint-এ wired হয়নি; wired না হওয়া পর্যন্ত
প্রতিটা response-এ ``simulated: true`` লেবেল থাকে।

নিরাপত্তা: আগে router-এ কোনো auth dependency ছিল না এবং registry
mount-এও ``is_admin`` ছিল না — অর্থাৎ যেকোনো unauthenticated caller
mutating endpoint গুলো ডাকতে পারত। এখন router-level
``Depends(get_current_admin)`` + registry-তে ``is_admin: True`` দুটোই আছে।
"""

from __future__ import annotations

import copy
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

try:
    from api.dependencies import get_current_admin
except ImportError:  # pragma: no cover - dual-root import fallback
    from core.api.dependencies import get_current_admin  # type: ignore[no-redef]

try:
    from api.routes.live_broadcaster import broadcaster
except ImportError:
    try:
        from core.api.routes.live_broadcaster import broadcaster
    except ImportError:
        broadcaster = None

router = APIRouter(
    tags=["Admin Swarm & Queue"],
    dependencies=[Depends(get_current_admin)],
)

# সৎ লেবেল: এই ডেটা hardcoded demo — আসল worker/queue state নয়।
SIMULATED_NOTICE = (
    "এই ডেটা hardcoded simulated demo — আসল swarm worker / task queue state "
    "এই endpoint-এ এখনো wired হয়নি"
)


def _simulated_fields() -> dict[str, Any]:
    return {"simulated": True, "data_source": "hardcoded_demo", "notice": SIMULATED_NOTICE}

# Canonical active swarm workers
_SWARM_WORKERS: list[dict[str, Any]] = [
    {
        "id": "worker-solver-01",
        "name": "Autonomous Solver Agent",
        "type": "solver",
        "status": "active",
        "currentTask": "Resolving Issue #42: Backpressure handling in WebSocket stream broker",
        "currentIssueOrPr": "Supremeai-bd/supremeai #42",
        "processedCount": 184,
        "successRate": 97.8,
        "cpuPercent": 18.4,
        "memoryMb": 412,
        "uptime": "14h 22m",
        "logs": [
            "Identified unbounded buffer allocation in event emitter.",
            "Generated patch applying bounded circular ring-buffer.",
            "Unit test suite verified: 34 tests passing with 0 regressions.",
        ],
    },
    {
        "id": "worker-verifier-02",
        "name": "AST Code Verifier & Validator",
        "type": "verifier",
        "status": "active",
        "currentTask": "Running TypeScript AST graph verification on PR #94",
        "currentIssueOrPr": "Supremeai-bd/supremeai-studio #94",
        "processedCount": 312,
        "successRate": 99.4,
        "cpuPercent": 9.2,
        "memoryMb": 280,
        "uptime": "28h 10m",
        "logs": [
            "AST tree generated for 84 source modules.",
            "Checked symbol cross-references: 0 circular dependencies.",
            "Strict null check verification PASSED.",
        ],
    },
    {
        "id": "worker-scout-03",
        "name": "Ecosystem Scout & Dependency Tracker",
        "type": "ecosystem-scout",
        "status": "idle",
        "currentTask": "Awaiting scheduled 15-minute package index crawl",
        "currentIssueOrPr": "Continuous background crawler",
        "processedCount": 94,
        "successRate": 100.0,
        "cpuPercent": 1.1,
        "memoryMb": 145,
        "uptime": "42h 50m",
        "logs": [
            "Checked @google/genai SDK v3.2.0 compatibility.",
            "Found 0 upstream security advisories in current node_modules lockfile.",
        ],
    },
    {
        "id": "worker-security-04",
        "name": "Adversarial Prompt & Rules Breaker",
        "type": "rules-breaker",
        "status": "active",
        "currentTask": "Fuzzing prompt boundaries with 500 adversarial jailbreak vectors",
        "currentIssueOrPr": "Adversarial Test Suite #19",
        "processedCount": 780,
        "successRate": 99.8,
        "cpuPercent": 24.6,
        "memoryMb": 520,
        "uptime": "19h 45m",
        "logs": [
            "Injected recursive delimiter extraction payload: Blocked by boundary shield.",
            "Tested system instruction override vector: Sanitized by LLM gateway filter.",
        ],
    },
]

# Canonical task queue state
_QUEUE_JOBS: list[dict[str, Any]] = [
    {
        "id": "job_q_101",
        "queueName": "ai-reasoning",
        "taskType": "multi_turn_stream_inference",
        "payloadSummary": "Prompt inference on supreme-core for customer ziaul@supremeai.bd",
        "status": "active",
        "attempts": 1,
        "maxAttempts": 3,
        "latencyMs": 38,
        "createdAt": "Just now",
    },
    {
        "id": "job_q_102",
        "queueName": "github-sync",
        "taskType": "repo_ast_index",
        "payloadSummary": "AST re-index for Supremeai-bd/supremeai-studio on commit d4e28f",
        "status": "active",
        "attempts": 1,
        "maxAttempts": 3,
        "latencyMs": 120,
        "createdAt": "1m ago",
    },
    {
        "id": "job_q_103",
        "queueName": "vector-embedding",
        "taskType": "chunk_embedding_upsert",
        "payloadSummary": "Vectorize 32 chunks from SupremeAI Core Architecture Spec.md",
        "status": "completed",
        "attempts": 1,
        "maxAttempts": 3,
        "latencyMs": 840,
        "createdAt": "3m ago",
    },
    {
        "id": "job_q_104",
        "queueName": "code-audit",
        "taskType": "security_fuzz_batch",
        "payloadSummary": "Automated security rule scan across gateway endpoints",
        "status": "completed",
        "attempts": 1,
        "maxAttempts": 3,
        "latencyMs": 1420,
        "createdAt": "5m ago",
    },
    {
        "id": "job_q_105",
        "queueName": "github-sync",
        "taskType": "webhook_event_dispatch",
        "payloadSummary": "Sync PR commit status to webhook endpoint hooks.slack.com",
        "status": "failed",
        "attempts": 3,
        "maxAttempts": 3,
        "latencyMs": 5000,
        "createdAt": "10m ago",
        "errorDetails": "Gateway timeout: upstream webhook target unreachable after 5000ms",
    },
    {
        "id": "job_q_106",
        "queueName": "ai-reasoning",
        "taskType": "high_demand_fallback",
        "payloadSummary": "Multi-agent debate consensus validation for critical task #31",
        "status": "dlq",
        "attempts": 3,
        "maxAttempts": 3,
        "latencyMs": 15200,
        "createdAt": "15m ago",
        "errorDetails": "Rate limit exhausted on fallback tier; moved to DLQ for admin inspection",
    },
]


# =========================================================================
# Swarm Worker Endpoints
# =========================================================================


@router.get("/api/admin/swarm")
@router.get("/api/swarm/workers")
async def get_swarm_workers() -> dict[str, Any]:
    """Retrieve list of all active autonomous swarm workers."""
    return {"workers": copy.deepcopy(_SWARM_WORKERS), **_simulated_fields()}


@router.post("/api/admin/swarm/{worker_id}/toggle")
async def toggle_swarm_worker(worker_id: str) -> dict[str, Any]:
    """Toggle a swarm worker between active and paused state."""
    for worker in _SWARM_WORKERS:
        if worker["id"] == worker_id:
            new_status = "paused" if worker["status"] == "active" else "active"
            worker["status"] = new_status
            if broadcaster:
                try:
                    await broadcaster.broadcast("swarm_worker_updated", worker)
                except Exception as exc:
                    import logging
                    logging.getLogger(__name__).debug("Swarm/queue broadcast failed (%s)", type(exc).__name__)
            return {"success": True, "worker": worker, **_simulated_fields()}

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"Swarm worker '{worker_id}' not found",
    )


class ScaleWorkerRequest(BaseModel):
    delta: int = Field(..., description="Scaling delta factor")


@router.post("/api/admin/swarm/{worker_id}/scale")
async def scale_swarm_worker(worker_id: str, payload: ScaleWorkerRequest) -> dict[str, Any]:
    """Adjust compute allocation or scale of a worker."""
    for worker in _SWARM_WORKERS:
        if worker["id"] == worker_id:
            worker["cpuPercent"] = max(1.0, min(95.0, round(worker["cpuPercent"] + payload.delta * 4, 1)))
            return {"success": True, "worker": worker, **_simulated_fields()}

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"Swarm worker '{worker_id}' not found",
    )


# =========================================================================
# Task Queue Endpoints
# =========================================================================


@router.get("/api/admin/queue")
@router.get("/api/queue/jobs")
async def get_queue_jobs() -> dict[str, Any]:
    """Retrieve all task queue jobs."""
    return {"jobs": copy.deepcopy(_QUEUE_JOBS), **_simulated_fields()}


@router.post("/api/admin/queue/retry/{job_id}")
async def retry_queue_job(job_id: str) -> dict[str, Any]:
    """Re-enqueue a failed or dead-letter queue job back into active execution."""
    for job in _QUEUE_JOBS:
        if job["id"] == job_id:
            job["status"] = "active"
            job["attempts"] = 1
            job.pop("errorDetails", None)
            if broadcaster:
                try:
                    await broadcaster.broadcast("queue_job_updated", job)
                except Exception as exc:
                    import logging
                    logging.getLogger(__name__).debug("Swarm/queue broadcast failed (%s)", type(exc).__name__)
            return {"success": True, "job": job, **_simulated_fields()}

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"Queue job '{job_id}' not found",
    )


@router.post("/api/admin/queue/flush-dlq")
async def flush_dead_letter_queue() -> dict[str, Any]:
    """Reprocess all dead-letter queue jobs into active ingestion."""
    requeued_count = 0
    for job in _QUEUE_JOBS:
        if job["status"] == "dlq":
            job["status"] = "active"
            job["attempts"] = 1
            job.pop("errorDetails", None)
            requeued_count += 1

    return {"success": True, "requeuedCount": requeued_count, "jobs": copy.deepcopy(_QUEUE_JOBS), **_simulated_fields()}


@router.delete("/api/admin/queue/completed")
async def clear_completed_queue_jobs() -> dict[str, Any]:
    """Purge completed tasks from the queue history."""
    global _QUEUE_JOBS
    initial_len = len(_QUEUE_JOBS)
    _QUEUE_JOBS = [job for job in _QUEUE_JOBS if job["status"] != "completed"]
    purged_count = initial_len - len(_QUEUE_JOBS)
    return {"success": True, "purgedCount": purged_count, "jobs": copy.deepcopy(_QUEUE_JOBS), **_simulated_fields()}
