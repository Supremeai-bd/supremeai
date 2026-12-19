"""Old LLM input paths and canonical modules share identity and state."""
import importlib
import pickle

import pytest


@pytest.mark.parametrize(('old', 'new'), [
    ('intent', 'intent_classification'),
    ('language_router', 'language_selection'),
    ('prompt_handler', 'prompt_utils'),
])
def test_legacy_module_is_canonical(old, new):
    assert importlib.import_module('core.' + old) is importlib.import_module('core.llm.' + new)


def test_legacy_class_pickle_reference_and_prompt_monkeypatch(monkeypatch):
    intent = importlib.import_module('core.llm.intent_classification')
    assert pickle.loads(b'ccore.intent\nIntent\n.') is intent.Intent
    old = importlib.import_module('core.prompt_handler')
    new = importlib.import_module('core.llm.prompt_utils')
    marker = object()
    monkeypatch.setattr(old, 'relocation_test_marker', marker, raising=False)
    assert new.relocation_test_marker is marker
