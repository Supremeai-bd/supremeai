"""বাংলা: Gateway-তে base/plural/numbered key একই parsing চুক্তি মানবে।"""

import os

import pytest

from gateway.service.free_route_policy import WEB_SLOT_PROVIDERS
from gateway.service.pool import FederationSquad, ProviderKeyPool

KEY_A = "fixture-provider-key-alpha"
KEY_B = "fixture-provider-key-bravo"
API_PREFIXES = [
    (provider, prefixes[0])
    for provider, prefixes in FederationSquad.PREFIX_MAP.items()
    if provider not in WEB_SLOT_PROVIDERS
]


@pytest.fixture(autouse=True)
def clean_provider_env(monkeypatch):
    # বাংলা মন্তব্য: runner-এর আসল credential নয়, শুধু নিচের fixture key ব্যবহার হবে।
    prefixes = tuple(prefix for values in FederationSquad.PREFIX_MAP.values() for prefix in values)
    for name in list(os.environ):
        if name.upper().startswith(prefixes):
            monkeypatch.delenv(name)


@pytest.mark.parametrize(("provider", "prefix"), API_PREFIXES)
@pytest.mark.parametrize(
    ("suffix", "value", "expected"),
    [
        ("", KEY_A, {KEY_A}),
        ("", f"{KEY_A},{KEY_B}", {KEY_A, KEY_B}),
        ("S", KEY_A, {KEY_A}),
        ("S", f"{KEY_A}, {KEY_B}", {KEY_A, KEY_B}),
        ("_2", f"{KEY_A},{KEY_B}", {KEY_A, KEY_B}),
    ],
)
def test_all_api_providers_accept_same_key_formats(monkeypatch, provider, prefix, suffix, value, expected):
    monkeypatch.setenv(prefix + suffix, value)
    pool = ProviderKeyPool(provider, FederationSquad.PREFIX_MAP[provider])
    assert {slot.key for slot in pool.slots} == expected
    assert len({slot.name for slot in pool.slots}) == len(expected)


@pytest.mark.parametrize("alias", ["HF_TOKEN", "HUGGINGFACE_TOKEN", "HF_API_KEY", "HUGGINGFACE_API_KEY"])
@pytest.mark.parametrize("value", [KEY_A, f"{KEY_A},{KEY_B}"])
def test_huggingface_aliases_reach_squad(monkeypatch, alias, value):
    monkeypatch.setenv(alias, value)
    squad = FederationSquad()
    assert {slot.key for slot in squad.pools["huggingface"].slots} == set(value.split(","))


def test_split_members_are_trimmed_validated_and_deduplicated(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", f''' "{KEY_A}", '{KEY_B}', undefined, placeholder, , xxxxxxxx ''')
    pool = ProviderKeyPool("groq", "GROQ_API_KEY")
    assert {slot.key for slot in pool.slots} == {KEY_A, KEY_B}
    assert len(pool.slots) == 2
    assert all(slot.key not in slot.name for slot in pool.slots)


def test_exclusions_apply_before_comma_split(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", f"{KEY_A},{KEY_B}")
    for suffix in ("_DEPLOYMENT_MONITOR", "_MODEL", "_URL", "_BASE_URL"):
        monkeypatch.setenv("GROQ_API_KEY" + suffix, "fixture-dedicated-alpha,fixture-dedicated-bravo")
    pool = ProviderKeyPool("groq", "GROQ_API_KEY")
    assert {slot.key for slot in pool.slots} == {KEY_A, KEY_B}


def test_alias_dedup_and_reload_are_idempotent(monkeypatch):
    monkeypatch.setenv("HF_TOKEN", f"{KEY_A},{KEY_B}")
    monkeypatch.setenv("HUGGINGFACE_TOKEN", KEY_A)
    monkeypatch.setenv("HF_API_KEYS", KEY_B)
    pool = ProviderKeyPool("huggingface", FederationSquad.PREFIX_MAP["huggingface"])
    assert len(pool.slots) == 2
    before = [(slot.name, slot.key) for slot in pool.slots]
    assert pool.discover_keys() == 2
    assert [(slot.name, slot.key) for slot in pool.slots] == before


def test_web_session_comma_value_is_not_split_into_api_keys(monkeypatch):
    # বাংলা মন্তব্য: browser cookie/session opaque; API key parsing যেন সেটি না বদলায়।
    provider = next(iter(WEB_SLOT_PROVIDERS))
    monkeypatch.setenv("FIXTURE_SESSION", "fixture-cookie-a,fixture-cookie-b")
    assert ProviderKeyPool(provider, "FIXTURE_SESSION").slots == []


def test_huggingface_aliases_do_not_bypass_route_approval(monkeypatch):
    monkeypatch.setenv("HF_TOKEN", KEY_A)
    monkeypatch.delenv("SUPREMEAI_FREE_ROUTE_POLICY", raising=False)
    monkeypatch.delenv("SUPREMEAI_FREE_ROUTE_FAIL_OPEN", raising=False)
    squad = FederationSquad()
    assert len(squad.pools["huggingface"].slots) == 1
    assert squad.get_candidate_slots("huggingface") == []
