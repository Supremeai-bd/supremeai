"""Browser state and legacy paths must share a single implementation."""
import importlib
import pickle

import pytest


@pytest.mark.parametrize(('legacy', 'canonical'), [
    ('browser_compat_store', 'compat_store'),
    ('browser_session_catalog', 'session_catalog'),
    ('browser_session_manager', 'session_manager'),
    ('browser_session_vault', 'session_vault'),
])
def test_legacy_path_is_same_live_module(legacy, canonical):
    old = importlib.import_module('core.' + legacy)
    new = importlib.import_module('core.tools.browser.' + canonical)
    assert old is new


def test_owner_and_tenant_isolation_and_legacy_pickle():
    old = importlib.import_module('core.browser_session_catalog')
    new = importlib.import_module('core.tools.browser.session_catalog')
    catalog = old.BrowserSessionCatalog()
    saved = old.SavedBrowserSession(tenant_id='t1', owner_id='a', label='safe', url='https://example.com')
    catalog.save(saved)
    assert catalog.list('t1', 'b') == []
    assert catalog.list('t2', 'a') == []
    assert catalog.revoke(saved.id, 't2', 'a') is False
    assert catalog.revoke(saved.id, 't1', 'b') is False
    assert catalog.list('t1', 'a') == [saved]
    # A pickle carrying the old class global remains loadable.
    assert pickle.loads(b'ccore.browser_session_catalog\nSavedBrowserSession\n.') is new.SavedBrowserSession
