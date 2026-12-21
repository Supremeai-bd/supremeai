"""Ensure the contract guard rejects missing/drifted vendored policy copies."""
# বাংলা মন্তব্য (#2297 DEC-2): contract_parity_guard ও run_guards WATCH_PATHS যাচাই।
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_guard_rejects_missing_and_drift(tmp_path):
    guard = load(ROOT / "ops/ci/contract_parity_guard.py", "contract_guard_runtime")
    src = tmp_path / "public-mirror/packages/contracts"
    vendor = tmp_path / "apps/core/security/contract_data"  # #2567
    src.mkdir(parents=True)
    vendor.mkdir(parents=True)
    for name in guard.RUNTIME_POLICY_FILES:
        (src / name).write_bytes(b'{"v": 1}\n')
        (vendor / name).write_bytes(b'{"v": 1}\n')
    assert guard.check_runtime_policy_copies(tmp_path) == []
    # #2630: public-mirror byte-faithful (-text) → CRLF canonical ≠ LF vendored
    # হলেও কনটেন্ট-সমান মানেই pass (line-ending noise false-red নয়)।
    (src / "network-policy.json").write_bytes(b'{"v": 1}\r\n')
    assert guard.check_runtime_policy_copies(tmp_path) == []
    (src / "network-policy.json").write_bytes(b'{"v": 1}\n')
    (vendor / "network-policy.json").write_bytes(b'{"v": 2}\n')
    assert any("differs" in e for e in guard.check_runtime_policy_copies(tmp_path))
    (vendor / "pii-policy.json").unlink()
    assert any("unavailable" in e for e in guard.check_runtime_policy_copies(tmp_path))


def test_changed_file_selection_covers_both_contract_roots():
    sys.path.insert(0, str(ROOT / "ops/ci"))
    try:
        import run_guards

        watch = run_guards._paths_for(
            ["python", "ops/ci/contract_parity_guard.py", "--check"]
        )
        for path in (
            "public-mirror/packages/contracts/network-policy.json",
            "apps/core/security/contract_data/pii-policy.json",  # #2567
            "config/api-schemas/gateway.openapi.yaml",  # #2567
            "public-mirror/examples/gateway_client.py",  # #2567
        ):
            assert run_guards._matches([path], watch)
    finally:
        sys.path.pop(0)
