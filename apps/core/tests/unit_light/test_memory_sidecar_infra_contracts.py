"""Memory sidecar deploy-plane artifact contracts (#1441).

বাংলা: infrastructure/mcp-control-plane-এর স্থানীয় আর্টিফ্যাক্ট
(``mcp_config.local.json``, ``render.yaml``) deploy-plane ফাইল — গিট-ট্রিতে
সবসময় নেই। এই suite-টি ``core/tests/conftest.py``-এর collection-gate দ্বারা
গেট করা: আর্টিফ্যাক্ট থাকলে স্বাভাবিকভাবেই collect+run হয়, না থাকলে collect-ই
হয় না (সৎ অনুপস্থিতি — নতুন skip-marker constitution test_guard-ব্লকড)।

The documented launch path for ``backend/memory/mcp_server.py`` broke twice:

* ``infrastructure/mcp-control-plane/mcp_config.local.json`` pointed at
  ``uv run --directory backend``, but the backend ``pyproject.toml`` declares
  dependencies only in the Poetry ``[tool.poetry.dependencies]`` table
  (``package-mode = false``). uv reads the PEP 621 ``[project]`` table —
  which does not exist — so it resolved an *empty* environment, silently
  "succeeded", and ``import mcp`` exploded with ModuleNotFoundError.
* The Render build installed uv via buildCommand, but Render does not
  persist build-phase installs to the runtime service → ``spawn uv ENOENT``
  (verified live on the tower via ``memory_status``).

These guards pin the repaired contracts so neither path can silently
regress:

1. the local example config must launch the sidecar through Poetry — the
   canonical backend dependency manager, which already declares ``mcp``;
2. the Render buildCommand must provision the persisted ``backend/.venv``
   that the tower's ``MemorySubAdapter`` prefers at spawn time.
"""

import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
MCP_CONFIG = REPO_ROOT / "infrastructure" / "mcp-control-plane" / "mcp_config.local.json"
RENDER_YAML = REPO_ROOT / "infrastructure" / "mcp-control-plane" / "render.yaml"

# Launch contract fixed by #1441: poetry -C backend run python memory/mcp_server.py
_EXPECTED_LAUNCH = ["-C", "backend", "run", "python", "memory/mcp_server.py"]


def _memory_sidecar_entry() -> dict:
    config = json.loads(MCP_CONFIG.read_text(encoding="utf-8"))
    servers = config.get("mcpServers") or {}
    entry = servers.get("supremeai-memory")
    assert entry, "mcp_config.local.json must keep the 'supremeai-memory' sidecar entry"
    return entry


def test_memory_sidecar_launches_via_poetry():
    """The documented local launch must resolve the real Poetry env (#1441)."""
    entry = _memory_sidecar_entry()
    assert entry.get("command") == "poetry", entry
    args = [str(a) for a in entry.get("args") or []]
    assert args == _EXPECTED_LAUNCH, args


def test_memory_sidecar_never_launches_via_bare_uv():
    """Regression pin: uv resolves an EMPTY env for backend (no [project] table)."""
    entry = _memory_sidecar_entry()
    assert entry.get("command") != "uv", entry
    joined = " ".join(str(a) for a in entry.get("args") or [])
    assert "--directory" not in joined, joined


def test_render_build_provisions_persisted_backend_venv():
    """Render must bake backend/.venv at build time — the runtime has no uv."""
    text = RENDER_YAML.read_text(encoding="utf-8")
    assert "uv venv ../../backend/.venv" in text
    assert 'uv pip install --python ../../backend/.venv/bin/python "mcp' in text


def test_example_config_keeps_registered_servers():
    """The example config keeps every registered server entry present."""
    config = json.loads(MCP_CONFIG.read_text(encoding="utf-8"))
    for sidecar_key in ("supremeai-control-tower", "supremeai-memory"):
        assert sidecar_key in (config.get("mcpServers") or {}), sidecar_key
