"""
Kaggle Orchestrator - Heavy Compute Offloading System
Distributes ML/AI tasks across 6 Kaggle accounts (180 hrs/week total).

Issue #439 (Round 16): the pipeline was dead end-to-end — no dispatcher ran,
the pushed kernel body was a placeholder that fabricated success, and the
callback was both unreachable (auth middleware) and forgeable.  This module
now provides: a REAL executable kernel per task type (LoRA fine-tune / ETL /
batch inference) that reports REAL results, a per-job callback token, honest
queue lifecycle (dequeue on dispatch, retry exhaustion fails loudly), and the
hook the worker dispatcher loop consumes.
"""

import hashlib
import json
import os
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any

import httpx
import redis.asyncio as redis

from core.config import settings

# Canonical logging import (post-#2533 deprecation chain, P3 slice of #2564):
# the core.logging_config shim warns on first attribute access; import the
# target module directly instead of burning the fleet-wide single-shot warning.
from core.monitoring.logging_config import logger


class KaggleTaskType(Enum):
    """Types of tasks that can be offloaded to Kaggle."""

    EMBEDDING_GENERATION = "embedding_generation"  # Generate vector embeddings
    MODEL_FINE_TUNING = "model_fine_tuning"  # Fine-tune LLMs
    BATCH_INFERENCE = "batch_inference"  # Bulk LLM calls
    DATA_PROCESSING = "data_processing"  # ETL jobs
    IMAGE_GENERATION = "image_generation"  # AI image creation
    TRAINING_RUN = "training_run"  # Model training
    EVALUATION = "evaluation"  # Model evaluation
    SELF_HEALING_CODE = "self_healing_code"  # Brain 1: Self-Healing & Coding Engineer
    CUSTOMER_REASONING = "customer_reasoning"  # Brain 2: High-EQ Customer Intelligence Advisor


class KaggleAccountStatus(Enum):
    """Status of each Kaggle account's quota."""

    AVAILABLE = "available"
    IN_USE = "in_use"
    EXHAUSTED = "exhausted"
    COOLING_DOWN = "cooling_down"


@dataclass
class KaggleAccount:
    """Represents one Kaggle account with its quota tracking."""

    account_id: str
    username: str
    api_key: str
    max_hours: float = 30.0
    used_hours: float = 0.0
    status: KaggleAccountStatus = KaggleAccountStatus.AVAILABLE
    current_task: str | None = None
    last_used: datetime | None = None

    @property
    def remaining_hours(self) -> float:
        return max(0.0, self.max_hours - self.used_hours)

    def can_accept_task(self, estimated_hours: float) -> bool:
        return (
            self.status == KaggleAccountStatus.AVAILABLE and self.remaining_hours >= estimated_hours
        )


@dataclass
class KaggleJob:
    """A job to be executed on Kaggle."""

    job_id: str
    task_type: KaggleTaskType
    payload: dict[str, Any]
    priority: int = 5  # 1-10, 10 is highest
    estimated_hours: float = 2.0
    status: str = "queued"
    # Shape-preserving naive-UTC (byte-identical to utcnow()) — deprecation-free (#2564 P2).
    created_at: datetime = field(
        default_factory=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    assigned_account: str | None = None
    result: dict[str, Any] | None = None
    error: str | None = None
    retry_count: int = 0
    max_retries: int = 3


from core.routing._kaggle_kernel_template import KERNEL_TEMPLATE


class KaggleOrchestrator:
    """
    Main orchestrator for managing Kaggle job distribution.
    Implements round-robin with quota-aware scheduling.
    """

    REDIS_KEY_PREFIX = "kaggle:"
    JOB_QUEUE_KEY = f"{REDIS_KEY_PREFIX}jobs:queue"
    JOB_STATUS_KEY = f"{REDIS_KEY_PREFIX}job:{{job_id}}"
    ACCOUNT_STATUS_KEY = f"{REDIS_KEY_PREFIX}account:{{account_id}}"
    CALLBACK_URL = f"{settings.auto_backend_url.rstrip('/')}/api/v1/kaggle/callback"

    _instance = None

    @classmethod
    def get_instance(cls):
        if cls._instance is None:
            # Initialize with accounts from settings
            accounts = []
            # Settings never declared `kaggle_api_keys` (extra="ignore" drops
            # undeclared env vars), so the direct attribute access crashed
            # get_instance() — and with it the hourly cron endpoint — with
            # AttributeError. Read the documented KAGGLE_API_TOKENS env var
            # directly (same idiom as KAGGLE_TASK_TIMEOUT in __init__); an
            # absent value means zero accounts, not a 500.
            keys = getattr(settings, "kaggle_api_keys", None) or [
                k.strip()
                for k in os.getenv("KAGGLE_API_TOKENS", "").split(",")
                if k.strip()
            ]
            for i, key in enumerate(keys):
                # Simple extraction: normally Kaggle tokens are username:key
                username = f"supremeai_worker_{i + 1}"
                api_key = key
                if ":" in key:
                    username, api_key = key.split(":", 1)

                accounts.append(
                    KaggleAccount(account_id=f"worker_{i + 1}", username=username, api_key=api_key)
                )
            cls._instance = cls(settings.redis_url, accounts)
        return cls._instance

    def __init__(self, redis_url: str, accounts: list[KaggleAccount]):
        if not redis_url:
            logger.warning("KaggleOrchestrator initialized without Redis URL. Queue will not work.")
            self.redis_client = None
        else:
            self.redis_client = redis.from_url(redis_url, decode_responses=True)

        self.accounts = {acc.account_id: acc for acc in accounts}
        timeout_val = float(os.getenv("KAGGLE_TASK_TIMEOUT", "300.0"))
        self.http_client = httpx.AsyncClient(timeout=timeout_val)

    async def submit_job(
        self,
        task_type: KaggleTaskType,
        payload: dict[str, Any],
        priority: int = 5,
        estimated_hours: float = 2.0,
    ) -> str:
        if not self.redis_client:
            raise RuntimeError("Redis not configured for KaggleOrchestrator")

        job_id = f"job_{datetime.now(UTC).replace(tzinfo=None).strftime('%Y%m%d_%H%M%S')}_{hashlib.md5(json.dumps(payload).encode(), usedforsecurity=False).hexdigest()[:8]}"

        job = KaggleJob(
            job_id=job_id,
            task_type=task_type,
            payload=payload,
            priority=priority,
            estimated_hours=estimated_hours,
        )

        job_key = self.JOB_STATUS_KEY.format(job_id=job_id)
        # Issue #439: per-job callback token.  The kernel sends it as
        # X-Callback-Token; the callback route rejects any request without it
        # (previously the callback was BOTH unreachable via auth middleware AND
        # forgeable-by-anyone once public).
        callback_token = secrets.token_hex(16)
        await self.redis_client.hset(
            job_key,
            mapping={
                "job_id": job.job_id,
                "task_type": job.task_type.value,
                "payload": json.dumps(job.payload),
                "priority": str(job.priority),
                "estimated_hours": str(job.estimated_hours),
                "status": job.status,
                "created_at": job.created_at.isoformat(),
                "retry_count": str(job.retry_count),
                "callback_token": callback_token,
            },
        )

        await self.redis_client.expire(job_key, 86400)
        await self.redis_client.zadd(self.JOB_QUEUE_KEY, {job_id: -priority})

        logger.info(f"📤 Job submitted: {job_id} ({task_type.value}, priority={priority})")
        return job_id

    async def get_callback_token(self, job_id: str) -> str | None:
        if not self.redis_client:
            return None
        return await self.redis_client.hget(
            self.JOB_STATUS_KEY.format(job_id=job_id), "callback_token"
        )

    async def get_next_job(self) -> KaggleJob | None:
        if not self.redis_client:
            return None

        results = await self.redis_client.zrange(self.JOB_QUEUE_KEY, 0, 0, withscores=True)
        if not results:
            return None

        job_id = results[0][0]
        job_key = self.JOB_STATUS_KEY.format(job_id=job_id)
        job_data = await self.redis_client.hgetall(job_key)

        if not job_data:
            await self.redis_client.zrem(self.JOB_QUEUE_KEY, job_id)
            return None

        return KaggleJob(
            job_id=job_data.get("job_id", job_id),
            task_type=KaggleTaskType(job_data.get("task_type", "data_processing")),
            payload=json.loads(job_data.get("payload", "{}")),
            priority=int(job_data.get("priority", "5")),
            estimated_hours=float(job_data.get("estimated_hours", "2.0")),
            status=job_data.get("status", "unknown"),
            created_at=datetime.fromisoformat(
                job_data.get("created_at", datetime.now(UTC).replace(tzinfo=None).isoformat())
            ),
            retry_count=int(job_data.get("retry_count", "0")),
        )

    async def select_account_for_job(self, job: KaggleJob) -> KaggleAccount | None:
        available_accounts = [
            acc for acc in self.accounts.values() if acc.can_accept_task(job.estimated_hours)
        ]

        if not available_accounts:
            logger.warning(
                f"⚠️ No account available for job {job.job_id} (needs {job.estimated_hours}h)"
            )
            return None

        # Least-Recently-Used + Highest Remaining Hours rotation across the 6-node pool
        available_accounts.sort(
            key=lambda x: (
                x.last_used or datetime.min,
                -x.remaining_hours,
            )
        )
        return available_accounts[0]

    async def dispatch_job_to_kaggle(self, job: KaggleJob, account: KaggleAccount) -> bool:
        if not self.redis_client:
            return False

        try:
            kernel_payload = {
                "id": f"supremeai-{job.job_id}",
                "title": f"SupremeAI: {job.task_type.value} [{job.job_id}]",
                "code": self._generate_kernel_code(
                    job, await self.get_callback_token(job.job_id) or ""
                ),
                "dataset_sources": [],
                "kernel_sources": [],
                "kernel_type": "script",
                "is_private": True,
                # GPU for model fine-tuning and Dual-Brain continuous learning tasks
                # across the 6 accounts (180 hrs/week total).
                "enable_gpu": job.task_type
                in (
                    KaggleTaskType.MODEL_FINE_TUNING,
                    KaggleTaskType.TRAINING_RUN,
                    KaggleTaskType.SELF_HEALING_CODE,
                    KaggleTaskType.CUSTOMER_REASONING,
                ),
                "enable_internet": True,
                "category_ids": [],
                "language": "python",
            }

            response = await self.http_client.post(
                "https://www.kaggle.com/api/v1/kernels/push",
                json=kernel_payload,
                headers={"Kaggle-Username": account.username, "Kaggle-Key": account.api_key},
            )

            if response.status_code in (200, 201):
                job_key = self.JOB_STATUS_KEY.format(job_id=job.job_id)
                await self.redis_client.hset(
                    job_key, mapping={"status": "running", "assigned_account": account.account_id}
                )
                # Issue #439: remove from the pending queue — get_next_job()
                # only PEEKS, so without this the dispatcher re-pushed the same
                # running job forever.
                await self.redis_client.zrem(self.JOB_QUEUE_KEY, job.job_id)

                account.status = KaggleAccountStatus.IN_USE
                account.current_task = job.job_id
                account.last_used = datetime.now(UTC).replace(tzinfo=None)

                logger.info(f"🚀 Job {job.job_id} dispatched to Kaggle account {account.username}")
                return True
            else:
                logger.error("❌ Failed to dispatch job: status=%s", response.status_code)
                await self._record_dispatch_failure(job)
                return False

        except Exception as e:
            logger.error("❌ Error dispatching job: %s", type(e).__name__)
            await self._record_dispatch_failure(job)
            return False

    async def _record_dispatch_failure(self, job: KaggleJob) -> None:
        """Track retries honestly: exhausting max_retries fails the job loudly."""
        if not self.redis_client:
            return
        job_key = self.JOB_STATUS_KEY.format(job_id=job.job_id)
        retries = int(await self.redis_client.hget(job_key, "retry_count") or "0") + 1
        if retries >= job.max_retries:
            await self.redis_client.hset(
                job_key,
                mapping={"status": "failed", "error": f"dispatch failed {retries} times"},
            )
            await self.redis_client.zrem(self.JOB_QUEUE_KEY, job.job_id)
            logger.error(f"❌ Job {job.job_id} failed after {retries} dispatch attempts")
        else:
            await self.redis_client.hset(job_key, mapping={"retry_count": str(retries)})

    def _generate_kernel_code(self, job: KaggleJob, callback_token: str = "") -> str:
        """Real, executable kernel bodies per task type (issue #439).

        The pushed kernel downloads its payload dataset, performs REAL compute
        (LoRA fine-tune / ETL / batch inference), and reports REAL results via
        the token-authenticated callback.  Unsupported task types fail
        honestly — no placeholder, no fabricated success.
        """
        code = KERNEL_TEMPLATE
        code = code.replace("__JOB_ID__", job.job_id)
        code = code.replace("__TASK_TYPE__", job.task_type.value)
        code = code.replace("__CALLBACK_URL__", self.CALLBACK_URL)
        code = code.replace("__CALLBACK_TOKEN__", callback_token)
        code = code.replace("__PAYLOAD_JSON__", json.dumps(job.payload))
        return code

    async def get_queue_stats(self) -> dict[str, Any]:
        queue_length = 0
        if self.redis_client:
            queue_length = await self.redis_client.zcard(self.JOB_QUEUE_KEY)

        account_stats = {}
        for acc_id, acc in self.accounts.items():
            account_stats[acc.username] = {
                "remaining_hours": acc.remaining_hours,
                "status": acc.status.value,
                "current_task": acc.current_task,
            }

        return {
            "queue_length": queue_length,
            "accounts": account_stats,
            "total_weekly_gpu_hours": sum(acc.max_hours for acc in self.accounts.values()),
            "total_remaining_hours": sum(acc.remaining_hours for acc in self.accounts.values()),
            "active_nodes": len(self.accounts),
        }
