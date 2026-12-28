"""SupremeAI Gateway — unified provider gateway (issue #336).

``import gateway.main`` is the issue's boot-smoke entry point. Public surface:

    from gateway.main import create_app
    from gateway.config import load_config, parse_routing_policy
"""

from .config import (
    ALLOWED_PROVIDERS,
    ALLOWED_SCOPES,
    ConfigError,
    Endpoint,
    GatewayConfig,
    load_config,
    parse_routing_policy,
)
from .main import GATEWAY_VERSION, create_app, error_response
from .provider_chain import AttemptResult, ProviderChainExhausted, execute_chain
from .rate_limit import RateDecision, SlidingWindowLimiter
from .sanitization import (  # noqa: F401
    # Re-exported (audit 2026-12-28: explicit list replaces the wildcard;
    # names are sanitization.__all__, preserving gateway.<name> access).
    SECRET_MASK,
    looks_like_secret_value,
    mask_api_keys,
    mask_secret,
    mask_secret_value,
    mask_secrets,
    redact,
    redact_api_keys,
    redact_diagnostic,
    redact_secrets,
    redact_secrets_in_text,
    redact_sensitive,
    redact_sensitive_text,
    redact_tokens,
    sanitize,
    sanitize_error,
    sanitize_error_message,
    sanitize_error_msg,
    sanitize_error_response,
    sanitize_message,
    sanitize_object,
    sanitize_text,
    sanitize_value,
)

__version__ = GATEWAY_VERSION

__all__ = [
    "ALLOWED_PROVIDERS",
    "ALLOWED_SCOPES",
    "GATEWAY_VERSION",
    "AttemptResult",
    "ConfigError",
    "Endpoint",
    "GatewayConfig",
    "ProviderChainExhausted",
    "RateDecision",
    "SlidingWindowLimiter",
    "__version__",
    "create_app",
    "error_response",
    "execute_chain",
    "load_config",
    "parse_routing_policy",
]
