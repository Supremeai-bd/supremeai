"""Runtime contract delivery and fail-closed behavior for standalone images."""
# বাংলা মন্তব্য (#2297 DEC-2): public-mirror ছাড়া isolated image-এ vendored contract
# লোড, বাইট-সমতা এবং fail-closed fallback যাচাই।
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess  # nosec B404 - static list-argv test invocation only
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "public-mirror/packages/contracts"
VENDOR = ROOT / "apps/core/security/contract_data"
SPEC = importlib.util.spec_from_file_location(
    "contract_loader_standalone", ROOT / "apps/core/security/contract_loader.py"
)
loader = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(loader)


# বাংলা মন্তব্য (#3262): agent-capability-receipts.json যোগ — চ্যাট-টুল-লুপের মডিউল-import এটি পড়ে।
@pytest.mark.parametrize(
    "name",
    ["network-policy.json", "pii-policy.json", "agent-capability-receipts.json"],
)
def test_vendored_contract_bytes_match_canonical(name):
    assert (VENDOR / name).read_bytes() == (SOURCE / name).read_bytes()
    assert isinstance(json.loads((VENDOR / name).read_text(encoding="utf-8")), dict)


def test_standalone_image_uses_vendored_contracts(tmp_path, monkeypatch):
    monkeypatch.setattr(loader, "_CONTRACTS_ROOT", tmp_path / "missing")
    for name in ("network-policy.json", "pii-policy.json"):
        assert loader.load_contract_json(name) == json.loads(
            (SOURCE / name).read_text(encoding="utf-8")
        )


def test_missing_file_in_existing_canonical_directory_does_not_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(loader, "_CONTRACTS_ROOT", tmp_path)
    with pytest.raises(FileNotFoundError):
        loader.load_contract_json("network-policy.json")


def test_invalid_canonical_json_does_not_fallback(tmp_path, monkeypatch):
    (tmp_path / "network-policy.json").write_text("{invalid", encoding="utf-8")
    monkeypatch.setattr(loader, "_CONTRACTS_ROOT", tmp_path)
    with pytest.raises(json.JSONDecodeError):
        loader.load_contract_json("network-policy.json")


def test_unknown_contract_and_missing_vendored_copy_fail_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(loader, "_CONTRACTS_ROOT", tmp_path / "missing")
    monkeypatch.setattr(loader, "_VENDORED_ROOT", tmp_path)
    with pytest.raises(FileNotFoundError):
        loader.load_contract_json("../other.json")
    with pytest.raises(FileNotFoundError):
        loader.load_contract_json("network-policy.json")


def test_core_and_gateway_images_include_contract_data():
    core_docker = (ROOT / "apps/core/Dockerfile").read_text(encoding="utf-8")
    gateway_docker = (ROOT / "apps/gateway/Dockerfile").read_text(encoding="utf-8")
    assert "COPY --chown=supremeai:supremeai . ." in core_docker
    assert "COPY --chown=supremeai:supremeai apps/core/ core/" in gateway_docker
    assert (ROOT / "apps/core/security/contract_data/network-policy.json").is_file()
    assert (ROOT / "apps/core/security/contract_data/pii-policy.json").is_file()
    # বাংলা মন্তব্য (#3262): এটি ছাড়া গেটওয়ে ইমেজে প্রতিটি চ্যাট ৫০০ হয়।
    assert (ROOT / "apps/core/security/contract_data/agent-capability-receipts.json").is_file()


def test_real_python_consumers_work_in_standalone_layout(tmp_path, monkeypatch):
    from core.memory import pii_sanitizer
    from core.plugins import mcp_security
    from core.security import contract_loader

    monkeypatch.setattr(contract_loader, "_CONTRACTS_ROOT", tmp_path / "missing")
    monkeypatch.setattr(mcp_security, "_NETWORK_POLICY_CACHE", None)
    monkeypatch.setattr(pii_sanitizer, "_POLICY_CACHE", None)
    monkeypatch.setattr(pii_sanitizer, "_COMPILED_CACHE", None)
    assert mcp_security.MCPSecurityGuard.is_safe_url("https://localhost/mcp") is False
    policy = pii_sanitizer.load_pii_policy()
    for vector in policy["testVectors"]:
        assert pii_sanitizer.strip_pii(vector["input"]) == vector["expected"]


def test_simulated_image_imports_and_enforces_packaged_contracts(tmp_path):
    """Copy Core without a repo-root mirror; run real consumers in a new process."""
    shutil.copytree(
        ROOT / "apps" / "core",
        tmp_path / "core",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    assert not (tmp_path / "public-mirror").exists()
    code = """
import core
from pathlib import Path
from core.security import contract_loader
from core.plugins.mcp_security import MCPSecurityGuard
from core.memory.pii_sanitizer import load_pii_policy, strip_pii
assert Path(core.__file__).resolve().is_relative_to(Path.cwd())
assert not contract_loader._CONTRACTS_ROOT.exists()
assert MCPSecurityGuard.is_safe_url("https://localhost/mcp") is False
for vector in load_pii_policy()["testVectors"]:
    assert strip_pii(vector["input"]) == vector["expected"]
# বাংলা মন্তব্য (#3262): প্রোডাকশনে ঠিক এই import-টিই (public-mirror ছাড়া ইমেজে) FileNotFoundError দিয়ে
# চ্যাট ৫০০ করত — এখানে একই অবস্থায় আসল মডিউল import + চুক্তি পড়া যাচাই হয়।
from core.agents.framework.capability_receipts import CONTRACT as RECEIPTS_CONTRACT, LIFECYCLE
assert len(RECEIPTS_CONTRACT["lifecycle"]) > 0 and LIFECYCLE == tuple(RECEIPTS_CONTRACT["lifecycle"])
"""
    env = os.environ.copy()
    # বাংলা মন্তব্য: repo checkout বাদ দিয়ে কেবল কপি করা core ডিরেক্টরি থেকেই import হবে।
    inherited = [
        p
        for p in env.get("PYTHONPATH", "").split(os.pathsep)
        if p and Path(p).resolve() != ROOT
    ]
    env["PYTHONPATH"] = os.pathsep.join([str(tmp_path), *inherited])
    result = subprocess.run(  # nosec B603 - static interpreter invocation with constant script
        [sys.executable, "-c", code],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
