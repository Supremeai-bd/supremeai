"""Schema registry for database-controlled runtime configuration.

The registry contains only safe defaults and validation metadata. Operational
values remain in ``system_config``; immutable safety bounds stay in code.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class ConfigDefinition:
    key: str
    value_type: type | tuple[type, ...]
    default: Any
    category: str
    description: str
    minimum: float | None = None
    maximum: float | None = None
    allowed_values: tuple[Any, ...] = ()
    public: bool = False
    restart_required: bool = False

    def validate(self, value: Any) -> Any:
        types = self.value_type if isinstance(self.value_type, tuple) else (self.value_type,)
        # বাংলা: JSON body-তে tuple আসে না, list আসে — tuple-typed key-র জন্য
        # list গ্রহণ করে tuple-এ normalize করা হয় (নইলে navigation.user-এর মতো
        # key কখনোই PUT দিয়ে সেট করা যেত না)।
        if isinstance(value, list) and tuple in types:
            value = tuple(value)
        # bool হলো int-এর subclass — True/False যেন int/float key-তে ঢুকে না যায়।
        if isinstance(value, bool) and bool not in types:
            raise ValueError(f"{self.key} must be of type {self.value_type}")
        if not isinstance(value, self.value_type):
            raise ValueError(f"{self.key} must be of type {self.value_type}")
        if self.allowed_values and value not in self.allowed_values:
            raise ValueError(f"{self.key} must be one of {self.allowed_values}")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if self.minimum is not None and value < self.minimum:
                raise ValueError(f"{self.key} must be >= {self.minimum}")
            if self.maximum is not None and value > self.maximum:
                raise ValueError(f"{self.key} must be <= {self.maximum}")
        return value


REGISTRY: dict[str, ConfigDefinition] = {
    # --- Runtime ---
    "runtime.max_concurrency": ConfigDefinition(
        "runtime.max_concurrency", int, 5, "runtime", "Maximum concurrent runtime tasks", 1, 100
    ),
    "runtime.max_prompt_chars": ConfigDefinition(
        "runtime.max_prompt_chars",
        int,
        20000,
        "runtime",
        "Maximum prompt size in characters",
        1000,
        200000,
        public=True,
    ),
    "runtime.retry_count": ConfigDefinition(
        "runtime.retry_count", int, 3, "runtime", "Retry count for provider calls", 0, 10
    ),
    "runtime.timeout_seconds": ConfigDefinition(
        "runtime.timeout_seconds", int, 60, "runtime", "Timeout for provider calls", 5, 600
    ),
    "runtime.browser_session_duration_minutes": ConfigDefinition(
        "runtime.browser_session_duration_minutes",
        int,
        30,
        "runtime",
        "Browser session duration in minutes",
        5,
        240,
    ),
    # --- Feature flags (public) ---
    "feature.self_healing": ConfigDefinition(
        "feature.self_healing", bool, False, "feature", "Enable self-healing workflows", public=True
    ),
    "feature.cost_guard": ConfigDefinition(
        "feature.cost_guard", bool, True, "feature", "Enable cost guardrails", public=True
    ),
    "feature.chat": ConfigDefinition(
        "feature.chat", bool, True, "feature", "Enable chat", public=True
    ),
    "feature.research": ConfigDefinition(
        "feature.research", bool, True, "feature", "Enable research", public=True
    ),
    "feature.scheduled_tasks": ConfigDefinition(
        "feature.scheduled_tasks", bool, True, "feature", "Enable scheduled tasks", public=True
    ),
    "feature.browser": ConfigDefinition(
        "feature.browser", bool, False, "feature", "Enable browser automation", public=True
    ),
    "feature.billing": ConfigDefinition(
        "feature.billing", bool, True, "feature", "Enable billing", public=True
    ),
    "feature.rollout_percentage": ConfigDefinition(
        "feature.rollout_percentage",
        int,
        100,
        "feature",
        "Feature rollout percentage",
        0,
        100,
        public=True,
    ),
    # --- System ---
    "system.maintenance_mode": ConfigDefinition(
        "system.maintenance_mode",
        bool,
        False,
        "system",
        "Put public services into maintenance mode",
        public=True,
    ),
    "system.maintenance_message": ConfigDefinition(
        "system.maintenance_message",
        str,
        "",
        "system",
        "Maintenance message shown to users",
        public=True,
    ),
    "system.degraded_message": ConfigDefinition(
        "system.degraded_message",
        str,
        "Service is degraded. Some features may be unavailable.",
        "system",
        "Degraded-mode message",
        public=True,
    ),
    # বাংলা: root meta-profile (blueprint v2 §5) — core/services/system_modes.py পড়ে।
    # `system.maintenance_mode=true` (legacy) এখনো "maintenance" হিসেবে মানা হয়।
    "system_modes.active": ConfigDefinition(
        "system_modes.active",
        str,
        "normal",
        "system",
        "Operational mode: normal | degraded | maintenance | lockdown",
        allowed_values=("normal", "degraded", "maintenance", "lockdown"),
        public=True,
    ),
    "plans.catalog": ConfigDefinition(
        "plans.catalog",
        dict,
        None,
        "limits",
        "Per-plan overrides {plan: {price_usd, requests_per_minute, ...}} (core/services/plans_ssot.py)",
    ),
    "ai_models.catalog": ConfigDefinition(
        "ai_models.catalog",
        dict,
        None,
        "provider",
        "Model alias catalog {alias: {id, provider, tier}} (core/services/ai_models_catalog.py)",
    ),
    # --- Branding (public) ---
    "branding.product_name": ConfigDefinition(
        "branding.product_name", str, "SupremeAI", "branding", "Product name", public=True
    ),
    "branding.support_url": ConfigDefinition(
        "branding.support_url", str, "", "branding", "Support URL", public=True
    ),
    "branding.status_page_url": ConfigDefinition(
        "branding.status_page_url", str, "", "branding", "Status page URL", public=True
    ),
    # --- Navigation (public) ---
    "navigation.user": ConfigDefinition(
        "navigation.user",
        tuple,
        ("chat", "projects", "research", "scheduled_tasks", "profile", "settings"),
        "navigation",
        "User navigation items",
        public=True,
    ),
    # --- Limits ---
    "limits.daily_usage": ConfigDefinition(
        "limits.daily_usage", int, 1000, "limits", "Daily usage limit", 0, 100000, public=True
    ),
    "limits.monthly_usage": ConfigDefinition(
        "limits.monthly_usage", int, 10000, "limits", "Monthly usage limit", 0, 1000000, public=True
    ),
    # --- Provider/Model ---
    "provider.default_model_chat": ConfigDefinition(
        "provider.default_model_chat",
        str,
        "moonshot/kimi-k2",
        "provider",
        "Default model for chat",
        public=True,
    ),
    "provider.fallback_order": ConfigDefinition(
        "provider.fallback_order",
        tuple,
        ("moonshot/kimi-k2", "deepseek/deepseek-v3", "gemini/flash-2.0"),
        "provider",
        "Provider fallback order",
    ),
    # --- Legacy keys already read through ConfigService / supabase get_config ---
    # বাংলা: Phase 0 — এই key-গুলো আগে থেকেই runtime-এ পড়া হয় কিন্তু registry-তে ছিল না,
    # তাই PUT /config/{key} এগুলো validate করতে পারত না। default=None রাখা হয়েছে যাতে
    # read-path-এ caller-এর নিজের default-ই জেতে (আচরণ অপরিবর্তিত); শুধু type-guard যোগ হলো।
    **{
        key: ConfigDefinition(key, dict, None, category, description)
        for key, category, description in (
            ("model_registry", "provider", "Model catalog override (core/brain/model_registry.py)"),
            (
                "model_cost_per_1k",
                "provider",
                "Per-model cost table (core/brain/economic_optimizer.py)",
            ),
            (
                "model_branding_map",
                "branding",
                "Model/provider display branding (core/utils/branding.py)",
            ),
            ("rate_limit_tiers", "limits", "Rate-limit tier table (core/rate_limit.py)"),
            (
                "endpoint_overrides",
                "limits",
                "Per-endpoint rate-limit overrides (core/rate_limit.py)",
            ),
            (
                "circuit_breaker_configs",
                "runtime",
                "Circuit-breaker settings (core/resilience/circuit_breaker.py)",
            ),
            (
                "health_monitor_thresholds",
                "runtime",
                "Health monitor thresholds (core/health/health_monitor.py)",
            ),
            ("middleware_health_threshold", "runtime", "Health-aware middleware thresholds"),
            ("guardian_ai_temperature", "llm", "Guardian AI LLM params"),
            ("daily_learner_max_tokens", "llm", "Daily learner LLM params"),
            ("self_improve_max_tokens", "llm", "Refactor proposer LLM params"),
            ("swarm_max_tokens", "llm", "Swarm coordination LLM params"),
        )
    },
    "llm_max_tokens_diagram": ConfigDefinition(
        "llm_max_tokens_diagram", int, None, "llm", "Diagram parser max_tokens", 64, 32768
    ),
    "llm_max_tokens_video": ConfigDefinition(
        "llm_max_tokens_video", int, None, "llm", "Video-to-code max_tokens", 64, 32768
    ),
    "retry_budget_max_tokens": ConfigDefinition(
        "retry_budget_max_tokens",
        (int, float),
        None,
        "runtime",
        "Retry budget bucket size",
        1,
        100000,
    ),
    "retry_budget_refill_rate": ConfigDefinition(
        "retry_budget_refill_rate",
        (int, float),
        None,
        "runtime",
        "Retry budget refill rate per second",
        0,
        10000,
    ),
    "marketplace.resource_sources": ConfigDefinition(
        "marketplace.resource_sources",
        tuple,
        None,
        "marketplace",
        "Enabled resource catalog sources",
    ),
}


def get_definition(key: str) -> ConfigDefinition | None:
    return REGISTRY.get(key)


def validate_value(key: str, value: Any) -> Any:
    definition = get_definition(key)
    if definition is None:
        raise KeyError(f"Unknown configuration key: {key}")
    return definition.validate(value)


def safe_defaults(*, public_only: bool = False) -> dict[str, Any]:
    return {
        key: definition.default
        for key, definition in REGISTRY.items()
        if not public_only or definition.public
    }


def schema(*, public_only: bool = False) -> list[dict[str, Any]]:
    return [
        {
            "key": definition.key,
            "type": definition.value_type.__name__
            if isinstance(definition.value_type, type)
            else "value",
            "category": definition.category,
            "description": definition.description,
            "minimum": definition.minimum,
            "maximum": definition.maximum,
            "allowed_values": list(definition.allowed_values),
            "public": definition.public,
            "restart_required": definition.restart_required,
        }
        for definition in REGISTRY.values()
        if not public_only or definition.public
    ]


__all__ = [
    "ConfigDefinition",
    "REGISTRY",
    "get_definition",
    "safe_defaults",
    "schema",
    "validate_value",
]
