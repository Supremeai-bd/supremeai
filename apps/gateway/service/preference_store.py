"""বাংলা মন্তব্য: registered account-এর canonical Supabase preferences; local/guest ফল স্পষ্ট non-durable।"""
from __future__ import annotations

import copy
import json
import logging
import os
import re
import time
from typing import Any
from urllib.parse import quote

from . import storage as _local
from .sync_hub import _sb_request, _supabase_env
from .auth_identity import is_registered_user_id

logger = logging.getLogger('supremeai.preference_store')
_LOCALE = re.compile(r'[a-z]{2,3}(?:-[a-z0-9]{2,8}){0,3}')


class PreferenceStoreUnavailable(RuntimeError):
    """বাংলা মন্তব্য: configured account store ব্যর্থ হলে local success fallback নয়।"""


class PreferenceValidationError(ValueError):
    """বাংলা মন্তব্য: client payload invalid; database call-এর আগেই বাদ।"""

    # বাংলা মন্তব্য: CWE-209 হার্ডেনিং (issue #1840) — response-body-তে কেবল এই ফিক্সড
    # literal বা raise-সাইটে স্পষ্টভাবে দেওয়া client_message যাবে; str(exc) কখনো নয়।
    client_message = 'Invalid preference payload.'

    def __init__(self, message: str, *, client_message: str | None = None):
        super().__init__(message)
        if client_message is not None:
            self.client_message = client_message


def _cloud(user_id: str) -> bool:
    if not is_registered_user_id(user_id):
        return False
    url, key = _supabase_env()
    if url and key:
        return True
    configured = any(os.getenv(k) for k in ('SUPABASE_URL', 'SUPABASE_SERVICE_ROLE_KEY', 'SUPABASE_SERVICE_KEY'))
    production = (os.getenv('ENV') or os.getenv('ENVIRONMENT') or '').lower() in ('prod', 'production') or bool(os.getenv('RENDER'))
    if configured or production:
        raise PreferenceStoreUnavailable('Account preference storage is temporarily unavailable.')
    return False


def _guest_uses_memory_fallback() -> bool:
    """বাংলা মন্তব্য: production-এ unprovisioned durable SQLite path-এ local/guest
    ইউজারের জন্য SQLite স্পর্শ নয় (#2438-এর fail-closed চুক্তি) — guest আগে থেকেই
    ephemeral, তাই সৎ in-memory fallback (persisted=False, source='local') ব্যবহার
    হবে; কোনো durable-save দাবি বা 500 নয়।"""
    if not _local._is_production_storage_env():
        return False
    explicitly_provisioned = bool(
        os.getenv('SUPREMEAI_DB_PATH', '').strip() or os.getenv('SUPREMEAI_DATA_DIR', '').strip()
    )
    return not explicitly_provisioned


def _memory_get(user_id: str) -> dict[str, Any]:
    """বাংলা: storage-এর _MEM_FALLBACK-এর একই semantic — কেবল non-registered ইউজারের জন্য।"""
    stored = _local._MEM_FALLBACK['preferences'].get(user_id)
    return {
        'user_id': user_id,
        'preferences': {**_local._default_prefs(), **(stored or {})},
        'updated_at': time.time(),
        'persisted': False,
        'source': 'local',
    }


def _memory_save(user_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    """বাংলা: storage.save_user_preferences-এর মতোই merge/action semantics,
    কেবল লক্ষ্য _MEM_FALLBACK — কোনো disk touch নয়।"""
    current = copy.deepcopy(_memory_get(user_id)['preferences'])
    if 'hidden_tool_cards' in patch and isinstance(patch['hidden_tool_cards'], list):
        current['hidden_tool_cards'] = list(dict.fromkeys(patch['hidden_tool_cards']))
    action = patch.get('action')
    tool_id = patch.get('tool_id')
    if action == 'hide_tool' and tool_id and tool_id not in current['hidden_tool_cards']:
        current['hidden_tool_cards'].append(tool_id)
    elif action == 'unhide_tool' and tool_id:
        current['hidden_tool_cards'] = [t for t in current['hidden_tool_cards'] if t != tool_id]
    for key, value in patch.items():
        if key not in ('action', 'tool_id', 'user_id'):
            current[key] = value
    now = time.time()
    _local._MEM_FALLBACK['preferences'][user_id] = copy.deepcopy(current)
    return {
        'user_id': user_id,
        'preferences': current,
        'updated_at': now,
        'persisted': False,
        'source': 'local',
    }


def _patch(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise PreferenceValidationError('Preference patch must be an object.', client_message='Preference patch must be an object.')
    try:
        if len(json.dumps(value, allow_nan=False).encode('utf-8')) > 512_000:
            raise PreferenceValidationError('Preference patch is too large.', client_message='Preference patch is too large.')
    except (TypeError, ValueError) as exc:
        raise PreferenceValidationError('Invalid preference payload.', client_message='Invalid preference payload.') from exc
    out = copy.deepcopy(value)
    for key in ('studio_settings', 'voice_tts_config'):
        group = out.get(key)
        if key in out and not isinstance(group, dict):
            raise PreferenceValidationError('Invalid preference group.', client_message='Invalid preference group.')
        if isinstance(group, dict) and 'language' in group:
            lang = group['language']
            lang = lang.strip().lower() if isinstance(lang, str) else ''
            if not _LOCALE.fullmatch(lang):
                raise PreferenceValidationError('Invalid language code.', client_message='Invalid language code.')
            group['language'] = lang
    if 'hidden_tool_cards' in out:
        cards = out['hidden_tool_cards']
        if not isinstance(cards, list) or any(not isinstance(card, str) or not card or len(card) > 128 for card in cards):
            raise PreferenceValidationError('Invalid hidden tool cards.', client_message='Invalid hidden tool cards.')
        out['hidden_tool_cards'] = list(dict.fromkeys(cards))
    action = out.get('action')
    if action is not None and (action not in ('hide_tool', 'unhide_tool') or
            not isinstance(out.get('tool_id'), str) or not 0 < len(out['tool_id']) <= 128):
        raise PreferenceValidationError('Invalid tool action.', client_message='Invalid tool action.')
    return out


def _contains(actual: Any, desired: Any) -> bool:
    if isinstance(desired, dict):
        return isinstance(actual, dict) and all(key in actual and _contains(actual[key], value) for key, value in desired.items())
    return actual == desired


def _row(value: Any, user_id: str) -> dict[str, Any]:
    if not isinstance(value, dict) or value.get('user_id') != user_id or not isinstance(value.get('preferences'), dict):
        raise PreferenceStoreUnavailable('Invalid account preference storage response.')
    return {**value, 'preferences': {**_local._default_prefs(), **value['preferences']},
            'persisted': True, 'source': 'database'}


def _commit(user_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    # বাংলা মন্তব্য: legacy seed শুধু INSERT-এ; concurrent/newer DB row কখনো overwrite নয়।
    legacy = _local.get_user_preferences(user_id)['preferences']
    values = {key: value for key, value in patch.items() if key not in ('user_id', 'action', 'tool_id')}
    result = _sb_request('rpc/patch_gateway_preferences', 'POST', {
        'p_user_id': user_id, 'p_patch': values, 'p_seed': legacy,
        'p_action': patch.get('action'), 'p_tool_id': patch.get('tool_id'),
    })
    saved = _row(result, user_id)
    if not _contains(result['preferences'], values):
        raise PreferenceStoreUnavailable('Account preference save was not confirmed.')
    action = patch.get('action')
    if action:
        cards = result['preferences'].get('hidden_tool_cards')
        if not isinstance(cards, list) or ((patch['tool_id'] in cards) != (action == 'hide_tool')):
            raise PreferenceStoreUnavailable('Account tool preference save was not confirmed.')
    return saved


def get_user_preferences(user_id: str = 'usr-admin-primary') -> dict[str, Any]:
    if not _cloud(user_id):
        if _guest_uses_memory_fallback():
            return _memory_get(user_id)
        return {**_local.get_user_preferences(user_id), 'persisted': False, 'source': 'local'}
    try:
        rows = _sb_request(f'user_preferences?user_id=eq.{quote(user_id, safe="")}&select=user_id,preferences,updated_at&limit=1', 'GET')
        if not isinstance(rows, list) or len(rows) > 1:
            raise PreferenceStoreUnavailable('Invalid account preference storage response.')
        return _row(rows[0], user_id) if rows else _commit(user_id, {})
    except PreferenceStoreUnavailable:
        raise
    except Exception as exc:
        logger.warning('Account preference read failed (%s)', type(exc).__name__)
        raise PreferenceStoreUnavailable('Account preference storage is temporarily unavailable.') from None


def save_user_preferences(user_id: str, patch_data: dict[str, Any]) -> dict[str, Any]:
    patch = _patch(patch_data)
    if not _cloud(user_id):
        if _guest_uses_memory_fallback():
            return _memory_save(user_id, patch)
        return {**_local.save_user_preferences(user_id, patch), 'persisted': False, 'source': 'local'}
    try:
        return _commit(user_id, patch)
    except PreferenceStoreUnavailable:
        raise
    except Exception as exc:
        logger.warning('Account preference write failed (%s)', type(exc).__name__)
        raise PreferenceStoreUnavailable('Account preference storage is temporarily unavailable.') from None
