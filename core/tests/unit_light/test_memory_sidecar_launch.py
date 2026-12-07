"""Issue #1441 — memory sidecar launch-path root-repo contract.

বাংলা (M17 repair): backend/ লেআউট core/-তে renamed হয়েছে — poetry pyproject
এখন core/pyproject.toml। এই মডিউলে root-repo চুক্তি (``core/pyproject.toml``
ঘোষণা); deploy-plane আর্টিফ্যাক্ট-নির্ভর চুক্তিগুলো
(``mcp_config.local.json``, ``render.yaml``)
``test_memory_sidecar_infra_contracts.py``-তে — collection-gate সহ
(``core/tests/conftest.py``)।

These guards pin the repaired contract so it cannot silently regress:

``mcp`` must stay declared in the backend Poetry dependencies — the sidecar's
only hard third-party import is ``mcp`` (launch-path history: the local
example config once launched via ``uv``, which resolved an *empty* env and
``import mcp`` exploded with ModuleNotFoundError; see #1441).
"""

import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
# বাংলা (M17 repair): backend/ লেআউট core/-তে renamed হয়েছে — poetry
# pyproject এখন core/pyproject.toml (mcp ঘোষণা সহ)।
BACKEND_DIR = REPO_ROOT / "core"


def test_mcp_package_declared_in_backend_poetry_deps():
    """The sidecar's only hard third-party import is ``mcp`` — keep it declared."""
    data = tomllib.loads((BACKEND_DIR / "pyproject.toml").read_text(encoding="utf-8"))
    deps = data.get("tool", {}).get("poetry", {}).get("dependencies", {})
    assert "mcp" in deps, "mcp disappeared from [tool.poetry.dependencies]"
