"""Phase 6: MCP Tower-এর Render/runtime wiring ও security gates-এর executable contract।

# বাংলা মন্তব্য: Phase 1 mapping proposal, তাই Tower-কে services/-এ সরানো হয়নি।
# এই টেস্ট rootDir, relative bootstrap, REPO_ROOT depth, Chrome path ও security
# suites-কে pin করে — ভবিষ্যৎ move-এ ঠিক এই contract-গুলো ভাঙা যাবে না।
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
SERVICES = {
    service["name"]: service
    for service in yaml.safe_load((ROOT / "render.yaml").read_text())["services"]
}
# Phase-2 (batch 2): সার্ভিসের নাম blue-green-এ বদলায় (`supremeai-mcp-blue`/`-green`),
# তাই নাম ধরে নয়, render.yaml-এর MCP Tower রুট (rootDir) ধরে খুঁজি। একটাই থাকতে হবে।
_TOWER_ROOT = "infra/mcp-control-plane"
_TOWER_CANDIDATES = [s for s in SERVICES.values() if s.get("rootDir") == _TOWER_ROOT]
assert len(_TOWER_CANDIDATES) == 1, [s["name"] for s in _TOWER_CANDIDATES]
TOWER = _TOWER_CANDIDATES[0]
ROOT_DIR = Path(TOWER["rootDir"])
TOWER_DIR = ROOT / ROOT_DIR
PACKAGE = json.loads((TOWER_DIR / "package.json").read_text())


def _flat(command: str) -> str:
    return re.sub(r"\s+", " ", command).strip()


def test_render_pins_node_runtime_and_rootdir():
    assert TOWER["env"] == "node"
    assert TOWER["rootDir"] == "infra/mcp-control-plane"
    assert TOWER["autoDeploy"] is False
    assert TOWER["healthCheckPath"] == "/health"
    assert TOWER_DIR.is_dir()
    env = {item["key"]: item.get("value") for item in TOWER["envVars"]}
    assert env["NODE_ENV"] == "production"
    assert env["MCP_CLIENT_REGISTRY_BACKEND"] == "supabase"


def test_build_command_uses_real_repo_artifacts():
    command = _flat(TOWER["buildCommand"])
    assert "npm ci" in command
    assert "npm run build" in command
    for relative in (
        "../../docs/generated/architecture_gap_map.json",
        "../../ops/ops/architecture_gap_baseline.json",
    ):
        assert relative in command
        assert (TOWER_DIR / relative).resolve().is_file(), relative
    # Graph is GENERATED at build time via the deterministic stdlib
    # graph_refresh (2026-12-27 audit follow-up) — a committed copy would
    # go stale between deploys. The generated ../../graph.json is then
    # copied into the service dir: real repo artifact, never fabricated.
    assert "python3 ../../ops/ci/graph_refresh.py" in command
    assert "cp ../../graph.json ./graph.json" in command
    assert (TOWER_DIR / "../../ops/ci/graph_refresh.py").resolve().is_file()


def test_start_command_uses_repo_bootstrap_and_package_start():
    command = _flat(TOWER["startCommand"])
    assert "../../ops/runtime/infisical_bootstrap.py" in command
    assert (TOWER_DIR / "../../ops/runtime/infisical_bootstrap.py").resolve().is_file()
    assert "npm run start" in command
    assert "else npm run start" in command
    assert PACKAGE["scripts"]["start"] == "node dist/index.js"
    assert PACKAGE["main"] == "dist/index.js"
    tsconfig = json.loads((TOWER_DIR / "tsconfig.json").read_text())
    assert tsconfig["compilerOptions"]["outDir"] == "dist"


def test_repo_root_depth_matches_tower_source_resolution():
    assert len(ROOT_DIR.parts) == 2
    source_root = (TOWER_DIR / "src/tools").resolve()
    # src/tools থেকে "../../../.." == repo root
    assert source_root.parents[3] == ROOT
    source = (TOWER_DIR / "src/tools/architecture.tools.ts").read_text()
    assert 'path.resolve(__dirname, "../../../..")' in source


def test_devtools_chrome_path_tracks_rootdir():
    env = {item["key"]: item.get("value") for item in TOWER["envVars"]}
    expected = f"/opt/render/project/src/{TOWER['rootDir']}/.devtools-browser/chrome"
    assert env["DEVTOOLS_CHROME_PATH"] == expected


def test_security_suites_and_fail_closed_guards_exist():
    scripts = PACKAGE["scripts"]
    for suite in (
        "test:phase0-manifest-security",
        "test:simple-name-auth",
        "test:tool-policy",
        "test:mcp-mutation-rate-limit",
        "test:entry-governance",
    ):
        assert suite in scripts, suite
    assert (TOWER_DIR / "src/lib/env.ts").is_file()
    assert (TOWER_DIR / "src/http_server.ts").is_file()
    assert (TOWER_DIR / "Dockerfile").is_file()
