"""Compatibility facade for the exception hierarchy in ``core.errors``.

New imports should use ``core.errors.domain_exceptions``. The old path remains
available for downstream users and existing serialized exception references.
"""
from core.errors.domain_exceptions import (  # noqa: F401
    Any,
    AuthenticationError,
    AuthorizationError,
    ExecutionError,
    LLMProviderError,
    ProviderExhaustedError,
    QuotaExceededError,
    RateLimitError,
    ResourceNotFoundError,
    SupremeAIError,
    SupremeAIException,
    ThirdPartyServiceError,
    ValidationError,
)
