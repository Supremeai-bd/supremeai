"""বাংলা: package split-এর পুরনো import, object identity ও CLI চুক্তি।"""

from __future__ import annotations

import importlib
import os
import pickle
import subprocess
import sys
from pathlib import Path

import pytest

import core.competitive_kit as kit

# বাংলা: split-পূর্ব module-এর প্রতিটি public binding; incidental stdlib export-ও রাখা হয়েছে।
LEGACY_PUBLIC_NAMES = {
    "Any",
    "CitationVerifier",
    "ConfidenceScore",
    "ConfidenceScorer",
    "Enum",
    "GatewayUnavailableError",
    "HAS_REQUESTS",
    "LLMProvider",
    "MemoryFragment",
    "MultiLLMRouter",
    "PERSONALITIES",
    "PersonalityConfig",
    "PersonalityEngine",
    "PersonalityType",
    "SAFETY_CONFIGS",
    "SafetyLevel",
    "SafetyRule",
    "SmartContextManager",
    "TunableSafetyLayer",
    "VerifiedCitation",
    "asyncio",
    "dataclass",
    "datetime",
    "demonstrate_competitive_advantages",
    "hashlib",
    "logger",
    "math",
    "time",
    "timedelta",
}
OWNERS = {
    "personality": (
        "PersonalityType",
        "PersonalityConfig",
        "PERSONALITIES",
        "PersonalityEngine",
    ),
    "safety": ("SafetyLevel", "SafetyRule", "SAFETY_CONFIGS", "TunableSafetyLayer"),
    "confidence": ("ConfidenceScore", "ConfidenceScorer"),
    "citations": ("VerifiedCitation", "CitationVerifier"),
    "context": ("MemoryFragment", "SmartContextManager"),
    "routing": ("LLMProvider", "MultiLLMRouter"),
    "demo": ("demonstrate_competitive_advantages",),
}


@pytest.mark.parametrize("name", sorted(LEGACY_PUBLIC_NAMES))
def test_every_legacy_public_name_remains_importable(name):
    module = __import__("core.competitive_kit", fromlist=[name])
    assert getattr(module, name) is getattr(kit, name)


def test_optional_requests_alias_is_preserved():
    if kit.HAS_REQUESTS:
        assert kit.requests is importlib.import_module("httpx")


@pytest.mark.parametrize("module_name,names", OWNERS.items())
def test_facade_reexports_the_owning_objects(module_name, names):
    module = importlib.import_module(f"core.competitive_kit.{module_name}")
    for name in names:
        assert getattr(kit, name) is getattr(module, name)


@pytest.mark.parametrize(
    "name",
    [
        "PersonalityType",
        "PersonalityConfig",
        "PersonalityEngine",
        "SafetyLevel",
        "SafetyRule",
        "TunableSafetyLayer",
        "ConfidenceScore",
        "ConfidenceScorer",
        "VerifiedCitation",
        "CitationVerifier",
        "MemoryFragment",
        "SmartContextManager",
        "LLMProvider",
        "MultiLLMRouter",
    ],
)
def test_old_pickle_global_paths_still_resolve(name):
    # বাংলা: আগের pickles-এর GLOBAL opcode পুরনো module path-ই খুঁজবে; instance data নয়।
    payload = f"ccore.competitive_kit\n{name}\n.".encode()
    assert pickle.loads(payload) is getattr(kit, name)


@pytest.mark.parametrize(
    "value", [kit.PersonalityType.WITTY, kit.SafetyLevel.PROFESSIONAL]
)
def test_enum_pickle_roundtrip_keeps_identity(value):
    assert pickle.loads(pickle.dumps(value)) is value


def test_package_cli_help_is_executable_without_provider_calls():
    root = Path(__file__).resolve().parents[2]
    # বাংলা: `core` প্যাকেজ এখন `apps/core/`-এ — subprocess-এও পথ দিতে হয়
    # (in-process import conftest-এর sys.path দিয়ে চলে, subprocess আলাদা)।
    env = {**os.environ}
    env["PYTHONPATH"] = os.pathsep.join(
        [str(root / "apps"), env.get("PYTHONPATH", "")]
    ).rstrip(os.pathsep)
    result = subprocess.run(
        [sys.executable, "-m", "core.competitive_kit", "--help"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    for option in ("--demo", "--personality", "--safety-level"):
        assert option in result.stdout


async def test_router_still_propagates_gateway_unavailability(monkeypatch):
    from core.llm.llm_gateway import llm_gateway

    async def unavailable(**kwargs):
        raise kit.GatewayUnavailableError("offline fixture")

    monkeypatch.setattr(llm_gateway, "acompletion", unavailable)
    with pytest.raises(kit.GatewayUnavailableError, match="offline fixture"):
        await kit.MultiLLMRouter()._call_llm("gemini", "test-model", "fixture")
