"""Manual-tools registry contract (dead-code audit batch 11, #892).

``docs/runbooks/manual_tools.yml`` is an entrypoint source for
``architecture_gap_guardian`` — anything listed there stops being reported as
unreachable. That makes it a potential hiding place for dead code, so every
entry must stay a real, documented, runnable tool:

* path exists, is a ``.py`` file, appears once;
* purpose / when / command / category are non-empty and ``command`` runs that path;
* ``help_safe: true`` only where the source actually handles ``--help``;
* the guardian reads the registry and only its ``path:`` keys create edges.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / "docs" / "runbooks" / "manual_tools.yml"
REQUIRED = ("path", "category", "purpose", "when", "command", "help_safe")
CATEGORIES = {
    "browser-session", "dev-setup", "agent", "audit", "backup", "bridge",
    "release", "db", "codemod", "knowledge", "ops", "security",
}


def _tools() -> list[dict]:
    data = yaml.safe_load(REGISTRY.read_text(encoding="utf-8"))
    tools = data.get("tools")
    assert isinstance(tools, list) and tools, "registry must list tools"
    return tools


def _guardian():
    path = ROOT / "scripts" / "ci" / "architecture_gap_guardian.py"
    spec = importlib.util.spec_from_file_location("_agg_manual_tools", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_every_entry_is_complete_and_points_at_a_real_tool():
    seen: set[str] = set()
    problems: list[str] = []
    for i, tool in enumerate(_tools()):
        missing = [k for k in REQUIRED if tool.get(k) in (None, "")]
        if missing:
            problems.append(f"entry {i}: missing {missing}")
            continue
        rel = tool["path"]
        if rel in seen:
            problems.append(f"{rel}: duplicate entry")
        seen.add(rel)
        if not rel.endswith(".py") or not (ROOT / rel).is_file():
            problems.append(f"{rel}: not an existing .py file")
        if rel not in str(tool["command"]):
            problems.append(f"{rel}: command does not run this path")
        if tool["category"] not in CATEGORIES:
            problems.append(f"{rel}: unknown category {tool['category']!r}")
        if not isinstance(tool["help_safe"], bool):
            problems.append(f"{rel}: help_safe must be true/false")
    assert not problems, "\n".join(problems)


def test_help_safe_claims_match_source():
    """help_safe: true promises `--help` prints usage instead of doing work."""
    wrong = []
    for tool in _tools():
        if tool.get("help_safe") is not True:
            continue
        src = (ROOT / tool["path"]).read_text(encoding="utf-8", errors="ignore")
        if not re.search(r"argparse|--help|\"-h\"", src):
            wrong.append(tool["path"])
    assert not wrong, f"help_safe: true but no --help handling: {wrong}"


def test_guardian_reads_registry_path_keys_only():
    agg = _guardian()
    assert agg.MANUAL_TOOLS_REGISTRY in agg._PROTOCOL_DISPATCHERS
    sample = (
        "  - path: scripts/x/tool.py\n"
        "    purpose: wraps scripts/other/dead.py\n"
        "    command: python scripts/x/tool.py --help\n"
    )
    assert agg._MANUAL_TOOL_PATH_RE.findall(sample) == ["scripts/x/tool.py"]


def test_registered_tools_are_reachable_in_generated_map():
    import json

    data = json.loads(
        (ROOT / "docs" / "generated" / "architecture_gap_map.json").read_text(encoding="utf-8")
    )
    unreachable = set(data["unreachable_modules"])
    stale = [t["path"] for t in _tools() if t["path"][:-3].replace("/", ".") in unreachable]
    assert not stale, f"registered but still unreachable (regenerate the map?): {stale}"
