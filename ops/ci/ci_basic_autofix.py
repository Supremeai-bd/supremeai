#!/usr/bin/env python3
"""Deterministic, fail-closed CI auto-fix building block (issue #2278).

Only allowlisted fix actions run. Protected paths are never modified.
Default is dry-run.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess  # nosec B404 - static list-argv tool invocation, shell=False
import sys
from dataclasses import dataclass
from pathlib import Path

# বাংলা: পরম পথে git (shutil.which) — PATH-হাইজ্যাক ও B607 দুটোই বন্ধ; না মিললে নাম-ফলব্যাক।
_GIT = shutil.which("git") or "git"

try:
    import _repo_bootstrap
except ModuleNotFoundError:  # package-import lane
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import _repo_bootstrap  # noqa: F401


PROTECTED_PREFIXES = (
    ".github/workflows/",
    # বাংলা মন্তব্য (#2631): মৃত "core/secrets/" এন্ট্রি সরানো হয়েছে — লাইভ ট্রিতে কোনো secrets/ ডিরেক্টরি নেই (only-shrink)।
    "ops/ci/tiny_brain_pr_guard.py",
    "ops/ci/base_refresh_reuse.py",
    "config/service_registry.yaml",
    "render.yaml",
)

ALLOWLIST = {
    "module_layout_guard": {
        "check_cmd": [sys.executable, "ops/ci/module_layout_guard.py", "--check"],
        "cmd": [sys.executable, "ops/ci/module_layout_guard.py", "--update"],
        "allowed_paths": ("config/ci/module_layout_baseline.json", "docs/architecture/MODULE_MAP.md"),
        "reason": "stale module layout baseline/map",
    },
    "architecture_gap_guardian": {
        "check_cmd": [sys.executable, "ops/ci/architecture_gap_guardian.py", "--check", "--check-artifacts"],
        "cmd": [sys.executable, "ops/ci/architecture_gap_guardian.py", "--write"],
        "allowed_paths": (
            "docs/generated/architecture_gap_map.json",
            "docs/generated/architecture_gap_map.mmd",
            "README.md",
        ),
        "reason": "stale architecture gap map",
    },
    # বাংলা মন্তব্য: নিচের সবগুলো deterministic SSOT generator — কোনো ratchet বা
    # security baseline নয়। drift হলে fail না করে auto-regenerate করা নিরাপদ।
    "generate_env_example": {
        "check_cmd": [sys.executable, "ops/ci/generate_env_example.py", "--check"],
        "cmd": [sys.executable, "ops/ci/generate_env_example.py"],
        "allowed_paths": (".env.example",),
        "reason": "stale .env.example (CONFIG_SPECS SSOT)",
    },
    "generate_agents_md": {
        "check_cmd": [sys.executable, "ops/ci/generate_agents_md.py", "--check"],
        "cmd": [sys.executable, "ops/ci/generate_agents_md.py"],
        "allowed_paths": ("AGENTS.md", "apps/core/AGENTS.md"),
        "reason": "stale AGENTS.md (rules.yml SSOT)",
    },
    "generate_label_policy": {
        "check_cmd": [sys.executable, "ops/ci/generate_label_policy.py", "--check"],
        "cmd": [sys.executable, "ops/ci/generate_label_policy.py"],
        "allowed_paths": (
            "infra/mcp-control-plane/sidecars/issue_label_policy.json",
            "docs/generated/LABEL_POLICY.md",
        ),
        "reason": "stale label policy artifacts (config/labels.yml SSOT)",
    },
    "generate_mcp_policy": {
        "check_cmd": [sys.executable, "ops/ci/generate_mcp_policy.py", "--check"],
        "cmd": [sys.executable, "ops/ci/generate_mcp_policy.py"],
        "allowed_paths": (
            "infra/mcp-control-plane/src/policy/policy.schema.generated.ts",
            "apps/core/mcp_runtime/mcp_policy_schema_generated.py",
        ),
        "reason": "stale MCP policy generated snapshots",
    },
    "openapi_spec_parity": {
        "check_cmd": [sys.executable, "ops/ci/openapi_spec_parity_guard.py", "--check"],
        "cmd": [sys.executable, "ops/ci/openapi_spec_parity_guard.py", "--write"],
        "allowed_paths": ("apps/core/openapi.json", "apps/gateway/openapi.json"),
        "reason": "stale committed OpenAPI spec",
    },
    "hoppscotch_parity": {
        "check_cmd": [sys.executable, "ops/ci/hoppscotch_parity_guard.py", "--check"],
        "cmd": [sys.executable, "ops/ci/hoppscotch_parity_guard.py", "--write"],
        "allowed_paths": (
            "config/api-schemas/hoppscotch/gateway.openapi.json",
            "config/api-schemas/hoppscotch/supremeai_gateway_collection.json",
        ),
        "reason": "stale Hoppscotch parity export",
    },
    "sync_deployment_config": {
        "check_cmd": [sys.executable, "ops/ci/sync_deployment_config.py", "--check"],
        "cmd": [sys.executable, "ops/ci/sync_deployment_config.py", "--write"],
        "allowed_paths": ("api-schemas/generated/public_endpoints.json",),
        "reason": "stale derived deployment endpoints (service_registry.yaml SSOT)",
    },
    "secret_graph_regen": {
        "check_cmd": [sys.executable, "ops/ci/secret_graph_regen.py", "--check"],
        "cmd": [sys.executable, "ops/ci/secret_graph_regen.py", "--regen"],
        "allowed_paths": (
            "scratchpad/secret_graph_nodes.json",
            "scratchpad/secret_graph_edges.json",
        ),
        "reason": "stale secret graph artifacts",
    },
    # P0 autofix expansion (2026-12-28): script index — generator --check এখনই main-এ
    # stale ধরা পড়েছে; নতুন script যোগ হলে index regen + commit-back হবে।
    "script_index_regen": {
        "check_cmd": [sys.executable, "ops/ops/generate_script_index.py", "--check"],
        "cmd": [sys.executable, "ops/ops/generate_script_index.py"],
        "allowed_paths": ("ops/ops/_INDEX.md",),
        "reason": "stale script index (derived ops inventory)",
    },
    # বাংলা মন্তব্য (2026-12-29): নতুন ops/ci টুল বা সারফেস যোগ হলে জেনারেটেড
    # ক্যাটালগ/ম্যানিফেস্ট/এনভ-রেজিস্ট্রি স্টেল হয়ে PR না আটকে অটো-রিজেনারেট হবে।
    "generate_agent_catalog": {
        "check_cmd": [sys.executable, "ops/ci/generate_agent_catalog.py", "--check"],
        "cmd": [sys.executable, "ops/ci/generate_agent_catalog.py", "--write"],
        "allowed_paths": (
            "docs/generated/agent_catalog.json",
            "docs/generated/agent_catalog.md",
        ),
        "reason": "stale agent catalog (ops/ci + Tower + manual_tools SSOT)",
    },
    "repo_surface_manifest": {
        "check_cmd": [sys.executable, "ops/ci/repo_surface_manifest.py", "--check"],
        "cmd": [sys.executable, "ops/ci/repo_surface_manifest.py", "--write"],
        "allowed_paths": ("docs/generated/repo_surface_manifest.json",),
        "reason": "stale repo surface manifest (derived surface snapshot)",
    },
    "build_secret_registry": {
        "check_cmd": [sys.executable, "ops/ci/build_secret_registry.py", "--check"],
        "cmd": [sys.executable, "ops/ci/build_secret_registry.py"],
        "allowed_paths": ("ops/ci/env_registry.json",),
        "reason": "stale env/secret registry (derived from audit SSOT)",
    },
}


@dataclass(frozen=True)
class FixResult:
    action: str
    applied: bool
    changed_files: list[str]
    reason: str

    def as_dict(self) -> dict:
        return {"action": self.action, "applied": self.applied, "changed_files": self.changed_files, "reason": self.reason}


def _git_changed(root: Path) -> list[str]:
    r = subprocess.run(  # nosec B603 - static list-argv git read, shell=False
        [_GIT, "status", "--porcelain"], cwd=root, capture_output=True, text=True, check=False
    )
    out = []
    for line in r.stdout.splitlines():
        line = line.rstrip()
        if not line:
            continue
        # format: XY path or XY orig -> path
        path = line[3:] if len(line) > 3 else ""
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        out.append(path.strip())
    return sorted(p for p in out if p)


def _is_protected(path: str) -> bool:
    return any(path == p or path.startswith(p) for p in PROTECTED_PREFIXES)


def run_action(action: str, *, root: Path, apply: bool = False) -> FixResult:
    spec = ALLOWLIST.get(action)
    if not spec:
        return FixResult(action=action, applied=False, changed_files=[], reason="not_allowlisted")
    before = set(_git_changed(root))
    if not apply:
        return FixResult(action=action, applied=False, changed_files=[], reason="dry_run")
    proc = subprocess.run(  # nosec B603 - allowlisted static argv from ALLOWLIST, shell=False
        spec["cmd"], cwd=root, capture_output=True, text=True, check=False
    )
    if proc.returncode != 0:
        msg = (proc.stdout + "\n" + proc.stderr)[-500:]
        return FixResult(action=action, applied=False, changed_files=[], reason=f"command_failed:{proc.returncode}:{msg.strip()}")
    after = set(_git_changed(root))
    changed = sorted(after - before)
    bad = [p for p in changed if _is_protected(p) or p not in spec["allowed_paths"]]
    if bad:
        # Fail closed: revert unexpected changes.
        subprocess.run(  # nosec B603 - static list-argv git revert of rejected paths, shell=False
            [_GIT, "checkout", "--", *bad], cwd=root, capture_output=True, text=True, check=False
        )
        return FixResult(action=action, applied=False, changed_files=changed, reason=f"protected_or_unexpected_changes:{bad}")
    return FixResult(action=action, applied=True, changed_files=changed, reason=spec["reason"])


def run_all_stale(*, root: Path, apply: bool = False) -> list[FixResult]:
    """Run every allowlisted generator whose --check currently fails."""
    results: list[FixResult] = []
    for action, spec in ALLOWLIST.items():
        check_cmd = spec.get("check_cmd")
        if not check_cmd:
            continue
        chk = subprocess.run(  # nosec B603 - allowlisted static argv, shell=False
            check_cmd, cwd=root, capture_output=True, text=True, check=False
        )
        if chk.returncode == 0:
            continue
        results.append(run_action(action, root=root, apply=apply))
    return results


def _write_step_summary(results: list[FixResult]) -> None:
    """Append a concise autofix summary table to GITHUB_STEP_SUMMARY when present."""
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    if not summary_path:
        return
    lines = ["### CI Basic Autofix Summary", "", "| Action | Applied | Changed | Reason |", "|---|:---:|---|---|"]
    for r in results:
        lines.append(f"| `{r.action}` | {'yes' if r.applied else 'no'} | {len(r.changed_files)} | {r.reason[:120]} |")
    if not results:
        lines.append("| _(none)_ | - | 0 | all allowlisted generators up to date |")
    with Path(summary_path).open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--action", required=True, choices=["all", *sorted(ALLOWLIST.keys())])
    p.add_argument("--root", default=".")
    p.add_argument("--apply", action="store_true", help="Actually apply the fix (default dry-run)")
    args = p.parse_args(argv)
    if args.action == "all":
        results = run_all_stale(root=Path(args.root), apply=args.apply)
        _write_step_summary(results)
        print(json.dumps([r.as_dict() for r in results], ensure_ascii=False))
        return 0 if all(r.applied or (not args.apply and r.reason == "dry_run") for r in results) else 1
    res = run_action(args.action, root=Path(args.root), apply=args.apply)
    _write_step_summary([res])
    print(json.dumps(res.as_dict(), ensure_ascii=False))
    return 0 if (res.applied or not args.apply and res.reason == "dry_run") else 1


if __name__ == "__main__":
    raise SystemExit(main())
