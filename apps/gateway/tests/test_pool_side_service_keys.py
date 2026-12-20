"""Side services (embeddings, image generation) resolve provider keys via the pool.

বাংলা: K1.5 provider-key growth guard — পার্শ্ব-সার্ভিস নিজে os.getenv দিয়ে কাঁচা key পড়বে না;
pool-এর একই discovery পথ (PREFIX_MAP) ব্যবহার করবে, আর পুরনো অগ্রাধিকার অটুট থাকবে।
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from gateway.service import image_generation
from gateway.service.pool import configured_provider_key, primary_key_env

_KEY_ENVS = (
    "HF_API_KEY", "HUGGINGFACE_API_KEY", "HF_TOKEN", "HUGGINGFACE_TOKEN", "HF_API_KEYS",
    "GEMINI_API_KEY", "GOOGLE_API_KEY", "JULES_API_KEY", "GEMINI_API_KEYS",
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    # numbered/suffixed variants (GEMINI_API_KEY_2, HF_TOKEN_X) also feed discovery — clear them all.
    for name in list(os.environ):
        if name.startswith(_KEY_ENVS):
            monkeypatch.delenv(name, raising=False)


def test_missing_key_is_empty_string():
    assert configured_provider_key("huggingface") == ""
    assert configured_provider_key("gemini") == ""
    assert configured_provider_key("not-a-provider") == ""


def test_previous_precedence_is_kept(monkeypatch):
    monkeypatch.setenv("HUGGINGFACE_API_KEY", "hf_second_aaaaaaaaaaaaaaaa")
    monkeypatch.setenv("HF_API_KEY", "hf_first_bbbbbbbbbbbbbbbbbb")
    assert configured_provider_key("huggingface") == "hf_first_bbbbbbbbbbbbbbbbbb"
    monkeypatch.setenv("GOOGLE_API_KEY", "AIza_second_cccccccccccccccc")
    monkeypatch.setenv("GEMINI_API_KEY", "AIza_first_dddddddddddddddd")
    assert configured_provider_key("gemini") == "AIza_first_dddddddddddddddd"


def test_pool_aliases_now_count_for_side_services(monkeypatch):
    # আগে image generation শুধু HF_API_KEY/HUGGINGFACE_API_KEY দেখত; serving pool HF_TOKEN-ও মানে।
    monkeypatch.setenv("HF_TOKEN", "hf_token_eeeeeeeeeeeeeeeeeeee")
    assert configured_provider_key("huggingface") == "hf_token_eeeeeeeeeeeeeeeeeeee"


def test_primary_key_env_names_match_operator_messages():
    assert primary_key_env("huggingface") == "HF_API_KEY"
    assert primary_key_env("gemini") == "GEMINI_API_KEY"
    assert image_generation.MSG_NOT_CONFIGURED == (
        "image generation is not configured on this deployment "
        "(set HF_API_KEY to enable HuggingFace-backed generation)"
    )
    assert image_generation.MSG_KEY_REJECTED == "HF_API_KEY was rejected by HuggingFace (401)"
    assert len(image_generation.PUBLIC_UNAVAILABLE_MESSAGES) == 4


@pytest.mark.parametrize("module", ["embeddings.py", "image_generation.py"])
def test_side_services_do_not_read_raw_provider_keys(module):
    src = (Path(__file__).resolve().parents[1] / "service" / module).read_text(encoding="utf-8")
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "HF_API_KEY", "HUGGINGFACE_API_KEY"):
        assert f'getenv("{name}"' not in src
        assert f'environ.get("{name}"' not in src
