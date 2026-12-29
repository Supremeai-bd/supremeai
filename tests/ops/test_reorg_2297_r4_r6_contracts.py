"""Contract checks for #2297 R4 (alias callers), R5 (runtime paths), and R6 (DEC-1 boundary)."""
# বাংলা মন্তব্য (#2297 R4–R6): সব sys.modules alias-এ ০টি production caller,
# R5 HOLD-এ থাকা 4-runtime deployment পাথের অখণ্ডতা, এবং R6 DEC-1 boundary যাচাই।
from __future__ import annotations

import ast
import json
from pathlib import Path

import yaml

from ops.ci import boundary_sanitization_guard as bsg

REPO_ROOT = Path(__file__).resolve().parents[2]
R1_JSON = REPO_ROOT / "config/ci/reorg_2297_r1_reconciliation.json"
PROD_ROOTS = ("core", "browser", "gateway", "infrastructure", "scripts", "tooling")


def _iter_prod_py_files() -> list[Path]:
    files: list[Path] = []
    for root_name in PROD_ROOTS:
        root = REPO_ROOT / root_name
        if not root.is_dir():
            continue
        for path in root.rglob("*.py"):
            parts = path.relative_to(REPO_ROOT).parts
            if "tests" in parts or "__pycache__" in parts or "node_modules" in parts:
                continue
            files.append(path)
    return files


def test_r4_sys_modules_aliases_have_zero_production_importers():
    data = json.loads(R1_JSON.read_text(encoding="utf-8"))
    alias_rows = [
        row
        for row in data["already_relocated_map"]
        if row["kind"] == "sys_modules_alias" and not row.get("legacy_removed")
    ]
    alias_stems = {Path(row["legacy"]).stem for row in alias_rows}
    # বাংলা: ratchet — ৫টি alias (apps/core/mcp_*.py → mcp_runtime/) ইতিমধ্যে
    # legacy_removed হয়েছে, তাই পুরনো `>= 51` floor নীরবে লাল হয়ে ছিল। Floor এখন
    # SSOT-নির্ধারিত active rows-এর সমান — কোনো ভুলভাবে map খালি হলে ধরা পড়বে,
    # আর বৈধ shrink-এ (legacy_removed) টেস্ট নিজে থেকেই align হয়।
    assert len(alias_rows) >= 46
    assert len(alias_stems) == len(alias_rows), "duplicate legacy stems in reconciliation map"
    offenders: list[str] = []
    for path in _iter_prod_py_files():
        rel = path.relative_to(REPO_ROOT).as_posix()
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"), filename=rel)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                parts = node.module.split(".")
                if len(parts) == 2 and parts[0] == "core" and parts[1] in alias_stems:
                    offenders.append(f"{rel}:{node.lineno} -> from {node.module}")
                elif node.module == "core":
                    for alias in node.names:
                        if alias.name in alias_stems:
                            offenders.append(f"{rel}:{node.lineno} -> from core import {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.level >= 2 and node.module in alias_stems:
                # Relative import resolving to `core.<alias_stem>` from a nested package
                pkg_parts = list(path.relative_to(REPO_ROOT).parent.parts)
                target_idx = len(pkg_parts) - (node.level - 1)
                if target_idx == 1 and pkg_parts[0] == "core":
                    offenders.append(f"{rel}:{node.lineno} -> relative {node.module}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    parts = alias.name.split(".")
                    if len(parts) == 2 and parts[0] == "core" and parts[1] in alias_stems:
                        offenders.append(f"{rel}:{node.lineno} -> import {alias.name}")
    assert not offenders, "Legacy sys.modules alias still imported in prod:\n" + "\n".join(offenders)


def test_r5_core_and_mcp_tower_runtime_paths_resolve_while_services_on_hold():
    # বাংলা মন্তব্য (DEC-5 HOLD): services/ তৈরি করা হয়নি; বর্তমান 4-runtime পাথ সচল থাকতে হবে।
    assert not (REPO_ROOT / "services").exists()
    core_df = (REPO_ROOT / "apps/core/Dockerfile").read_text(encoding="utf-8")
    assert "COPY requirements.lock ./" in core_df
    assert (REPO_ROOT / "apps/core/requirements.lock").is_file()
    assert (REPO_ROOT / "apps/core/main.py").is_file()
    assert 'CMD ["python", "main.py"]' in core_df

    services = {
        svc["name"]: svc
        for svc in yaml.safe_load((REPO_ROOT / "render.yaml").read_text(encoding="utf-8"))["services"]
    }
    # বাংলা: render.yaml-এ টাওয়ার সার্ভিসের বর্তমান নাম `supremeai-mcp-blue`
    # (পুরনো `supremeai-mcp-tower-live` নামটি আর নেই — টেস্ট স্টেল হয়ে লাল হচ্ছিল)।
    tower = services["supremeai-mcp-blue"]
    root_dir = REPO_ROOT / tower["rootDir"]
    assert root_dir.is_dir()
    assert (root_dir / "package.json").is_file()
    assert "../../ops/runtime/infisical_bootstrap.py" in tower["startCommand"]
    assert (root_dir / "../../ops/runtime/infisical_bootstrap.py").resolve().is_file()


def test_r6_dec1_approved_subtrees_and_tooling_pass_boundary_scan():
    for sub in ("deployment", "errors", "health", "knowledge", "mcp_runtime", "policy", "routing"):
        assert sub in bsg.APPROVED_SUBTREES["core"], sub
        for path in (REPO_ROOT / "core" / sub).rglob("*"):
            if path.is_file() and "__pycache__" not in path.parts:
                rel = path.relative_to(REPO_ROOT).as_posix()
                assert bsg.scan_file(REPO_ROOT, rel) == [], rel

    assert "tooling" in bsg.APPROVED_TOP_LEVEL_DIRS
    for path in (REPO_ROOT / "tooling").rglob("*"):
        if path.is_file() and "__pycache__" not in path.parts:
            rel = path.relative_to(REPO_ROOT).as_posix()
            assert bsg.scan_file(REPO_ROOT, rel) == [], rel
