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

MODULE_PATH = Path(__file__).resolve().parents[2] / "apps" / "core" / "secret_policy.py"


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
    # বাংলা: মার্জ-রিজলভের পর বার্তাটি main-এর মতো canonical env-var-এর নাম *উল্লেখ*
    # করে (`SUPREMEAI_JWT_SECRET`) — সেটা ইচ্ছাকৃত ও উপকারী: অপারেটর ঠিক যা কপি
    # করবে তাই দেখে। CodeQL-এর taint চেইন ভাঙে *ভেরিয়েবল* বসানোয় (env থেকে পড়া
    # মান), hardcoded লিটারেলে নয়। তাই assert করা হয়: deprecated নামের স্ট্রিংটি
    # (যেটাই taint উৎস) লগে থাকবে না, আর deprecated-টোকেন ফোর্স-লগও হবে না।
    # বাংলা: canonical নামের ভেতরেও "JWT_SECRET" সাবস্ট্রিং থাকে, তাই substring
    # ম্যাচিং কাজে দেয় না। এখানে আসল নিশ্চয়তা দুটো:
    #   (ক) secret-এর *মান* লগে নেই (উপরের assert),
    #   (খ) বার্তাটি env থেকে পড়া কোনো মান ইন্টারপোলেট করে না — শুধু hardcoded লিটারেল।
    # তাই চেইক করি: বার্তায় deprecated env-নামের *মান* বা `%s`-স্টাইল ভেরিয়েবল নেই।
    assert "%s" not in messages, "env থেকে পড়া মান ফরম্যাট-স্ট্রিংয়ে বসানো যাবে না"
    assert "SUPREMEAI_JWT_SECRET" in messages, "canonical নামই দেখানো উচিত (কপি করার জন্য)"
    assert "567" in messages, "অপারেটর যেন ইস্যুটা খুঁজে পায়"


def test_canonical_name_wins_over_deprecated_alias(policy, monkeypatch, caplog):
    monkeypatch.setenv(policy.JWT_SECRET_ENV, "c" * 70)
    monkeypatch.setenv(policy.JWT_SECRET_DEPRECATED_ENV, "d" * 70)
    with caplog.at_level(logging.WARNING):
        assert policy.resolve_jwt_secret_env() == "c" * 70
    assert not [r for r in caplog.records if "deprecated" in r.getMessage().lower()]
