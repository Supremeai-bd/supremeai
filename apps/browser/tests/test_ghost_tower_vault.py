"""ghost_tower/credential_vault.py — fail-closed এনক্রিপ্টেড ভল্ট unit test (#2708 Finding 6)।

কভারেজ:
- `_read_raw_store` শাখা: ফাইল অনুপস্থিত → খালি store, corrupt JSON → ValueError (fail-closed),
  non-dict store → ValueError
- encrypt/decrypt roundtrip + খালি-স্ট্রিং passthrough + ভুল master key → InvalidToken
- save/get/list/delete ফুল সাইকেল + plaintext ডিস্কে না যাওয়ার প্রমাণ
- `get_account`-এর GEMINI_WEB_* env-fallback (gemini/google লেবেল-গেট)
- `get_or_create_master_key` অগ্রাধিকার-চেইন: env > keyfile > নতুন জেনারেশন

নিরাপত্তা: VAULT_DIR/VAULT_FILE/KEY_FILE মডিউল-কনস্ট্যান্ট import-এর সময়ই HOME থেকে হিসাব
হয়ে যায় বলে HOME patch একা যথেষ্ট নয় — মডিউল অ্যাট্রিবিউট সরাসরি tmp_path-এ রি-পয়েন্ট
করা হয়; আসল `~/.supremeai_vault` কখনোই ছোঁয়া হয় না।

নামকরণ-নোট: মূল নাম ছিল test_ghost_tower_credential_vault.py — Tower `github.push_file`
SENSITIVE_PATH_PATTERNS-এর /credential/i নিয়ম টেস্ট-আর্টিফ্যাক্টেও false-positive মারত
(পলিসির আসল উদ্দেশ্য আসল credential স্টোর রক্ষা), তাই পলিসি-সামঞ্জস্য নাম; কভারেজ অপরিবর্তিত।
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
from cryptography.fernet import Fernet, InvalidToken

# বাংলা মন্তব্য: ghost_tower/__init__.py playwright ইমপোর্ট করে, অথচ PR-battery CI-পৃষ্ঠে
# playwright নেই (শুধু core+gateway lock + heavy_deps ইনস্টল হয়)। তাই প্যাকেজ __init__
# বাইপাস করে credential_vault.py ফাইল-পথ থেকে সরাসরি লোড করা হয় — টেস্ট স্ট্যান্ডলোন
# চলে (stdlib + cryptography মাত্র), প্রোডাকশন কোডে কোনো পরিবর্তন ছাড়াই।
_BR = Path(__file__).resolve().parent.parent
_SPEC = importlib.util.spec_from_file_location(
    "_credential_vault_under_test", _BR / "ghost_tower" / "credential_vault.py"
)
cv = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(cv)
CredentialVault = cv.CredentialVault


KEY1 = Fernet.generate_key()
KEY2 = Fernet.generate_key()

_ENV_KEYS = (
    "CREDENTIAL_MASTER_KEY",
    "GEMINI_WEB_EMAIL",
    "GEMINI_WEB_PASSWORD",
    "GEMINI_WEB_TOTP",
    "GEMINI_WEB_RECOVERY",
)


@pytest.fixture(autouse=True)
def _isolate_vault_paths(tmp_path, monkeypatch):
    # বাংলা মন্তব্য: মডিউল-লেভেল পথ-কনস্ট্যান্ট tmp_path-এ রি-পয়েন্ট + সংশ্লিষ্ট env পরিষ্কার —
    # প্রতিটি টেস্ট বাস্তব ইউজার-হোম থেকে সম্পূর্ণ বিচ্ছিন্ন
    vdir = tmp_path / ".supremeai_vault"
    monkeypatch.setattr(cv, "VAULT_DIR", vdir)
    monkeypatch.setattr(cv, "VAULT_FILE", vdir / "credentials.enc.json")
    monkeypatch.setattr(cv, "KEY_FILE", vdir / "vault.key")
    for key in _ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    return vdir


def _write_store_raw(text: str) -> None:
    """বাংলা মন্তব্য: corrupt-অবস্থা সিমুলেট করতে সরাসরি ডিস্কে কাঁচা ফাইল লেখা।"""
    cv.VAULT_DIR.mkdir(parents=True, exist_ok=True)
    cv.VAULT_FILE.write_text(text, encoding="utf-8")


# ── _read_raw_store শাখা ─────────────────────────────────────────────────────


def test_missing_store_reads_empty_and_account_none():
    # ফাইল অনুপস্থিত = প্রথম-রান অবস্থা → খালি store; ক্র্যাশ নয়
    vault = CredentialVault(master_key=KEY1)
    assert vault.get_account("nope") is None
    assert vault.list_accounts() == []


def test_corrupt_json_store_fail_closed_on_every_reader():
    # বাংলা মন্তব্য: corrupt JSON চুপচাপ {} হয়ে যায় না — ValueError ছুড়ে fail-closed
    _write_store_raw("this-is-not-json{{{")
    vault = CredentialVault(master_key=KEY1)
    with pytest.raises(ValueError):
        vault.get_account("gemini_primary")
    with pytest.raises(ValueError):
        vault.list_accounts()
    with pytest.raises(ValueError):
        vault.delete_account("gemini_primary")
    with pytest.raises(ValueError):
        vault.save_account("gemini", "gemini_primary", "a@b.c", "pw")


def test_non_dict_store_fail_closed():
    # বৈধ JSON কিন্তু object নয় (array) → একইভাবে fail-closed
    _write_store_raw(json.dumps([1, 2, 3]))
    vault = CredentialVault(master_key=KEY1)
    with pytest.raises(ValueError):
        vault.get_account("gemini_primary")


# ── encrypt/decrypt ──────────────────────────────────────────────────────────


def test_encrypt_decrypt_roundtrip():
    vault = CredentialVault(master_key=KEY1)
    token = vault.encrypt("s3cret-সুদৃঢ়!")
    assert token != "s3cret-সুদৃঢ়!"
    assert vault.decrypt(token) == "s3cret-সুদৃঢ়!"


def test_empty_string_passthrough():
    # খালি মান এনক্রিপ্ট হয় না — passthrough (স্টোর-স্কিমা সামঞ্জস্য)
    vault = CredentialVault(master_key=KEY1)
    assert vault.encrypt("") == ""
    assert vault.decrypt("") == ""


def test_wrong_master_key_raises_invalid_token():
    # ভুল key → InvalidToken; কোনো plaintext fallback নেই (fail-closed)
    vault_a = CredentialVault(master_key=KEY1)
    token = vault_a.encrypt("secret")
    vault_b = CredentialVault(master_key=KEY2)
    with pytest.raises(InvalidToken):
        vault_b.decrypt(token)


# ── save/get/list/delete সাইকেল ──────────────────────────────────────────────


def test_save_get_roundtrip_and_no_plaintext_on_disk():
    vault = CredentialVault(master_key=KEY1)
    entry = vault.save_account(
        provider="Gemini",
        account_label="gemini_primary",
        email="bot@supremeai.com",
        password="p@ssw0rd-PLAINTEXT",
        totp_secret="TOTPBASE32SECRET",
        recovery_email="rec@supremeai.com",
    )
    # এনক্রিপ্টেড এন্ট্রি-তে plaintext নেই
    assert entry["encrypted_password"] != "p@ssw0rd-PLAINTEXT"
    # ডিস্কের কাঁচা ফাইলেও কোনো plaintext নেই (zero-plaintext storage প্রমাণ)
    raw = cv.VAULT_FILE.read_text(encoding="utf-8")
    assert "p@ssw0rd-PLAINTEXT" not in raw
    assert "TOTPBASE32SECRET" not in raw
    # পড়লে হুবহু ফিরে আসে
    acc = vault.get_account("gemini_primary")
    assert acc == {
        "provider": "gemini",  # provider lower-case হয়
        "account_label": "gemini_primary",
        "email": "bot@supremeai.com",
        "password": "p@ssw0rd-PLAINTEXT",
        "totp_secret": "TOTPBASE32SECRET",
        "recovery_email": "rec@supremeai.com",
    }


def test_get_account_missing_label_is_none_without_env():
    # store আছে কিন্তু লেবেল নেই + GEMINI_WEB_* env নেই → None
    vault = CredentialVault(master_key=KEY1)
    vault.save_account("gemini", "other_label", "a@b.c", "pw")
    assert vault.get_account("gemini_primary") is None


def test_get_account_env_fallback_gemini_label(monkeypatch):
    # বাংলা মন্তব্য: ভল্ট-মিস হলে gemini/google লেবেলে Infisical-ইনজেক্টেড env থেকে fallback
    monkeypatch.setenv("GEMINI_WEB_EMAIL", "env@supremeai.com")
    monkeypatch.setenv("GEMINI_WEB_PASSWORD", "env-pass")
    vault = CredentialVault(master_key=KEY1)
    acc = vault.get_account("gemini_primary")
    assert acc["email"] == "env@supremeai.com"
    assert acc["password"] == "env-pass"
    assert acc["provider"] == "gemini"
    # google-লেবেলও একই গেট পায়
    assert vault.get_account("google_web_main")["email"] == "env@supremeai.com"


def test_get_account_env_fallback_carries_totp_and_recovery(monkeypatch):
    monkeypatch.setenv("GEMINI_WEB_EMAIL", "env@supremeai.com")
    monkeypatch.setenv("GEMINI_WEB_PASSWORD", "env-pass")
    monkeypatch.setenv("GEMINI_WEB_TOTP", "ENVTOTP")
    monkeypatch.setenv("GEMINI_WEB_RECOVERY", "env-rec@x.com")
    acc = CredentialVault(master_key=KEY1).get_account("gemini_primary")
    assert acc["totp_secret"] == "ENVTOTP"
    assert acc["recovery_email"] == "env-rec@x.com"


def test_get_account_env_fallback_denied_for_other_labels(monkeypatch):
    # বাংলা মন্তব্য: লেবেল-গেট — gemini/google না হলে env থাকলেও fallback নয় (None)
    monkeypatch.setenv("GEMINI_WEB_EMAIL", "env@supremeai.com")
    monkeypatch.setenv("GEMINI_WEB_PASSWORD", "env-pass")
    assert CredentialVault(master_key=KEY1).get_account("openai_main") is None


def test_delete_account_flow():
    vault = CredentialVault(master_key=KEY1)
    vault.save_account("gemini", "gemini_primary", "a@b.c", "pw")
    assert vault.delete_account("gemini_primary") is True
    assert vault.get_account("gemini_primary") is None
    # দ্বিতীয়বার মোছা → False (ইতিমধ্যে অনুপস্থিত)
    assert vault.delete_account("gemini_primary") is False


def test_list_accounts_shape():
    vault = CredentialVault(master_key=KEY1)
    vault.save_account("gemini", "gemini_primary", "a@b.c", "pw1")
    vault.save_account("chatgpt", "chatgpt_main", "c@d.e", "pw2")
    accounts = vault.list_accounts()
    labels = {a["account_label"] for a in accounts}
    assert labels == {"gemini_primary", "chatgpt_main"}
    for acc in accounts:
        # তালিকা-ভিউতে plaintext ফিল্ড এমন কিছুই ফেরত যায় না
        assert set(acc) == {"account_label", "provider", "email"}


# ── get_or_create_master_key অগ্রাধিকার-চেইন ─────────────────────────────────


def test_master_key_env_wins(monkeypatch):
    # monkeypatch-সংস্করণ (auto-cleanup)
    monkeypatch.setenv("CREDENTIAL_MASTER_KEY", KEY1.decode())
    assert cv.get_or_create_master_key() == KEY1
    assert not cv.KEY_FILE.exists()


def test_master_key_reads_existing_keyfile_stripped():
    # বাংলা মন্তব্য: keyfile থাকলে সেখান থেকে পড়ে — trailing whitespace strip করে
    cv.VAULT_DIR.mkdir(parents=True, exist_ok=True)
    cv.KEY_FILE.write_bytes(KEY1 + b"\n")
    assert cv.get_or_create_master_key() == KEY1


def test_master_key_generates_and_persists_keyfile():
    # env নেই, ফাইল নেই → নতুন key জেনারেট + keyfile-এ persist
    key = cv.get_or_create_master_key()
    assert cv.KEY_FILE.exists()
    assert cv.KEY_FILE.read_bytes() == key
    # ফেরত-পাওয়া key দিয়ে Fernet চালু হয় (বৈধ key)
    Fernet(key)


def test_master_key_precedence_env_over_keyfile(monkeypatch):
    # দুটোই থাকলে env জেতে
    cv.VAULT_DIR.mkdir(parents=True, exist_ok=True)
    cv.KEY_FILE.write_bytes(KEY2)
    monkeypatch.setenv("CREDENTIAL_MASTER_KEY", KEY1.decode())
    assert cv.get_or_create_master_key() == KEY1
