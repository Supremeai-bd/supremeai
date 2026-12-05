"""বাংলা মন্তব্য (#1650): real core/gateway handler HTTP tests; no live auth/store calls।"""
import importlib
import json
import time
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

# বাংলা: RFC 6238 public test vector at Unix59; কোনো deployed credential নয়।
SECRET = 'GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ'
VALID_CODE = '287082'


@pytest.fixture(params=['core', 'gateway'])
def endpoint(request, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    monkeypatch.syspath_prepend(str(root / 'core'))
    monkeypatch.syspath_prepend(str(root / 'gateway'))
    monkeypatch.setenv('ENV', 'test')
    monkeypatch.delenv('SUPABASE_URL', raising=False)
    monkeypatch.delenv('SUPABASE_KEY', raising=False)
    monkeypatch.delenv('ADMIN_TOTP_SECRET', raising=False)
    monkeypatch.setenv('SUPREMEAI_ADMIN_TOTP_SECRET', SECRET)
    if request.param == 'core':
        module = importlib.import_module('core.api.routes.auth')
        handler = module.verify_2fa_endpoint
    else:
        module = importlib.import_module('gateway.service.frontend_compat')
        handler = module.fe_verify_2fa
    rbac = importlib.import_module('core.security.authentication.rbac')
    verifier = Mock(wraps=rbac.check_totp)
    monkeypatch.setattr(rbac, 'check_totp', verifier)
    # বাংলা: পুরনো re-export ও standalone gateway import-ও একই spy-তে; fake verifier নয়।
    target = importlib.import_module('gateway.service.admin_auth')
    monkeypatch.setattr(target, 'check_totp', verifier)
    monkeypatch.setattr(time, 'time', lambda: 59.0)
    app = FastAPI()
    app.add_api_route('/api/auth/verify-2fa', handler, methods=['POST'])
    with TestClient(app) as client:
        yield client, verifier, request.param


@pytest.mark.parametrize('signature', ['arbitrary', '', '   ', '{"signature":"forged"}'])
@pytest.mark.parametrize('remember', [True, False])
def test_biometric_never_grants_trust_or_calls_totp(endpoint, signature, remember):
    client, verifier, _ = endpoint
    response = client.post('/api/auth/verify-2fa', json={
        'method': 'biometric', 'biometricSignature': signature,
        'token': VALID_CODE, 'trustFor7Days': remember,
    })
    assert response.status_code == 501
    body = response.json()
    assert body.get('verified') is not True
    assert not body.get('trustedUntil')
    assert not response.cookies
    verifier.assert_not_called()


def test_biometric_rejection_does_not_depend_on_totp_configuration(endpoint, monkeypatch):
    client, verifier, _ = endpoint
    monkeypatch.delenv('SUPREMEAI_ADMIN_TOTP_SECRET', raising=False)
    response = client.post('/api/auth/verify-2fa', json={'method': 'biometric', 'biometricSignature': 'present'})
    assert response.status_code == 501
    assert response.json().get('verified') is not True
    verifier.assert_not_called()


@pytest.mark.parametrize('method', ['', 'password', 'Biometric', 'webauthn', None, 0])
def test_unknown_method_cannot_silently_downgrade_to_totp(endpoint, method):
    client, verifier, _ = endpoint
    response = client.post('/api/auth/verify-2fa', json={'method': method, 'token': VALID_CODE})
    assert response.status_code in (400, 422)
    assert response.json().get('verified') is not True
    assert not response.json().get('trustedUntil')
    verifier.assert_not_called()


@pytest.mark.parametrize('explicit', [True, False])
@pytest.mark.parametrize('remember', [True, False])
def test_real_totp_and_remember_device_contract_remain(endpoint, explicit, remember):
    client, verifier, _ = endpoint
    payload = {'token': VALID_CODE, 'trustFor7Days': remember}
    if explicit:
        payload['method'] = 'totp'
    response = client.post('/api/auth/verify-2fa', json=payload)
    assert response.status_code == 200
    assert response.json()['verified'] is True
    assert response.json()['trustedUntil'] == (59000 + 7 * 86400 * 1000 if remember else None)
    verifier.assert_called_once_with(VALID_CODE, SECRET)


def test_totp_still_refuses_missing_secret(endpoint, monkeypatch):
    client, verifier, _ = endpoint
    monkeypatch.delenv('SUPREMEAI_ADMIN_TOTP_SECRET', raising=False)
    response = client.post('/api/auth/verify-2fa', json={'method': 'totp', 'token': VALID_CODE})
    assert response.status_code == 503
    assert response.json().get('verified') is not True
    verifier.assert_not_called()


@pytest.mark.parametrize('code', ['', 'bad-code', '000000'])
def test_invalid_or_missing_totp_cannot_verify(endpoint, code):
    client, _, _ = endpoint
    response = client.post('/api/auth/verify-2fa', json={'token': code})
    assert response.status_code in (400, 401, 422)
    assert response.json().get('verified') is not True
    assert not response.json().get('trustedUntil')


@pytest.mark.parametrize('body', [None, [], 'invalid'])
def test_nonobject_request_is_not_verification(endpoint, body):
    client, _, _ = endpoint
    response = client.post('/api/auth/verify-2fa', content=json.dumps(body), headers={'Content-Type': 'application/json'})
    assert response.status_code in (400, 422)
    assert response.json().get('verified') is not True
