"""Behavior and compatibility for error and request-context domain moves."""
import pickle

from fastapi import FastAPI
from fastapi.testclient import TestClient

from core import exceptions as legacy_errors
from core import request_context as legacy_context
from core.errors import domain_exceptions
from core.monitoring import http_request_context as request_context


def test_exception_aliases_and_legacy_pickle_reference():
    names = ('SupremeAIException', 'SupremeAIError', 'AuthenticationError',
             'AuthorizationError', 'ResourceNotFoundError', 'ValidationError',
             'ExecutionError', 'RateLimitError', 'ThirdPartyServiceError',
             'ProviderExhaustedError', 'LLMProviderError', 'QuotaExceededError')
    for name in names:
        assert getattr(legacy_errors, name) is getattr(domain_exceptions, name)
    assert legacy_errors.SupremeAIError is domain_exceptions.SupremeAIException
    assert pickle.loads(b'ccore.exceptions\nAuthenticationError\n.') is domain_exceptions.AuthenticationError
    exc = legacy_errors.ValidationError(details={'field': 'name'})
    assert exc.to_dict()['error'] == {'code': 'VALIDATION_ERROR', 'message': 'Invalid input payload', 'details': {'field': 'name'}}


def test_old_and_new_context_share_single_contextvar():
    assert legacy_context.correlation_id_var is request_context.correlation_id_var
    assert legacy_context.RequestContextMiddleware is request_context.RequestContextMiddleware
    token = legacy_context.correlation_id_var.set('same-context')
    try:
        assert request_context.get_correlation_id() == 'same-context'
    finally:
        request_context.correlation_id_var.reset(token)


def test_http_request_propagates_and_resets_context():
    app = FastAPI()
    app.add_middleware(legacy_context.RequestContextMiddleware)

    @app.get('/context')
    def context():
        return {'old': legacy_context.get_correlation_id(), 'new': request_context.get_correlation_id()}

    response = TestClient(app).get('/context', headers={'X-Request-ID': 'request-123'})
    assert response.status_code == 200
    assert response.headers['X-Correlation-ID'] == 'request-123'
    assert response.json() == {'old': 'request-123', 'new': 'request-123'}
    assert legacy_context.get_correlation_id() == ''
