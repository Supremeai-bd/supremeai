"""Compatibility facade for ``core.monitoring.http_request_context``.

The context variable and middleware are the same objects on both paths; no
second context store is created during the transition.
"""
from core.monitoring.http_request_context import (  # noqa: F401
    BaseHTTPMiddleware,
    Request,
    RequestContextMiddleware,
    contextvars,
    correlation_id_var,
    get_correlation_id,
    uuid,
)
