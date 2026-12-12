"""Zero-cost architecture: Configuration layer.

বাংলা: কনফিগারেশন স্তর — env-চালিত ZeroCostConfig ও তার singleton।
Split out of ``zero_cost_patch_phase1_4`` (P2 large-file split); that module
re-exports every public name, so existing imports keep working.
"""

from __future__ import annotations

import os

from pydantic import BaseModel, ConfigDict, Field

from core.monitoring.logging_config import logger

# ============================================================================
# CONFIGURATION LAYER — Dynamic, Zero-Hardcode, Env-Driven
# ============================================================================


class ZeroCostConfig(BaseModel):
    """
    Zero-Cost Architecture Configuration.

    বাংলা: সব ভ্যালু dynamic/env-driven। কোনো hardcode নেই।
    Missing env var = sensible default (Fail-Gentle for non-critical).
    """

    model_config = ConfigDict(extra="ignore", validate_default=True)

    # --- Phase 1: In-Process Queue Settings ---
    QUEUE_MAX_CONCURRENT_TASKS: int = Field(
        default_factory=lambda: int(os.getenv("ZERO_COST_MAX_CONCURRENT", "5")),
        description="Maximum concurrent tasks in in-process queue",
    )
    QUEUE_TASK_TIMEOUT_SECONDS: float = Field(
        default_factory=lambda: float(os.getenv("ZERO_COST_TASK_TIMEOUT", "300.0")),
        description="Default task timeout in seconds",
    )
    QUEUE_PRIORITY_LEVELS: int = Field(
        default_factory=lambda: int(os.getenv("ZERO_COST_PRIORITY_LEVELS", "5")),
        description="Number of priority levels (higher = more important)",
    )
    QUEUE_MAX_QUEUE_SIZE: int = Field(
        default_factory=lambda: int(os.getenv("ZERO_COST_MAX_QUEUE_SIZE", "100")),
        description="Maximum tasks waiting in queue",
    )
    QUEUE_BACKPRESSURE_THRESHOLD: float = Field(
        default_factory=lambda: float(os.getenv("ZERO_COST_BACKPRESSURE", "0.8")),
        description="Backpressure trigger (0.0-1.0)",
    )

    # --- Phase 2: Upstash Redis Settings ---
    UPSTASH_REDIS_URL: str | None = Field(
        default_factory=lambda: os.getenv("UPSTASH_REDIS_URL"),
        description="Upstash Redis URL (free tier)",
    )
    UPSTASH_REDIS_TOKEN: str | None = Field(
        default_factory=lambda: os.getenv("UPSTASH_REDIS_TOKEN"),
        description="Upstash Redis token for authentication",
    )
    REDIS_CACHE_TTL_SECONDS: int = Field(
        default_factory=lambda: int(os.getenv("REDIS_CACHE_TTL", "3600")),
        description="TTL for cached items in Redis",
    )
    REDIS_COORDINATION_PREFIX: str = Field(
        default_factory=lambda: os.getenv("REDIS_KEY_PREFIX", "supremeai:zca:"),
        description="Key prefix for coordination keys",
    )
    RATE_LIMIT_REDIS_CALLS_PER_DAY: int = Field(
        default_factory=lambda: int(os.getenv("UPSTASH_DAILY_LIMIT", "10000")),
        description="Upstash free tier daily limit",
    )

    # --- Phase 3: Self-Healing Circuit Breaker ---
    CIRCUIT_BREAKER_FAILURE_THRESHOLD: int = Field(
        default_factory=lambda: int(os.getenv("CB_FAILURE_THRESHOLD", "5")),
        description="Consecutive failures to open circuit",
    )
    CIRCUIT_BREAKER_COOLDOWN_SECONDS: float = Field(
        default_factory=lambda: float(os.getenv("CB_COOLDOWN", "30.0")),
        description="Cooldown before half-open transition",
    )
    CIRCUIT_BREAKER_HALF_OPEN_MAX_CALLS: int = Field(
        default_factory=lambda: int(os.getenv("CB_HALFOPEN_MAX", "3")),
        description="Max calls allowed in half-open state",
    )
    CIRCUIT_BREAKER_ADAPTIVE_ENABLED: bool = Field(
        default_factory=lambda: os.getenv("CB_ADAPTIVE", "true").lower() == "true",
        description="Enable adaptive threshold adjustment",
    )
    CIRCUIT_BREAKER_MIN_THRESHOLD: int = Field(
        default_factory=lambda: int(os.getenv("CB_MIN_THRESHOLD", "2")),
        description="Minimum adaptive threshold",
    )
    CIRCUIT_BREAKER_MAX_THRESHOLD: int = Field(
        default_factory=lambda: int(os.getenv("CB_MAX_THRESHOLD", "20")),
        description="Maximum adaptive threshold",
    )

    # --- Phase 4: Learning Engine ---
    LEARNING_ENABLED: bool = Field(
        default_factory=lambda: os.getenv("LEARNING_ENABLED", "true").lower() == "true",
        description="Enable performance learning engine",
    )
    LEARNING_SAMPLE_WINDOW: int = Field(
        default_factory=lambda: int(os.getenv("LEARNING_SAMPLE_WINDOW", "100")),
        description="Number of samples before recalculating",
    )
    LEARNING_CONFIDENCE_THRESHOLD: float = Field(
        default_factory=lambda: float(os.getenv("LEARNING_CONFIDENCE", "0.8")),
        description="Confidence level for applying learned values",
    )
    LEARNING_DECAY_FACTOR: float = Field(
        default_factory=lambda: float(os.getenv("LEARNING_DECAY", "0.95")),
        description="Decay factor for old samples (exponential)",
    )
    LEARNING_AUTO_TUNING_INTERVAL: int = Field(
        default_factory=lambda: int(os.getenv("LEARNING_TUNING_INTERVAL", "300")),
        description="Seconds between auto-tuning cycles",
    )

    # --- Global Settings ---
    SELF_HEALING_ENABLED: bool = Field(
        # Issue #1830: the documented/validated key is SELF_HEALING_ENABLED
        # (.env.example + core/configuration/config_validator.py) but the field only read
        # SELF_HEALING — the documented key had no effect. Canonical name
        # first, legacy name as backward-compat fallback.
        default_factory=lambda: (
            os.getenv("SELF_HEALING_ENABLED", os.getenv("SELF_HEALING", "true")).lower() == "true"
        ),
        description="Master switch for self-healing features",
    )
    OBSERVABILITY_DETAILED: bool = Field(
        default_factory=lambda: os.getenv("OBSERVABILITY_DETAILED", "false").lower() == "true",
        description="Enable detailed observability logging",
    )
    GRACEFUL_SHUTDOWN_TIMEOUT: float = Field(
        default_factory=lambda: float(os.getenv("GRACEFUL_SHUTDOWN_TIMEOUT", "30.0")),
        description="Timeout for graceful shutdown in seconds",
    )


# Singleton config instance
_zero_cost_config: ZeroCostConfig | None = None


def get_zero_cost_config() -> ZeroCostConfig:
    """Get or create Zero-Cost configuration singleton."""
    global _zero_cost_config
    if _zero_cost_config is None:
        _zero_cost_config = ZeroCostConfig()
        logger.info("Zero-Cost Architecture configuration initialized")
    return _zero_cost_config
