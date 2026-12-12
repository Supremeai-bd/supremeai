"""বাংলা: `core/secret_policy.py`-এর ডিপ্রিকেশন-ওয়ার্নিং কখনো secret (বা তার env-নাম) ফাঁস করবে না।

CodeQL `py/clear-text-logging-sensitive-data` (লাইন ৫২–৫৩) ধরেছিল যে ওয়ার্নিং-এ
env-var-এর নাম বসানো হচ্ছিল। মান ফাঁস হচ্ছিল না, কিন্তু নামটাই টেইন্ট উৎস — তাই
লগ এখন নাম-নিরপেক্ষ। এই টেস্ট সেটাই পিন করে।
"""

from __future__ import annotations

import importlib.util
import logging
from pathlib import Path

import pytest

MODULE_PATH = Path(__file__).resolve().parents[2] / "core" / "secret_policy.py"


@pytest.fixture()
def policy():
    spec = importlib.util.spec_from_file_location("_secret_policy_under_test", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_deprecated_alias_warning_leaks_neither_value_nor_env_name(policy, monkeypatch, caplog):
    secret = "S3cr3t-" + "x" * 60
    monkeypatch.delenv(policy.JWT_SECRET_ENV, raising=False)
    monkeypatch.setenv(policy.JWT_SECRET_DEPRECATED_ENV, secret)

    with caplog.at_level(logging.WARNING):
        assert policy.resolve_jwt_secret_env() == secret

    messages = "\n".join(r.getMessage() for r in caplog.records)
    assert messages, "deprecated alias ব্যবহারে সতর্কবার্তা থাকতেই হবে"
    assert secret not in messages, "secret-এর মান কখনো লগে যাবে না"
    assert policy.JWT_SECRET_DEPRECATED_ENV not in messages, "env-var-এর নামও লগে যাবে না"
    assert policy.JWT_SECRET_ENV not in messages, "canonical env-var-এর নামও লগে যাবে না"
    assert "567" in messages, "অপারেটর যেন ইস্যুটা খুঁজে পায়"


def test_canonical_name_wins_over_deprecated_alias(policy, monkeypatch, caplog):
    monkeypatch.setenv(policy.JWT_SECRET_ENV, "c" * 70)
    monkeypatch.setenv(policy.JWT_SECRET_DEPRECATED_ENV, "d" * 70)
    with caplog.at_level(logging.WARNING):
        assert policy.resolve_jwt_secret_env() == "c" * 70
    assert not [r for r in caplog.records if "deprecated" in r.getMessage().lower()]
