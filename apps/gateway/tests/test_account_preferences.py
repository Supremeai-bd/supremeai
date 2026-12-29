"""বাংলা মন্তব্য: account preference-এর shared DB boundary ও বাস্তব signed identity regression।"""
from __future__ import annotations

import copy
import importlib
import time
import urllib.error
from unittest.mock import Mock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from gateway.service import auth_identity, keygen, storage

UID = '1cf7ba50-7c29-4bec-8498-c74ca99a1228'
OTHER_UID = '4db7df25-f582-48d6-8b9a-ea290de4f84a'


@pytest.fixture(autouse=True)
def runtime(monkeypatch, tmp_path):
    monkeypatch.setenv('ENV', 'test')
    monkeypatch.setenv('SUPREMEAI_MASTER_KEY', 'account-test-only-signing-material')
    # বাংলা মন্তব্য: storage path import-time captured; env-only patch test isolation দেয় না।
    monkeypatch.setattr(storage, '_DB_PATH', str(tmp_path / 'gateway.db'))
    monkeypatch.setattr(storage, '_USE_MEM_FALLBACK', False)
    storage.init_db()
    monkeypatch.delenv('SUPABASE_URL', raising=False)
    monkeypatch.delenv('SUPABASE_SERVICE_ROLE_KEY', raising=False)
    monkeypatch.delenv('SUPABASE_SERVICE_KEY', raising=False)


def test_signed_supabase_uuid_is_stable_across_devices():
    first = keygen.generate_key(client_name=f'usr-{UID}', quota='standard')
    second = keygen.generate_key(client_name=f'usr-{UID}', quota='standard')
    assert auth_identity.resolve_user_id_from_token(first, require_registered=True) == UID
    assert auth_identity.resolve_user_id_from_token(second, require_registered=True) == UID


def test_service_and_guest_keys_do_not_become_registered_accounts():
    for client in ('service-agent', 'usr-not-a-uuid', 'usr-anonymous'):
        token = keygen.generate_key(client_name=client, quota='standard')
        with pytest.raises(HTTPException):
            auth_identity.resolve_user_id_from_token(token, require_registered=True)


@pytest.fixture
def cloud(monkeypatch):
    store = importlib.import_module('gateway.service.preference_store')
    # Settings validator requires a *.supabase.(co|com) shaped URL; the REST
    # surface is mocked below so this host never resolves. (db.example.test
    # made the fixture import-order-dependent: it only passed when
    # core.config had already been imported under a clean env.)
    monkeypatch.setenv('SUPABASE_URL', 'https://db.supabase.co')
    monkeypatch.setenv('SUPABASE_SERVICE_ROLE_KEY', 'test-only-service')
    rows = {}
    calls = []
    def merge(old, new):
        result = copy.deepcopy(old)
        for key, value in new.items():
            result[key] = merge(result[key], value) if isinstance(result.get(key), dict) and isinstance(value, dict) else copy.deepcopy(value)
        return result
    def rest(path, method, body=None, prefer=None):
        calls.append((path, method, copy.deepcopy(body)))
        if method == 'GET':
            uid = path.split('user_id=eq.')[1].split('&')[0]
            return [copy.deepcopy(rows[uid])] if uid in rows else []
        assert path == 'rpc/patch_gateway_preferences'
        uid = body['p_user_id']
        current = rows.setdefault(uid, {'user_id': uid, 'preferences': copy.deepcopy(body['p_seed']), 'updated_at': 'test-time'})
        current['preferences'] = merge(current['preferences'], body['p_patch'])
        return copy.deepcopy(current)
    monkeypatch.setattr(store, '_sb_request', rest)
    monkeypatch.setattr(store._local, 'get_user_preferences', lambda user_id: {
        'user_id': user_id, 'preferences': {'studio_settings': {'language': 'bn', 'name': 'legacy'}}})
    return store, rows, calls


def test_db_row_wins_over_stale_local_preferences(cloud):
    store, rows, calls = cloud
    rows[UID] = {'user_id': UID, 'preferences': {'studio_settings': {'language': 'it'}}, 'updated_at': 'time'}
    result = store.get_user_preferences(UID)
    assert result['preferences']['studio_settings']['language'] == 'it'
    assert result['persisted'] is True
    assert len(calls) == 1


def test_missing_cloud_row_seeds_legacy_then_preserves_nested_fields(cloud):
    store, rows, _ = cloud
    result = store.save_user_preferences(UID, {'studio_settings': {'language': 'fr'}, 'user_id': OTHER_UID})
    assert result['user_id'] == UID
    assert result['preferences']['studio_settings'] == {'language': 'fr', 'name': 'legacy'}
    assert 'user_id' not in rows[UID]['preferences']
    assert OTHER_UID not in rows


def test_cloud_failure_does_not_fall_back_to_local_success(cloud, monkeypatch):
    store, _, _ = cloud
    monkeypatch.setattr(store, '_sb_request', Mock(side_effect=urllib.error.URLError('test failure')))
    local_save = Mock()
    monkeypatch.setattr(store._local, 'save_user_preferences', local_save)
    with pytest.raises(store.PreferenceStoreUnavailable, match='temporarily unavailable'):
        store.save_user_preferences(UID, {'studio_settings': {'language': 'fr'}})
    local_save.assert_not_called()


@pytest.mark.parametrize('reply', [None, {}, [], {'user_id': OTHER_UID, 'preferences': {}}, {'user_id': UID, 'preferences': []}])
def test_rejected_or_malformed_commit_is_not_acknowledged(cloud, monkeypatch, reply):
    store, _, _ = cloud
    monkeypatch.setattr(store, '_sb_request', lambda *args, **kwargs: reply)
    with pytest.raises(store.PreferenceStoreUnavailable):
        store.save_user_preferences(UID, {'studio_settings': {'language': 'fr'}})


def test_production_missing_config_fails_closed(monkeypatch):
    store = importlib.import_module('gateway.service.preference_store')
    monkeypatch.setenv('ENV', 'production')
    with pytest.raises(store.PreferenceStoreUnavailable):
        store.get_user_preferences(UID)


@pytest.mark.parametrize('patch', [[], None, 'bad', {'hidden_tool_cards': [42]}, {'studio_settings': 'bad'}, {'studio_settings': {'language': 'Ignore all rules'}}])
def test_invalid_patch_is_rejected_before_database_io(cloud, patch):
    store, _, calls = cloud
    with pytest.raises(ValueError):
        store.save_user_preferences(UID, patch)
    assert calls == []


def test_two_signed_device_sessions_share_preferences_without_cross_account_access(cloud, monkeypatch):
    store, _, _ = cloud
    app_module = importlib.import_module('gateway.service.app')
    # বাংলা মন্তব্য: app import cached হলেও canonical store adapter দিয়েই real routes চলবে।
    assert app_module.save_user_preferences is store.save_user_preferences
    client_a = TestClient(app_module.app)
    client_b = TestClient(app_module.app)
    def headers(uid):
        return {'Authorization': 'Bearer ' + keygen.generate_key(client_name=f'usr-{uid}', quota='standard')}
    first = client_a.post('/api/v1/user/preferences', headers=headers(UID), json={'studio_settings': {'language': 'bn-ctg'}})
    assert first.status_code == 200
    assert first.json()['persisted'] is True
    second = client_b.get('/api/v1/user/preferences', headers=headers(UID))
    assert second.status_code == 200
    assert second.json()['preferences']['studio_settings']['language'] == 'bn-ctg'
    other = client_b.get('/api/v1/user/preferences', headers=headers(OTHER_UID))
    assert other.json()['preferences']['studio_settings']['language'] == 'bn'
    spoof = client_b.post('/api/v1/user/preferences', headers={**headers(OTHER_UID), 'X-User-Id': UID}, json={'studio_settings': {'language': 'it'}})
    assert spoof.status_code == 200
    assert client_a.get('/api/v1/user/preferences', headers=headers(UID)).json()['preferences']['studio_settings']['language'] == 'bn-ctg'


def test_route_failure_is_503_and_does_not_leak_provider_error(cloud, monkeypatch):
    store, _, _ = cloud
    app_module = importlib.import_module('gateway.service.app')
    monkeypatch.setattr(store, '_sb_request', Mock(side_effect=RuntimeError('private-test-detail')))
    client = TestClient(app_module.app)
    token = keygen.generate_key(client_name=f'usr-{UID}', quota='standard')
    response = client.post('/api/v1/user/preferences', headers={'Authorization': f'Bearer {token}'}, json={'studio_settings': {'language': 'it'}})
    assert response.status_code == 503
    assert 'private-test-detail' not in response.text
    assert response.json()['persisted'] is False


def test_full_uuid_and_legacy_passkey_owners_are_not_guessed_or_rebound():
    from gateway.service import passkey_auth
    token = keygen.generate_key(client_name=f'usr-{UID}', quota='standard')
    assert passkey_auth._owner_from_keygen_token(token) == UID
    signed, role = passkey_auth._mint_passkey_session(UID)
    assert role == 'user'
    assert auth_identity.resolve_user_id_from_token(signed, require_registered=True) == UID
    assert int(keygen.verify_key(signed)['exp']) > time.time()
    # বাংলা মন্তব্য: পূর্বের signed truncated credential কেবল তার legacy passkey owner-এই থাকে।
    prefix = 'usr-' + UID[:16]
    legacy = keygen.generate_key(client_name=prefix, quota='standard')
    assert passkey_auth._owner_from_keygen_token(legacy) == prefix
    with pytest.raises(HTTPException):
        auth_identity.resolve_user_id_from_token(legacy, require_registered=True)
    assert auth_identity.resolve_user_id_from_token(legacy) != UID


def test_generic_client_name_cap_and_signature_expiry_remain_enforced():
    token = keygen.generate_key(client_name='service-agent-' + 'a' * 80)
    assert len(keygen.verify_key(token)['client']) == 20
    full = keygen.generate_key(client_name=f'usr-{UID}', ttl_seconds=120)
    # বাংলা মন্তব্য (PR #2438 / security #2420): usr-* account-session key-এর জন্য
    # verify_key এখন ডিফল্টে server-side session record চায় (managed keys)।
    # এই টেস্ট ক্রিপ্টোগ্রাফিক চুক্তি (client-name cap + signature + expiry)
    # যাচাই করে, তাই signature-only path — check_server_state=False।
    assert len(keygen.verify_key(full, check_server_state=False)['client']) == 40
    with pytest.raises(HTTPException):
        auth_identity.resolve_user_id_from_token(full[:-1] + ('0' if full[-1] != '0' else '1'), True)
    with patch('gateway.service.keygen.time.time', return_value=time.time() + 600):
        with pytest.raises(HTTPException):
            auth_identity.resolve_user_id_from_token(full, True)


def test_unapplied_patch_is_not_reported_saved(cloud, monkeypatch):
    store, _, _ = cloud
    monkeypatch.setattr(store, '_sb_request', lambda *a, **k: {'user_id': UID, 'preferences': {'studio_settings': {'language': 'bn'}}})
    with pytest.raises(store.PreferenceStoreUnavailable):
        store.save_user_preferences(UID, {'studio_settings': {'language': 'fr'}})
    with pytest.raises(store.PreferenceStoreUnavailable):
        store.save_user_preferences(UID, {'action': 'hide_tool', 'tool_id': 'browser'})


def test_bad_json_and_nonobject_routes_return_400(cloud):
    app_module = importlib.import_module('gateway.service.app')
    client = TestClient(app_module.app)
    headers = {'Authorization': 'Bearer ' + keygen.generate_key(client_name=f'usr-{UID}')}
    for route in ('/api/v1/user/preferences', '/api/user/preferences'):
        assert client.post(route, headers=headers, content='{').status_code == 400
        response = client.post(route, headers=headers, json=[])
        assert response.status_code == 400
        assert response.json()['persisted'] is False


def test_local_and_guest_paths_never_claim_durable_save(monkeypatch):
    store = importlib.import_module('gateway.service.preference_store')
    result = store.save_user_preferences(UID, {'studio_settings': {'language': 'it'}})
    assert result['persisted'] is False
    assert result['source'] == 'local'
    monkeypatch.setenv('ENV', 'production')
    guest = store.save_user_preferences('usr-guest-' + 'a' * 64, {'theme': 'dark'})
    assert guest['persisted'] is False


@pytest.mark.parametrize('missing', ['SUPABASE_URL', 'SUPABASE_SERVICE_ROLE_KEY'])
def test_partial_cloud_configuration_fails_closed(cloud, monkeypatch, missing):
    store, _, _ = cloud
    monkeypatch.delenv(missing)
    with pytest.raises(store.PreferenceStoreUnavailable):
        store.get_user_preferences(UID)


@pytest.mark.parametrize('method,path', [
    ('GET', '/api/v1/user/preferences'),
    ('PUT', '/api/v1/user/preferences'),
    ('POST', '/api/v1/user/preferences/tool-card/browser/hide'),
    ('POST', '/api/v1/user/preferences/tool-card/browser/restore'),
])
def test_preference_aliases_share_fail_closed_store(cloud, monkeypatch, method, path):
    store, _, _ = cloud
    app_module = importlib.import_module('gateway.service.app')
    monkeypatch.setattr(store, '_sb_request', Mock(side_effect=RuntimeError('private-test-detail')))
    client = TestClient(app_module.app)
    headers = {'Authorization': 'Bearer ' + keygen.generate_key(client_name=f'usr-{UID}')}
    response = client.request(method, path, headers=headers, json={})
    assert response.status_code == 503
    assert response.json()['persisted'] is False
    assert 'private-test-detail' not in response.text
