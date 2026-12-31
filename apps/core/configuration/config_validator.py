"""
SupremeAI Configuration Validator — Fail-Fast at Startup
🔬 Evolution v3.0: Schema-based environment variable validation

Validates ALL required environment variables at startup.
Provides clear error messages for misconfiguration.

Single source of truth (issue #1260, Wave 3.4): the canonical env-key
vocabulary lives in ``core/config_classification.py::CONFIG_SPECS``.
``CONFIG_SCHEMA`` below is a *derived view* of that registry — it declares
WHICH classified keys this schema validates at startup (a validator-policy
decision that cannot be filtered out of CONFIG_SPECS attributes, see the
comment on ``_CONFIG_SCHEMA_ORDER``), then builds one ``VarDefinition`` per
key, resolving names/aliases through the canonical registry. A key renamed
or removed in CONFIG_SPECS fails loudly here at import time instead of
silently drifting.

Usage:
    from core.configuration.config_validator import validate_config, ConfigValidationResult

    result = validate_config()
    if not result.is_valid:
        logger.debug(result.format_errors())
        sys.exit(1)
"""

from __future__ import annotations

import json
import os
import re
import secrets
import sys
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

# Issue #542 (BE-10): unify the JWT secret floor with the other validators.
# Issue #1260 (Wave 3.4): CONFIG_SCHEMA derives from the canonical CONFIG_SPECS.
from core.configuration.config_classification import get_config_spec
from core.configuration.config_parsers import parse_origin_list
from core.monitoring.logging_config import logger
from core.secret_policy import (
    JWT_SECRET_DEPRECATED_ENV,
    JWT_SECRET_ENV,
    JWT_SECRET_MIN_LENGTH,
    resolve_jwt_secret_env,
)
from pydantic import (
    BaseModel,
    Field,
    SecretStr,
    ValidationInfo,
    field_validator,
    model_validator,
)


class VarType(StrEnum):
    STRING = "string"
    URL = "url"
    INTEGER = "integer"
    FLOAT = "float"
    BOOLEAN = "boolean"
    LIST = "list"
    ENUM = "enum"


# error/warning/info are all canonical members — one source now.
from core.contracts.canonical import Severity


@dataclass
class VarDefinition:
    """Definition of an environment variable to validate."""

    name: str
    var_type: VarType = VarType.STRING
    required: bool = False
    default: Any = None
    description: str = ""
    pattern: str | None = None  # Regex pattern
    min_value: int | float | None = None
    max_value: int | float | None = None
    allowed_values: list[str] | None = None  # For ENUM type
    severity: Severity = Severity.ERROR
    examples: list[str] = field(default_factory=list)


@dataclass
class ValidationError:
    """Single validation error/warning."""

    var_name: str
    severity: Severity
    message: str
    actual_value: str | None = None
    suggestion: str | None = None


@dataclass
class ConfigValidationResult:
    """Complete validation result."""

    is_valid: bool
    errors: list[ValidationError] = field(default_factory=list)
    warnings: list[ValidationError] = field(default_factory=list)
    validated_vars: dict[str, Any] = field(default_factory=dict)

    def format_errors(self) -> str:
        """Format all errors for display."""
        lines = ["=" * 60, "❌ CONFIGURATION VALIDATION FAILED", "=" * 60]

        for err in self.errors:
            icon = "🚨" if err.severity == Severity.ERROR else "⚠️"
            lines.append(f"\n{icon} [{err.severity.value.upper()}] {err.var_name}")
            lines.append(f"   {err.message}")
            if err.actual_value:
                sensitive = any(
                    token in err.var_name.upper()
                    for token in ("SECRET", "KEY", "TOKEN", "PASSWORD", "CREDENTIAL")
                )
                display_value = "[REDACTED]" if sensitive else err.actual_value
                lines.append(f"   Actual value: '{display_value}'")
            if err.suggestion:
                lines.append(f"   💡 Suggestion: {err.suggestion}")

        lines.extend(
            ["", "-" * 40, f"Total errors: {len(self.errors)}, Warnings: {len(self.warnings)}"]
        )
        return "\n".join(lines)


# ==========================================================================
# CONFIGURATION SCHEMA — derived view over the canonical CONFIG_SPECS
# ==========================================================================
# Which classified keys this startup schema validates is validator POLICY, not
# a classification property: e.g. 112 CONFIG_SPECS entries share the exact
# (conditional, secret)/(env, vault)/(backend) signature of GEMINI_API_KEY but
# are deliberately not startup-validated, so no attribute filter can reproduce
# this subset. It is therefore an explicit ordered tuple, cross-checked against
# CONFIG_SPECS at import time by _build_config_schema(): renaming/removing a
# classified key breaks import here with a precise message instead of drifting.
#
# Validator-specific semantics (var_type / required / bounds / severity) live
# in _CONFIG_SCHEMA_PROFILES. USER_CORS_ORIGINS is validated under its legacy
# name but resolves through the canonical CORS_ORIGINS spec via the registry's
# alias map — proof the derivation is alias-aware. Descriptions stay the
# curated validator text: the CONFIG_SPECS descriptions for these keys are
# still auto-classification placeholders — curate CONFIG_SPECS first, then
# switch the builder over to spec.description.
#
# Keys NOT yet classified in CONFIG_SPECS stay as full definitions in
# _CONFIG_SCHEMA_OVERRIDES (issue #1260 follow-up: adopt them into
# CONFIG_SPECS, then move them into _CONFIG_SCHEMA_PROFILES).

_CONFIG_SCHEMA_ORDER: tuple[str, ...] = (
    # --- Core ---
    "ENV",
    "PORT",
    "HOST",
    # --- Backend URLs ---
    "BACKEND_URL",
    # --- CORS ---
    "USER_CORS_ORIGINS",
    "ADMIN_CORS_ORIGINS",
    # --- Security ---
    JWT_SECRET_ENV,
    "ENFORCE_ANTI_HACKING",
    # --- Database ---
    "DATABASE_URL",
    # --- LLM Providers ---
    "GEMINI_API_KEY",
    "GROQ_API_KEY",
    "OPENROUTER_API_KEY",
    # --- Rate Limits ---
    "GEMINI_RPM_LIMIT",
    "GROQ_RPM_LIMIT",
    "OPENROUTER_RPM_LIMIT",
    # --- Scraper Service ---
    "SCRAPER_MAX_CONCURRENCY",
    "SCRAPER_TIMEOUT_SECONDS",
    # --- Feature Flags ---
    "SELF_HEALING_ENABLED",
    "COST_GUARD_ENABLED",
)


@dataclass(frozen=True)
class _VarProfile:
    """Startup-validator semantics for one classified key (see profiles map)."""

    description: str = ""
    var_type: VarType = VarType.STRING
    required: bool = False
    default: Any = None
    pattern: str | None = None  # Regex pattern
    min_value: int | float | None = None
    max_value: int | float | None = None
    allowed_values: tuple[str, ...] | None = None  # For ENUM type
    severity: Severity = Severity.ERROR
    examples: tuple[str, ...] = ()


_CONFIG_SCHEMA_PROFILES: dict[str, _VarProfile] = {
    "ENV": _VarProfile(
        var_type=VarType.ENUM,
        required=True,
        allowed_values=("local", "development", "test", "staging", "production"),
        description="Application environment",
        examples=("development", "production", "local", "test"),
    ),
    "PORT": _VarProfile(
        var_type=VarType.INTEGER,
        default=8080,
        min_value=1024,
        max_value=65535,
        description="Server port",
    ),
    "HOST": _VarProfile(default="0.0.0.0", description="Server bind address"),
    "BACKEND_URL": _VarProfile(
        var_type=VarType.URL,
        required=True,
        severity=Severity.WARNING,
        pattern=r"^https?://.+",
        description="Public backend URL",
        examples=("https://api.example.com",),
    ),
    "USER_CORS_ORIGINS": _VarProfile(
        var_type=VarType.LIST,
        default=[],
        description="Allowed CORS origins for user portal",
        examples=('["https://supremeai.web.app"]',),
    ),
    "ADMIN_CORS_ORIGINS": _VarProfile(
        var_type=VarType.LIST,
        default=[],
        description="Allowed CORS origins for admin portal",
    ),
    JWT_SECRET_ENV: _VarProfile(
        var_type=VarType.STRING,
        required=True,
        severity=Severity.ERROR,
        # Issue #542 (BE-10): was 32, which let a too-short secret pass boot
        # validation and blow up mid-request when settings.jwt_secret raised
        # RuntimeError (>=64 floor). Now shares JWT_SECRET_MIN_LENGTH with
        # config_secrets.py and env_validator.py.
        # Issue #567 (BE-16): canonical env-var name; JWT_SECRET is accepted
        # as a deprecated alias in _validate_var with a deprecation warning.
        min_value=JWT_SECRET_MIN_LENGTH,
        description=f"JWT signing secret (min {JWT_SECRET_MIN_LENGTH} chars)",
        examples=("your-super-secret-key-at-least-64-bytes-change-me-0123456789abcdef-abcdef",),
    ),
    "ENFORCE_ANTI_HACKING": _VarProfile(
        var_type=VarType.BOOLEAN,
        default=False,
        description="Enable anti-hacking measures",
    ),
    "GEMINI_API_KEY": _VarProfile(
        var_type=VarType.STRING,
        severity=Severity.INFO,
        description="Google Gemini API key",
    ),
    "GROQ_API_KEY": _VarProfile(
        var_type=VarType.STRING,
        severity=Severity.INFO,
        description="Groq API key",
    ),
    "OPENROUTER_API_KEY": _VarProfile(
        var_type=VarType.STRING,
        severity=Severity.INFO,
        description="OpenRouter API key",
    ),
    "GEMINI_RPM_LIMIT": _VarProfile(
        var_type=VarType.INTEGER, default=9, min_value=1, max_value=1000
    ),
    "GROQ_RPM_LIMIT": _VarProfile(
        var_type=VarType.INTEGER, default=28, min_value=1, max_value=1000
    ),
    "OPENROUTER_RPM_LIMIT": _VarProfile(
        var_type=VarType.INTEGER,
        default=19,
        min_value=1,
        max_value=1000,
    ),
}

_CONFIG_SCHEMA_OVERRIDES: dict[str, VarDefinition] = {
    "DATABASE_URL": VarDefinition(
        name="DATABASE_URL",
        var_type=VarType.URL,
        severity=Severity.WARNING,
        description="Database connection URL",
    ),
    "SCRAPER_MAX_CONCURRENCY": VarDefinition(
        name="SCRAPER_MAX_CONCURRENCY",
        var_type=VarType.INTEGER,
        default=3,
        min_value=1,
        max_value=10,
    ),
    "SCRAPER_TIMEOUT_SECONDS": VarDefinition(
        name="SCRAPER_TIMEOUT_SECONDS",
        var_type=VarType.INTEGER,
        default=45,
        min_value=10,
        max_value=300,
    ),
    "SELF_HEALING_ENABLED": VarDefinition(
        name="SELF_HEALING_ENABLED",
        var_type=VarType.BOOLEAN,
        default=True,
        description="Enable self-healing mode",
    ),
    "COST_GUARD_ENABLED": VarDefinition(
        name="COST_GUARD_ENABLED",
        var_type=VarType.BOOLEAN,
        default=True,
        description="Enable cost guard",
    ),
}


def _build_config_schema() -> list[VarDefinition]:
    """Derive CONFIG_SCHEMA from CONFIG_SPECS + startup-validator profiles.

    Fails loudly when the startup-validation policy and the canonical registry
    drift apart (unclassified key, missing profile, renamed spec).
    """
    schema: list[VarDefinition] = []
    for name in _CONFIG_SCHEMA_ORDER:
        override = _CONFIG_SCHEMA_OVERRIDES.get(name)
        if override is not None:
            schema.append(override)
            continue
        spec = get_config_spec(name)
        if spec is None:
            raise RuntimeError(
                f"CONFIG_SCHEMA member {name!r} is not classified in "
                "core/config_classification.py CONFIG_SPECS (issue #1260). "
                "Classify it there (or add it to _CONFIG_SCHEMA_OVERRIDES with "
                "a reason) before startup validation can use it."
            )
        try:
            profile = _CONFIG_SCHEMA_PROFILES[name]
        except KeyError as exc:
            raise RuntimeError(
                f"CONFIG_SCHEMA member {name!r} has no _CONFIG_SCHEMA_PROFILES "
                "entry — declare its validation semantics (var_type/required/"
                "bounds) in core/config_validator.py."
            ) from exc
        schema.append(
            VarDefinition(
                name=name,
                var_type=profile.var_type,
                required=profile.required,
                default=profile.default,
                # Curated validator text; spec.description is intentionally NOT
                # used yet (auto-classified placeholders, see block comment).
                description=profile.description,
                pattern=profile.pattern,
                min_value=profile.min_value,
                max_value=profile.max_value,
                allowed_values=list(profile.allowed_values)
                if profile.allowed_values is not None
                else None,
                severity=profile.severity,
                examples=list(profile.examples),
            )
        )
    return schema


CONFIG_SCHEMA: list[VarDefinition] = _build_config_schema()


def _validate_var(var_def: VarDefinition, settings_obj: Any = None) -> ValidationError | None:
    """Validate a single environment variable."""
    raw_value = os.getenv(var_def.name)
    if not raw_value and var_def.name == JWT_SECRET_ENV:
        # Issue #567 (BE-16): JWT_SECRET is the deprecated alias — accepted
        # so legacy deploys keep validating; resolve_jwt_secret_env() emits
        # the deprecation warning when the alias is what satisfied the var.
        # Returns "" when neither var is set → None lets the settings_obj
        # fallback below still run (non-prod generated secret, vault, …).
        raw_value = resolve_jwt_secret_env() or None

    if raw_value is None and settings_obj is not None:
        prop_name = var_def.name.lower()
        if var_def.name == JWT_SECRET_ENV:
            # Issue #567 (BE-16): the settings attribute is `jwt_secret`, not
            # the canonical env-var name lowercased.
            prop_name = "jwt_secret"
        if hasattr(settings_obj, prop_name):
            try:
                val = getattr(settings_obj, prop_name)
                if val:
                    from pydantic import SecretStr

                    if isinstance(val, SecretStr):
                        raw_value = val.get_secret_value()
                    else:
                        raw_value = str(val)
            except Exception as exc:  # best-effort settings read — fallback to default
                import logging

                logging.getLogger(__name__).debug(
                    "[config_validator] failed to read '%s' from settings: %s", prop_name, exc
                )

    value = raw_value if raw_value is not None else var_def.default

    # Check required
    if var_def.required and value is None:
        return ValidationError(
            var_name=var_def.name,
            severity=var_def.severity,
            message=f"Required variable is not set. {var_def.description}",
            suggestion=f"Set {var_def.name}={'<value>' if not var_def.examples else var_def.examples[0]}",
        )

    # Use default if empty
    if value is None:
        return None

    # Type-specific validation
    if var_def.var_type == VarType.URL and value:
        if not re.match(var_def.pattern or r"^https?://.+", str(value)):
            return ValidationError(
                var_name=var_def.name,
                severity=var_def.severity,
                message=f"Invalid URL format: '{value}'",
                suggestion="URL must start with http:// or https://",
                actual_value=str(value),
            )

    elif var_def.var_type == VarType.ENUM and var_def.allowed_values:
        if str(value) not in var_def.allowed_values:
            return ValidationError(
                var_name=var_def.name,
                severity=var_def.severity,
                message=f"Invalid value: '{value}'. Must be one of: {var_def.allowed_values}",
                actual_value=str(value),
            )

    elif var_def.var_type == VarType.INTEGER:
        try:
            int_val = int(value)
            if var_def.min_value is not None and int_val < var_def.min_value:
                return ValidationError(
                    var_name=var_def.name,
                    severity=Severity.WARNING,
                    message=f"Value {int_val} below minimum {var_def.min_value}",
                )
            if var_def.max_value is not None and int_val > var_def.max_value:
                return ValidationError(
                    var_name=var_def.name,
                    severity=Severity.WARNING,
                    message=f"Value {int_val} above maximum {var_def.max_value}",
                )
        except (ValueError, TypeError):
            return ValidationError(
                var_name=var_def.name,
                severity=var_def.severity,
                message=f"Invalid integer: '{value}'",
            )

    elif var_def.var_type == VarType.BOOLEAN:
        if str(value).lower() not in ("true", "false", "1", "0", "", "none"):
            return ValidationError(
                var_name=var_def.name,
                severity=Severity.WARNING,
                message=f"Invalid boolean: '{value}'. Use true/false/1/0",
            )

    elif var_def.var_type == VarType.STRING:
        if var_def.min_value is not None and len(str(value)) < var_def.min_value:
            return ValidationError(
                var_name=var_def.name,
                severity=var_def.severity,
                message=f"Value length {len(str(value))} below minimum {var_def.min_value} characters",
            )
        if var_def.max_value is not None and len(str(value)) > var_def.max_value:
            return ValidationError(
                var_name=var_def.name,
                severity=var_def.severity,
                message=f"Value length {len(str(value))} above maximum {var_def.max_value} characters",
            )

    # Pattern match
    if var_def.pattern and value:
        if not re.match(var_def.pattern, str(value)):
            return ValidationError(
                var_name=var_def.name,
                severity=var_def.severity,
                message=f"Value doesn't match pattern {var_def.pattern}",
                actual_value=str(value),
            )

    return None


def validate_config() -> ConfigValidationResult:
    """Validate all configuration variables. Returns validation result."""
    from core.config import settings

    errors = []
    warnings = []
    validated = {}

    for var_def in CONFIG_SCHEMA:
        error = _validate_var(var_def, settings)

        # Retrieve final value
        raw = os.getenv(var_def.name)
        if raw is None:
            prop_name = var_def.name.lower()
            if hasattr(settings, prop_name):
                val = getattr(settings, prop_name)
                if val:
                    from pydantic import SecretStr

                    if isinstance(val, SecretStr):
                        raw = val.get_secret_value()
                    else:
                        raw = str(val)

        validated[var_def.name] = raw if raw is not None else var_def.default

        if error:
            if error.severity == Severity.ERROR:
                errors.append(error)
            else:
                warnings.append(error)

    return ConfigValidationResult(
        is_valid=len(errors) == 0,
        errors=errors,
        warnings=warnings,
        validated_vars=validated,
    )


def print_config_summary() -> None:
    """Print masked configuration summary for debugging."""
    logger.debug("\n" + "=" * 50)
    logger.debug("🔧 Configuration Summary")
    logger.debug("=" * 50)

    sensitive_keys = ("SECRET", "KEY", "PASSWORD", "TOKEN")

    for var_def in CONFIG_SCHEMA:
        value = os.getenv(var_def.name, var_def.default)
        if value is None:
            display = "⟨not set⟩"
        elif any(s in var_def.name for s in sensitive_keys):
            display = "*****" if len(str(value)) > 0 else "⟨empty⟩"
        else:
            display = str(value)[:50] + ("..." if len(str(value)) > 50 else "")

        req_marker = " ✗" if var_def.required and value is None else " ✓"
        logger.debug(f"  {var_def.name:<30} = {display:<55}{req_marker}")

    logger.debug("=" * 50 + "\n")


# =============================================================================


# ===========================================================================
# CONFIG MERGE (Issue #1086): নিচের সেকশনটি core/config_validation.py থেকে নির্ভিক্ত
# বহন — SettingsValidationMixin (Settings-এর Pydantic ভ্যালিডেটর), ConfigCheck/
# ConfigValidationReport (Pydantic রিপোর্ট) এবং env-লেভেল চেক ইঞ্জিন। এক-ইঞ্জিন
# চুক্তি: schema-চালিত validate_config() ও Pydantic রিপোর্ট এখন এক মডিউলে —
# দুই রায়ের ড্রিফট (#1030/#1031/#1032-এর ভুয়া-সবুজ প্যাটার্ন) কাঠামোগতভাবে বন্ধ।
# core/config_validation.py এখন re-export shim (৬ importer অপরিবর্তিত)।
# ===========================================================================

# Public platform apex domains that must NEVER appear as bare entries in
# production/staging ALLOWED_HOSTS (see validate_allowed_hosts for rationale:
# suffix-based Host matching would trust every subdomain of the platform).
PLATFORM_APEX_HOSTS: frozenset[str] = frozenset(
    {
        "onrender.com",
        "render.com",
        "vercel.app",
        "netlify.app",
        "workers.dev",
        "pages.dev",
        "firebaseapp.com",
        "web.app",
        "amplifyapp.com",
        "herokuapp.com",
    }
)


class SettingsValidationMixin:
    FORMAT_PATTERNS = {
        "supabase_url": r"^https?://.*\.supabase\.(co|com)$",
        # বাংলা মন্তব্য (#3160-শ্রেণির ফিক্স, 2026-12-31): স্ট্যান্ডার্ড Redis URL-এ
        # ঐচ্ছিক ডাটাবেস-সাফিক্স (redis://host:port/N) বৈধ — লোকাল/CI Redis-এর সর্বজনীন
        # রূপ (redis://127.0.0.1:6379/0), রিপোর নিজের টেস্টগুলোও এই রূপই ব্যবহার করে।
        # আগের প্যাটার্ন `/N` ছাড়া রূপ প্রত্যাখ্যান করত — ফলে nightly full-suite-এর
        # লোকাল-Redis চালানো রানে Settings বুট-ই ব্যর্থ হয়ে সব কালেকশন ভেঙে যেত।
        "redis_url": r"^redis://[^:]+:\d+(/\d+)?$|^rediss://.*$",
        "database_url": r"^postgresql(ql)?://[^:]+:[^@]+@[^:/]+:\d+/[^/]+$",
    }

    FIX_SUGGESTIONS = {
        "supabase_database_url": "Set SUPABASE_DATABASE_URL in Render dashboard. Format: postgresql://:@:/",
        "redis_url": "Set REDIS_URL for Upstash Redis. Get URL from: https://console.upstash.io/redis",
    }

    _QUOTA_EXHAUSTED_OR_RETIRED_GEMINI_MODELS: frozenset[str] = frozenset(
        {
            "gemini-2.0-flash",
            "gemini/gemini-2.0-flash",
            "models/gemini-2.0-flash",
            "gemini-2.5-flash",
            "gemini/gemini-2.5-flash",
            "models/gemini-2.5-flash",
            "gemini-2.5-pro",
            "gemini/gemini-2.5-pro",
            "models/gemini-2.5-pro",
        }
    )

    @field_validator(
        "gemini_model_name",
        "model_coding",
        "model_vision",
        "model_chat",
        "model_general",
        "model_multilingual",
        mode="before",
        check_fields=False,
    )
    @classmethod
    def remap_deprecated_gemini_model_env(cls, v: Any) -> Any:
        if isinstance(v, str):
            stripped = v.strip()
            if not stripped or stripped.lower() in cls._QUOTA_EXHAUSTED_OR_RETIRED_GEMINI_MODELS:
                return "gemini/gemini-flash-lite-latest"
        return v

    @field_validator("*", mode="before")
    @classmethod
    def validate_env_vars(cls, value: Any, info: ValidationInfo) -> Any:
        import re

        if value is None:
            return value
        if isinstance(value, str) and value.strip() == "":
            defaults = {
                "bhasha_cache_ttl_hours": 24,
                "bhasha_min_quality": 0.7,
                "bhasha_max_cache": 10000,
                "bhasha_batch_concurrency": 5,
                "port": 8080,
                "llm_connect_timeout": 5.0,
                "llm_read_timeout": 30.0,
                "llm_write_timeout": 5.0,
                "llm_pool_timeout": 5.0,
                "llm_max_connections": 100,
                "llm_max_keepalive": 20,
                "latency_window_size": 20,
                "latency_normalization_ms": 1000.0,
                "min_provider_weight": 0.01,
                "circuit_failure_threshold": 5,
                "circuit_success_rate_floor": 0.5,
                "circuit_cooldown_seconds": 30.0,
                "max_routing_attempts": 3,
                "llm_cache_max_size": 500,
                "llm_cache_default_ttl": 3600,
            }
            if info.field_name and info.field_name.lower() in defaults:
                return defaults[info.field_name.lower()]
        var_name = info.field_name
        if var_name in cls.FORMAT_PATTERNS:
            pattern = cls.FORMAT_PATTERNS[var_name]
            if isinstance(value, str) and not re.match(pattern, value):
                suggestion = cls.FIX_SUGGESTIONS.get(var_name, "Check format.")
                raise ValueError(f"Invalid format for {var_name}. Expected {pattern}. {suggestion}")
        return value

    @field_validator(
        "user_cors_origins",
        "admin_cors_origins",
        "allowed_hosts",
        "admin_emails",
        "idempotency_critical_paths",
        "prompt_blocked_patterns",
        "supremeai_public_paths",
        mode="before",
        check_fields=False,
    )
    @classmethod
    def parse_comma_separated_list(cls, v):
        if isinstance(v, str):
            if v.strip() == "":
                return []
            if "[" in v and "]" in v:
                try:
                    parsed = json.loads(v)
                    if isinstance(parsed, list):
                        return [str(x) for x in parsed]
                except Exception as e:
                    logger.debug(f"JSON parsing failed for admin_emails: {e}")
            return [i.strip() for i in v.split(",") if i.strip()]
        return v

    @field_validator("env")
    @classmethod
    def validate_env(cls, value: str) -> str:
        allowed = {"local", "staging", "production", "test"}
        if value.lower() not in allowed:
            raise ValueError(f"ENV must be one of {allowed}, got '{value}'")
        return value.lower()

    @field_validator("admin_authorized", "autofix_authorized", mode="before")
    @classmethod
    def validate_boolean_flags(cls, v: Any) -> bool:
        if isinstance(v, bool):
            return v
        if isinstance(v, str):
            return v.strip().lower() in ("true", "1", "yes")
        return bool(v)

    @field_validator("debug", mode="before")
    @classmethod
    def validate_debug_mode(cls, v: Any, info: ValidationInfo) -> bool:
        env = info.data.get("env", "local")
        if env in {"production", "staging"}:
            if str(v).lower() == "true" and (
                os.getenv("debug", "").lower() == "true" or os.getenv("DEBUG", "").lower() == "true"
            ):
                raise ValueError(
                    "Explicitly setting debug=True is PROHIBITED in production/staging."
                )
            return False
        return bool(v)

    @field_validator("docs_password", mode="before")
    @classmethod
    def validate_docs_password(
        cls, v: str | SecretStr | None, info: ValidationInfo
    ) -> str | SecretStr:
        if "pytest" in sys.modules:
            return v or ""
        # বাংলা: আগের অটো-জেনারেট লজিক সরানো হয়েছে — ওটা প্রোডাকশনে
        # "কেউ জানা নেই এমন" একটা র‍্যান্ডম পাসওয়ার্ড বসিয়ে validate_all-এর
        # ফেইল-ফাস্টকে নীরবে বাইপাস করত। এখন খালি মান যেভাবে আছে তেমনই
        # যায়, আর validate_all পলিসি অনুযায়ী fail-closed সিদ্ধান্ত নেয়।
        return v or ""

    @model_validator(mode="after")
    def validate_all(self):
        """Consolidated boot-time validation for non-test runtime environments."""
        if "pytest" in sys.modules or os.getenv("CI") == "true":
            return self

        if self.env in {"production", "staging"} and self.docs_auth_enabled:
            pwd = self.docs_password.get_secret_value() if self.docs_password else ""
            if not pwd:
                raise ValueError(
                    f"❌ {self.env.capitalize()} SUPREMEAI_DOCS_PASSWORD missing. Fail-fast triggered."
                )

        # বাংলা (P0 docs exposure policy): প্রোডাকশন/স্টেজিং-এ ডকুমেন্টেশন
        # স্পষ্টভাবে চালু (SUPREMEAI_DOCS_ENABLED=true) করলে শক্তিশালী
        # পাসওয়ার্ড বাধ্যতামূলক — "dev_password_only" বা ছোট পাসওয়ার্ডে
        # বুট ফেইল-ফাস্ট হবে। ডকুমেন্টেশন বন্ধ থাকলে পাসওয়ার্ড লাগে না।
        if (
            self.env in {"production", "staging"}
            and self.docs_enabled
            and not self.docs_password_ok
        ):
            raise ValueError(
                "❌ Production/staging docs exposure opted-in (SUPREMEAI_DOCS_ENABLED=true) "
                "but SUPREMEAI_DOCS_PASSWORD is missing, the dev fallback 'dev_password_only', "
                "or shorter than 12 characters. Fail-fast triggered — set a strong password "
                "or remove SUPREMEAI_DOCS_ENABLED to keep docs disabled."
            )

        # বাংলা (P0 admin secret policy): internal admin API-র X-Admin-Secret
        # গেটের জন্য আলাদা, শক্তিশালী SUPREMEAI_ADMIN_SECRET বাধ্যতামূলক।
        # docs_password-এ ফলব্যাক সরানো হয়েছে — পাবলিক রিপোর জানা
        # "dev_password_only" কখনোই প্রোডাকশন অ্যাডমিন সিক্রেট হতে পারবে না।
        if self.env in {"production", "staging"} and not self.admin_secret_ok:
            raise ValueError(
                "❌ Production/staging requires a strong SUPREMEAI_ADMIN_SECRET "
                "(>= 12 characters, never the dev fallback 'dev_password_only', and never "
                "equal to SUPREMEAI_DOCS_PASSWORD). Fail-fast triggered — the internal "
                "admin API stays locked without it."
            )

        def _secret_is_set(value: Any) -> bool:
            if value is None:
                return False
            get_secret_value = getattr(value, "get_secret_value", None)
            if callable(get_secret_value):
                value = get_secret_value()
            return bool(value)

        if self.env in {"production", "staging"}:
            # বাংলা মন্তব্য (#2566 / #2596 E1): শুধুমাত্র SUPREMEAI_API_KEY-ই
            # operator-facing critical key। 3rd-party provider keys
            # (Gemini/Groq/OpenRouter/OpenAI) server-side oil — vault/env-এ
            # বসে, operatorকে কখনো চাওয়া/চাল্টানো হয় না; boot "critical/missing"
            # ভাষায় তাদের আর গোনা হয় না।
            _LLM_CRITICAL_KEYS = [
                "SUPREMEAI_API_KEY",
            ]
            _PROVIDER_OIL_KEYS = [
                "GEMINI_API_KEY",
                "OPENROUTER_API_KEY",
                "GROQ_API_KEY",
                "OPENAI_API_KEY",
            ]
            # These integrations are optional at boot. Do not call a secret-loader
            # method that is not part of Settings, or force a vault/network fetch
            # while Pydantic is constructing the settings object. Check the
            # already-loaded in-memory cache and process environment only.
            cached_secrets = getattr(self, "_cached_secrets", {}) or {}

            def _key_present(name: str) -> bool:
                return _secret_is_set(cached_secrets.get(name)) or _secret_is_set(os.getenv(name))

            available = [k for k in _LLM_CRITICAL_KEYS if _key_present(k)]
            missing = [k for k in _LLM_CRITICAL_KEYS if k not in available]
            oil_present = [k for k in _PROVIDER_OIL_KEYS if _key_present(k)]
            if not available:
                logger.warning(
                    "🚨 BOOT-TIME ALERT: SUPREMEAI_API_KEY পাওয়া যায়নি (operator key)! "
                    f"Missing: {missing}. সব AI feature কাজ করবে না। Infisical / env var চেক করুন।"
                )
            else:
                logger.info("✅ BOOT-TIME: SUPREMEAI_API_KEY লোড হয়েছে (operator key ✓)।")
            if oil_present:
                logger.info(
                    f"ℹ️ BOOT-TIME: server-side provider oil configured: {oil_present} "
                    "(vault/env — operator-কোনো action নয়, #2566)।"
                )

        if self.env in {"production", "staging"}:
            # Older Settings variants expose these as SecretStr properties;
            # the current model may not. Optional billing secrets must never
            # crash application startup when the properties are absent.
            stripe_key_configured = _secret_is_set(
                getattr(self, "stripe_api_key", None)
            ) or _secret_is_set(os.getenv("STRIPE_API_KEY"))
            stripe_webhook_configured = _secret_is_set(
                getattr(self, "stripe_webhook_secret", None)
            ) or _secret_is_set(os.getenv("STRIPE_WEBHOOK_SECRET"))
            if not stripe_key_configured:
                logger.warning(
                    "⚠️ Stripe API key missing in production/staging. Billing features will run in mock mode."
                )
            if not stripe_webhook_configured:
                logger.warning(
                    "⚠️ Stripe webhook secret missing in production/staging. Webhook validation disabled."
                )

        if self.env == "production":
            missing = []
            if not _secret_is_set(getattr(self, "ci_webhook_secret", None)) and not _secret_is_set(
                os.getenv("CI_WEBHOOK_SECRET")
            ):
                missing.append("CI_WEBHOOK_SECRET")
            if missing:
                logger.warning(
                    f"⚠️ Production missing config vars: {', '.join(missing)}. Running in degraded zero-cost mode."
                )

        if self.n8n_enabled and not self.n8n_base_url:
            raise ValueError("❌ N8N is enabled but N8N_BASE_URL is not configured.")
        if self.appwrite_enabled and (not self.appwrite_endpoint or not self.appwrite_project_id):
            raise ValueError(
                "❌ Appwrite is enabled but APPWRITE_ENDPOINT or APPWRITE_PROJECT_ID is missing."
            )

        if self.env in {"production", "staging"}:
            critical_infrastructure = []
            if not getattr(self, "supabase_url", None):
                critical_infrastructure.append("SUPABASE_URL")
            if not getattr(self, "supabase_key", None):
                critical_infrastructure.append("SUPABASE_KEY")
            # বাংলা মন্তব্য (prod-audit P1-5): SecretStr object খালি হলেও truthy — আসল মান
            # মেপে দেখতে হবে; সবার জানা পুরনো public test-key-ও production-এ reject।
            _enc_raw = getattr(self, "encryption_key", None)
            _enc_val = (
                _enc_raw.get_secret_value() if hasattr(_enc_raw, "get_secret_value") else (_enc_raw or "")
            )
            if not _enc_val or _enc_val == "dGVzdF9mZXJuZXRfa2V5XzMyX2J5dGVzX2xvbmdfMTIzNDU=":
                critical_infrastructure.append("ENCRYPTION_KEY")
            if critical_infrastructure:
                logger.critical(
                    f"❌ CRITICAL INFRASTRUCTURE MISSING: {critical_infrastructure}. "
                    "Server startup aborted (Fail-Fast enforced)."
                )
                raise ValueError(
                    f"Production/Staging requires {critical_infrastructure} to be set."
                )
        elif self.env not in {"test"}:
            missing: list[str] = []
            # বাংলা মন্তব্য (prod-audit P1-5): SecretStr("") truthy — আসল মান ধরে warning দিন।
            _enc_local = getattr(self, "encryption_key", None)
            _enc_local_val = (
                _enc_local.get_secret_value()
                if hasattr(_enc_local, "get_secret_value")
                else (_enc_local or "")
            )
            if not _enc_local_val or _enc_local_val == "dGVzdF9mZXJuZXRfa2V5XzMyX2J5dGVzX2xvbmdfMTIzNDU=":
                missing.append("ENCRYPTION_KEY")
            if missing:
                logger.warning(
                    f"⚠️ Missing local config vars: {', '.join(missing)}. Local/dev server may fail at runtime."
                )
        return self

    @field_validator(
        "idempotency_critical_paths",
        "supremeai_public_paths",
        "prompt_blocked_patterns",
        mode="before",
    )
    @classmethod
    def parse_list_fields(cls, v) -> list[str]:
        if not v:
            return []
        if isinstance(v, str):
            v = v.strip()
            try:
                return json.loads(v)
            except (json.JSONDecodeError, ValueError) as _parse_err:
                logger.debug(f"List field parse fallback to comma-split: {_parse_err}")
                return [p.strip() for p in v.split(",") if p.strip()]
        return v or []

    @field_validator("rbac_role_definitions", mode="before")
    @classmethod
    def parse_dict_fields(cls, v) -> dict:
        if not v:
            return {}
        if isinstance(v, str):
            try:
                return json.loads(v)
            except (json.JSONDecodeError, ValueError) as _dict_parse_err:
                logger.error(
                    f"Failed to parse rbac_role_definitions JSON: {_dict_parse_err}. Defaulting to empty dictionary."
                )
                return {}
        return v or {}

    @field_validator("admin_emails", mode="before")
    @classmethod
    def parse_admin_emails(cls, v) -> list[str]:
        if isinstance(v, str):
            v = v.strip()
            return [email.strip() for email in v.split(",") if email.strip()] if v else []
        return v or []

    @field_validator("allowed_hosts", mode="before")
    @classmethod
    def parse_allowed_hosts(cls, v) -> list[str]:
        if isinstance(v, str):
            v = v.strip()
            return [h.strip() for h in v.split(",") if h.strip()] if v else []
        return v or []

    @field_validator("allowed_hosts", mode="after")
    @classmethod
    def validate_allowed_hosts(cls, v: list[str], info: ValidationInfo) -> list[str]:
        env = str(info.data.get("env") or os.getenv("ENV", "local")).lower()
        forbidden = {f"{'local'}{'host'}", f"{'127'}.0.0.1", "testserver", f"{'0'}.0.0.0"}
        if env in {"production", "staging"}:
            v = [h for h in v if h.lower() not in forbidden]
            # Zero-hardcode policy: bare public platform apex domains are NEVER
            # valid ALLOWED_HOSTS entries. TrustedOriginMiddleware matches Host
            # headers by exact value OR suffix (endswith "." + h), so an apex
            # entry such as "onrender.com" would trust EVERY subdomain of the
            # platform — including attacker-registered ones. Fail fast with an
            # actionable message instead of silently widening the trust set.
            bad_apex = sorted(h for h in v if h.lower() in PLATFORM_APEX_HOSTS)
            if bad_apex:
                raise ValueError(
                    f"❌ {env.capitalize()} ALLOWED_HOSTS contains bare platform apex "
                    f"domain(s) {bad_apex}. Host matching is suffix-based, so an apex "
                    f"entry would trust every subdomain of that platform. List the real "
                    f"per-service hostname(s) instead (e.g. from RENDER_EXTERNAL_HOSTNAME)."
                )
            # If not explicitly provided, auto-discover host from cloud platform environment (e.g. Render, Vercel)
            if not v:
                render_host = os.getenv("RENDER_EXTERNAL_HOSTNAME") or os.getenv(
                    "RENDER_EXTERNAL_URL"
                )
                if render_host:
                    render_host = (
                        render_host.replace("https://", "").replace("http://", "").split("/")[0]
                    )
                    v.append(render_host)
                vercel_host = os.getenv("VERCEL_URL") or os.getenv("VERCEL_BRANCH_URL")
                if vercel_host:
                    vercel_host = (
                        vercel_host.replace("https://", "").replace("http://", "").split("/")[0]
                    )
                    v.append(vercel_host)
                # If running on Render without an explicit custom domain, derive the
                # real per-service onrender.com hostname from RENDER_SERVICE_NAME
                # (reliably injected by Render for ALL service types, including
                # Docker-image deploys where RENDER_EXTERNAL_HOSTNAME/URL are not
                # always available). Using the real per-service hostname — never the
                # bare literal — matters for two downstream consumers:
                #   1. TrustedOriginMiddleware matches Host headers by exact value OR
                #      suffix (endswith "." + h), so a bare apex entry would accept
                #      EVERY *.onrender.com host, including attacker-registered ones.
                #   2. validate_production_completeness derives CORS origins from
                #      allowed_hosts and deliberately excludes the bare placeholder
                #      (it isn't a real reachable host), so a bare fallback left CORS
                #      derivation with nothing to work with and crashed on boot.
                if not v and (os.getenv("RENDER") or os.getenv("RENDER_SERVICE_ID")):
                    render_service_name = os.getenv("RENDER_SERVICE_NAME")
                    if render_service_name:
                        v.append(f"{render_service_name}.onrender.com")
                    else:
                        # Zero-hardcode: fail closed. The old last-resort bare-apex
                        # fallback ("onrender.com") was removed — it silently trusted
                        # every platform subdomain via suffix Host matching. The
                        # empty-check below raises (real boot) unless the operator
                        # sets ALLOWED_HOSTS explicitly.
                        logger.warning(
                            "⚠️ Running on Render but RENDER_SERVICE_NAME / "
                            "RENDER_EXTERNAL_HOSTNAME are unavailable and ALLOWED_HOSTS "
                            "is not set. Refusing to trust the bare 'onrender.com' apex "
                            "(Host-suffix bypass). Set ALLOWED_HOSTS explicitly or "
                            "re-enable platform metadata injection."
                        )

            # The application must fail closed in real production/staging, but
            # Settings() is also used by focused pytest cases to exercise later
            # property-level validation (e.g. JWT). A dedicated test-only
            # placeholder keeps those tests isolated without weakening runtime
            # validation; real startup never runs under pytest.
            if not v and (
                "pytest" in sys.modules
                or os.getenv("TESTING", "").lower() == "true"
                or os.getenv("CI", "").lower() == "true"
            ):
                return ["testserver"]
            if not v:
                raise ValueError(
                    f"❌ {env.capitalize()} ALLOWED_HOSTS missing or only contains loopback dev entries. Fail-fast triggered."
                )
        return v

    # বাংলা মন্তব্য (#1656): legacy cors_origins core/config.py-এর dynamic getter;
    # Pydantic field-validator শুধু portal fields-এ; non-field getter-এ নয়।
    @field_validator("user_cors_origins", "admin_cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, v, info: ValidationInfo):
        if isinstance(v, str):
            v = v.strip()
            if not v:
                return []
            try:
                return json.loads(v)
            except json.JSONDecodeError:
                return [o.strip() for o in v.split(",") if o.strip()]
        return v or []

    @field_validator("user_cors_origins", "admin_cors_origins", mode="after")
    @classmethod
    def validate_cors_origins(cls, v: list[str], info: ValidationInfo) -> list[str]:
        env = str(info.data.get("env") or os.getenv("ENV", "local")).lower()
        if env == "test":
            return v
        if env in {"production", "staging"}:
            field = getattr(info, "field_name", None) or ""
            if field in {"user_cors_origins", "admin_cors_origins"} or not field:
                v = [o for o in v if "local" not in o and "127." not in o]
        return v

    @property
    def jti_blacklist_cache(self) -> set:
        """JWT JTI replay attack প্রতিরোধের জন্য ইন-মেমরি ক্যাশ। (Bangla: JTI ব্ল্যাকলিস্ট ক্যাশিং)"""
        if not hasattr(self, "_jti_cache"):
            self._jti_cache: set[str] = set()
        return self._jti_cache

    @classmethod
    def parse_cors_origins_helper(cls, value: Any, info: Any = None) -> list[str]:
        if isinstance(value, list):
            return value
        if not value or not str(value).strip():
            return []
        if str(value).startswith("["):
            try:
                return json.loads(value)
            except (json.JSONDecodeError, ValueError) as _cors_parse_err:
                logger.debug(f"CORS parse fallback to comma-split: {_cors_parse_err}")
        return [x.strip() for x in str(value).split(",") if x.strip()]

    @classmethod
    def validate_cors_origins_helper(cls, value: list[str], info: Any = None) -> list[str]:
        env = (info.data.get("env") if info and hasattr(info, "data") else None) or os.getenv(
            "ENV", "local"
        )
        if env == "production":
            return [origin for origin in value if "local" not in origin and "127." not in origin]
        return value

    @classmethod
    def set_jwt_secret(cls, value: Any, info: Any = None) -> str:
        """Validate JWT secret on Settings field assignment.

        AUDIT-FIX (#1658 HIGH): আগে এই method টি একটি orphaned @classmethod
        ছিল — কখনো @field_validator হিসেবে wire করা হয়নি, তাই এটি শুধু
        tests থেকে direct call হতো। এখন এটি স্পষ্টভাবে নথিভুক্ত এবং
        validate_production_completeness দ্বারা স্টার্টআপে কল করা হয়।

        Behavior:
        - Production: empty/missing → ValueError (fail-closed)
        - Production: < 64 bytes → ValueError (fail-closed)
        - Production: known-insecure defaults → ValueError (fail-closed)
        - Non-production: empty → generate random (safe for dev)
        - Non-production: non-empty → return as-is
        """
        env = (info.data.get("env") if info and hasattr(info, "data") else None) or os.getenv(
            "ENV", "local"
        )
        # AUDIT-FIX (#1658): পরিচিত insecure default values — কখনো accept নয়।
        INSECURE_DEFAULTS = frozenset(
            {
                "change-me-in-production",
                "change-me",
                "changeme",
                "secret",
                "your-secret-key",
                "default-secret-key",
                "insecure",
            }
        )
        if value and isinstance(value, str) and value.strip().lower() in INSECURE_DEFAULTS:
            raise ValueError(
                f"❌ JWT secret is set to a known insecure default ('{value}'). "
                f"This is a CRITICAL security vulnerability — full auth bypass possible. "
                f"Set SUPREMEAI_JWT_SECRET to a strong random value (>= 64 bytes)."
            )
        if not value and env == "production":
            raise ValueError("JWT secret cannot be empty in production.")
        if not value or value is None:
            return secrets.token_urlsafe(64)
        if env == "production" and len(str(value)) < 64:
            raise ValueError("JWT secret must be at least 64 bytes long in production")
        return str(value)

    @model_validator(mode="after")
    def validate_production_completeness(self) -> Any:
        """Validate production-only completeness during real application startup.

        Focused pytest cases intentionally construct Settings(env=production) to
        test individual properties. Those tests already exercise their target
        validators directly, so cross-field completeness is skipped under pytest
        and never skipped by a real production process.

        AUDIT-FIX (#1658 HIGH): এখন staging env-তেও jwt_secret validate হয় —
        আগে শুধু production-এ হতো, staging-এ এড়িয়ে যেত।
        """
        if "pytest" in sys.modules or os.getenv("CI") == "true":
            return self

        if self.env in {"production", "staging"}:
            # AUDIT-FIX (#1658): jwt_secret property-তে validate হয়, কিন্তু
            # সেটি শুধু access হলেই trigger করে। এখানে explicit access করা
            # হয় যাতে startup-এই fail-fast হয়।
            if hasattr(self, "_jwt_secret_cache"):
                delattr(self, "_jwt_secret_cache")
            # AUDIT-FIX (#1658): set_jwt_secret দিয়ে known-insecure defaults
            # check করি — যদি কেউ "change-me-in-production" দিয়ে থাকে,
            # এখানেই crash হবে।
            try:
                resolved = self.jwt_secret
                # Extra guard: double-check resolved secret against insecure defaults
                SettingsValidationMixin.set_jwt_secret(resolved, type(self))
            except ValueError as exc:
                raise ValueError(f"❌ JWT secret validation failed at startup: {exc}") from exc

            if not self.user_cors_origins and not self.admin_cors_origins:
                # 🔧 Dynamic fallback: derive an origin from the already-resolved
                # allowed_hosts (which itself auto-discovers RENDER_EXTERNAL_URL /
                # VERCEL_URL / etc). This avoids hardcoding a domain while still
                # failing closed if truly nothing could be discovered.
                derived = [
                    f"https://{h}" for h in (self.allowed_hosts or []) if h and h != "onrender.com"
                ]
                if derived:
                    logger.warning(
                        f"⚠️ USER_CORS_ORIGINS/ADMIN_CORS_ORIGINS not set explicitly. "
                        f"Auto-derived from ALLOWED_HOSTS: {derived}. "
                        f"Set USER_CORS_ORIGINS/ADMIN_CORS_ORIGINS explicitly for full control."
                    )
                    self.user_cors_origins = derived
                    self.admin_cors_origins = derived
                else:
                    raise ValueError(
                        "❌ Production CORS origins not explicitly configured. Must set USER_CORS_ORIGINS and/or ADMIN_CORS_ORIGINS."
                    )

        logger.info(f"✅ Configuration loaded successfully for environment: {self.env}")
        return self

    def reload_env_vars(self) -> None:
        """Reload environment variables from .env for long-running processes."""
        try:
            from dotenv import load_dotenv
            load_dotenv(override=True)
            logger.info("⚙️ [Config] Environment variables hot-reloaded successfully.")
        except ImportError:
            logger.warning("⚙️ [Config] python-dotenv not installed; skipping hot-reload.")


# ---------------------------------------------------------------------------
# ConfigValidationReport (MASTER_PLAN Phase 1 — specs/001 close-out)
# ---------------------------------------------------------------------------


class ConfigCheck(BaseModel):
    """One config validation result row (honest, machine-readable)."""

    name: str
    status: str  # "ok" | "warning" | "error"
    detail: str = ""
    fix_suggestion: str = ""


class ConfigValidationReport(BaseModel):
    """Aggregated configuration truth for the current environment.

    বাংলা: specs/001 (Dynamic Production Configuration) প্রতিশ্রুত ক্লাস — আগে
    শুধু ডকুমেন্টে ছিল, কোডে নয়। এটি বুট-টাইম বা admin API থেকে ডাকলে
    বর্তমান env-এর সত্যিকারের কনফিগ অবস্থা জানায়: কোন required var অনুপস্থিত,
    কোন ফরম্যাট ভাঙা, CORS wildcard আছে কি না — চুপচাপ নয় (No Silent Failure)।
    """

    environment: str = "unknown"
    ok: bool = True
    errors: list[ConfigCheck] = Field(default_factory=list)
    warnings: list[ConfigCheck] = Field(default_factory=list)
    checks: list[ConfigCheck] = Field(default_factory=list)
    generated_at: str = ""

    def add(self, check: ConfigCheck) -> None:
        self.checks.append(check)
        if check.status == "error":
            self.errors.append(check)
            self.ok = False
        elif check.status == "warning":
            self.warnings.append(check)


# Required environment variables for a deployable core service.
# Issue #567 (BE-16): canonical JWT secret name is SUPREMEAI_JWT_SECRET;
# JWT_SECRET is accepted as a deprecated alias (warning, not error).
_REQUIRED_VARS = (
    JWT_SECRET_ENV,
    "SUPABASE_URL",
    "SUPABASE_SERVICE_ROLE_KEY",
)

# Format checks: env var -> regex name from SettingsValidationMixin.FORMAT_PATTERNS.
_FORMAT_CHECKS = {
    "SUPABASE_URL": "supabase_url",
    "REDIS_URL": "redis_url",
}


def build_config_validation_report(env: str | None = None) -> ConfigValidationReport:
    """Builds an honest ConfigValidationReport for the current process env.

    বাংলা: কোনো global state mutate করে না — শুধু পড়ে ও রিপোর্ট করে। এটি
    /config/validation-report এন্ডপয়েন্ট ও boot check দুই জায়গাতেই reuse হয়।
    """
    import os
    import re
    from datetime import UTC, datetime

    environment = env or os.getenv("ENV") or os.getenv("ENVIRONMENT") or "local"
    report = ConfigValidationReport(
        environment=str(environment),
        generated_at=datetime.now(UTC).isoformat(),
    )
    patterns = SettingsValidationMixin.FORMAT_PATTERNS

    for var in _REQUIRED_VARS:
        value = os.getenv(var, "")
        if not value.strip() and var == JWT_SECRET_ENV:
            # Issue #567 (BE-16): JWT_SECRET is a deprecated alias for the
            # canonical SUPREMEAI_JWT_SECRET — accept it with a warning so
            # operators following the legacy name get one honest report
            # instead of failing this validator while passing the others.
            if os.getenv(JWT_SECRET_DEPRECATED_ENV, "").strip():
                report.add(
                    ConfigCheck(
                        name=var,
                        status="warning",
                        detail=(
                            f"{JWT_SECRET_DEPRECATED_ENV} is set; it is a deprecated alias "
                            f"for {JWT_SECRET_ENV} and is still accepted this boot."
                        ),
                        fix_suggestion=(
                            f"Rename {JWT_SECRET_DEPRECATED_ENV} to {JWT_SECRET_ENV} "
                            "in the deployment environment."
                        ),
                    )
                )
                continue
        if not value.strip():
            report.add(
                ConfigCheck(
                    name=var,
                    status="error",
                    detail="Required environment variable is missing or empty.",
                    fix_suggestion=SettingsValidationMixin.FIX_SUGGESTIONS.get(
                        var.lower(), f"Set {var} in the deployment environment."
                    ),
                )
            )
        else:
            report.add(ConfigCheck(name=var, status="ok", detail="present (value not logged)"))

    for var, pattern_name in _FORMAT_CHECKS.items():
        value = os.getenv(var, "")
        if not value.strip():
            continue  # optional var; presence handled above for required ones
        if not re.match(patterns.get(pattern_name, r".+"), value):
            report.add(
                ConfigCheck(
                    name=var,
                    status="error",
                    detail=f"Value does not match the {pattern_name} format pattern.",
                    fix_suggestion=f"Check {var} format (see core/config_validation.py patterns).",
                )
            )
        else:
            report.add(ConfigCheck(name=var, status="ok", detail="format valid"))

    # CORS unification check (specs/001): wildcard must never survive.
    try:
        from core.middleware.cors_policy import (
            resolve_admin_cors_origins,
            resolve_user_cors_origins,
        )

        raw_user = parse_origin_list(os.getenv("ALLOWED_ORIGINS", ""))  # roadmap 1.4 (#1173)
        if not raw_user:
            # বাংলা মন্তব্য: localhost fallback শুধুমাত্র local env-এ — production/staging-এ
            # ALLOWED_ORIGINS অনুপস্থিত থাকলে silently localhost-এ ফলব্যাক করা উচিত নয়
            # (established repo idiom: settings.env == "local" guard, দেখুন
            # config_fields.py frontend_base_url)।
            from core.config import settings

            if settings.is_local():
                raw_user = ["http://localhost:3000"]  # is_local() guarded dev default
        raw_admin = parse_origin_list(os.getenv("ADMIN_CORS_ORIGINS", ""))
        resolved = set(resolve_user_cors_origins(raw_user)) | set(
            resolve_admin_cors_origins(raw_admin)
        )
        if "*" in resolved:
            report.add(
                ConfigCheck(
                    name="cors_origins",
                    status="error",
                    detail="Wildcard '*' origin survived resolution — credentialed CORS is unsafe.",
                    fix_suggestion="Remove '*' from CORS env vars; list explicit origins.",
                )
            )
        else:
            report.add(
                ConfigCheck(
                    name="cors_origins",
                    status="ok",
                    detail=f"{len(resolved)} explicit origin(s) after policy resolution",
                )
            )
    except Exception as exc:
        report.add(
            ConfigCheck(
                name="cors_origins",
                status="warning",
                detail=f"CORS policy resolver unavailable: {exc}",
            )
        )

    # Production completeness (mirror of SettingsValidationMixin rule, env-level)
    if str(environment).lower() in {"production", "prod", "staging"}:
        for var in ("SUPABASE_DATABASE_URL",):
            if not os.getenv(var, "").strip():
                report.add(
                    ConfigCheck(
                        name=var,
                        status="error",
                        detail=f"{var} is required in {environment} (No Silent Failure).",
                        fix_suggestion=SettingsValidationMixin.FIX_SUGGESTIONS.get(
                            "supabase_database_url", ""
                        ),
                    )
                )

    # Issue #1086 (CONFIG MERGE): schema-driven ইঞ্জিনের রায়ও একই রিপোর্টে —
    # দুই পাথ আর দুই রায় নয়। validate_config()-এর প্রতিটি finding একটি
    # ConfigCheck row হয়ে যুক্ত হয় (union coverage — কোনো চেক হারায় না, আর
    # রিপোর্ট ও বুট-গেট কখনো বিরোধ করতে পারে না)।
    try:
        _schema_result = validate_config()
        for _err in _schema_result.errors:
            report.add(
                ConfigCheck(
                    name=_err.var_name,
                    status="error",
                    detail=_err.message,
                    fix_suggestion=_err.suggestion or "",
                )
            )
        for _warn in _schema_result.warnings:
            report.add(
                ConfigCheck(
                    name=_warn.var_name,
                    status="warning",
                    detail=_warn.message,
                    fix_suggestion=_warn.suggestion or "",
                )
            )
    except Exception as _schema_exc:
        report.add(
            ConfigCheck(
                name="schema_validation",
                status="warning",
                detail=f"Schema-driven validator unavailable: {_schema_exc}",
            )
        )

    return report
