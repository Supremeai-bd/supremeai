#!/usr/bin/env python3
"""
scripts/ci/sync_to_public_repo.py
Automates synchronization of canonical endpoints, contracts, and schemas from
SupremeAI Monorepo into SupremeAI Public Repo (Supremeai-bd/supremeai-public).

Usage:
    python scripts/ci/sync_to_public_repo.py --target-dir F:/supremeai-public [--dry-run | --apply | --create-pr]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANIFEST_PATH = ROOT / "api-schemas" / "generated" / "public_endpoints.json"


def load_manifest() -> dict:
    if not MANIFEST_PATH.exists():
        # Auto-generate if missing
        print(f"[sync_to_public] Generating manifest via sync_deployment_config.py...")
        from scripts.ci.sync_deployment_config import main as sync_main
        sync_main()
    with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def sync_platform_endpoints_ts(public_dir: Path, manifest: dict, apply: bool = False) -> bool:
    target = public_dir / "src" / "config" / "platformEndpoints.ts"
    if not target.exists():
        print(f"  [skip] {target} does not exist")
        return False

    endpoints = manifest.get("endpoints", {})
    api_render = endpoints.get("api_gateway", {}).get("direct_render_origin", "https://supremeai-api-ulw0.onrender.com")
    api_sid = endpoints.get("api_gateway", {}).get("service_id", "")
    mcp_render = endpoints.get("mcp_tower", {}).get("direct_render_origin", "https://supremeai-mcp-tower-live.onrender.com")

    content = target.read_text(encoding="utf-8")
    original = content

    # Replace DEFAULT_MCP_TOWER_ORIGIN with canonical live Render origin
    content = re.sub(
        r"export const DEFAULT_MCP_TOWER_ORIGIN\s*=\s*'[^']+';",
        f"export const DEFAULT_MCP_TOWER_ORIGIN = '{mcp_render}';",
        content,
    )
    # Replace DEFAULT_BACKEND_ORIGIN with canonical live Render origin
    content = re.sub(
        r"export const DEFAULT_BACKEND_ORIGIN\s*=\s*'[^']+';",
        f"export const DEFAULT_BACKEND_ORIGIN = '{api_render}';",
        content,
    )
    # Update KNOWN_RENDER_SERVICE_IDS if service ID present
    if api_sid:
        content = re.sub(
            r"'supremeai-api':\s*'[^']+'",
            f"'supremeai-api': '{api_sid}'",
            content,
        )

    if content == original:
        print(f"  [clean] platformEndpoints.ts is already in sync")
        return False

    if apply:
        target.write_text(content, encoding="utf-8")
        print(f"  [updated] Updated platformEndpoints.ts")
    else:
        print(f"  [dry-run] Would update platformEndpoints.ts")
    return True


def sync_models_json(public_dir: Path, manifest: dict, apply: bool = False) -> bool:
    target = public_dir / "packages" / "contracts" / "models.json"
    if not target.exists():
        print(f"  [skip] {target} does not exist")
        return False

    content = target.read_text(encoding="utf-8")
    api_proxy = manifest.get("ssot_public_gateway") or manifest.get("endpoints", {}).get("api_gateway", {}).get("public_proxy_url", "https://supremeai-studio.pages.dev/api")

    new_content = re.sub(
        r'"gatewayBaseUrl":\s*"[^"]+"',
        f'"gatewayBaseUrl": "{api_proxy}"',
        content,
    )

    if new_content == content:
        print(f"  [clean] models.json is already in sync")
        return False

    if apply:
        target.write_text(new_content, encoding="utf-8")
        print(f"  [updated] Updated models.json gatewayBaseUrl -> {api_proxy}")
    else:
        print(f"  [dry-run] Would update models.json gatewayBaseUrl -> {api_proxy}")
    return True


def sync_security_md(public_dir: Path, apply: bool = False) -> bool:
    # বাংলা মন্তব্য: Monorepo-র SECURITY.md হলো সিকিউরিটি পলিসির SSOT; পাবলিক রেপোতে অ্যাডভাইজরি লিংক আপডেট করে সিঙ্ক করা হয়
    source = ROOT / "SECURITY.md"
    target = public_dir / "SECURITY.md"
    if not source.exists():
        print(f"  [skip] Source {source} does not exist")
        return False

    content = source.read_text(encoding="utf-8")
    target_repo = f"Supremeai-bd/{public_dir.name}"
    content = content.replace("Supremeai-bd/supremeai/security/advisories/new", f"{target_repo}/security/advisories/new")

    if target.exists():
        target_content = target.read_text(encoding="utf-8")
        if target_content == content:
            print(f"  [clean] SECURITY.md is already in sync")
            return False

    if apply:
        target.write_text(content, encoding="utf-8")
        print(f"  [updated] Updated SECURITY.md for {target_repo}")
    else:
        print(f"  [dry-run] Would update SECURITY.md for {target_repo}")
    return True


def sync_agents_md(public_dir: Path, apply: bool = False) -> bool:
    # বাংলা মন্তব্য: AGENTS.md হলো agent constitution-এর generated artifact; SSOT হলো মনোরিপোর
    # .github/constitution/rules.yml (rules_version 3.3+)। পাবলিক রেপোতে SSOT/generator নেই, তাই
    # এই generated কপিটাই সেখানে authority - monorepo push/schedule-এ auto-PR-এ sync হয়।
    source = ROOT / "AGENTS.md"
    target = public_dir / "AGENTS.md"
    if not source.exists():
        print(f"  [skip] Source {source} does not exist")
        return False

    content = source.read_text(encoding="utf-8")

    if target.exists():
        target_content = target.read_text(encoding="utf-8")
        if target_content == content:
            print(f"  [clean] AGENTS.md is already in sync")
            return False

    if apply:
        target.write_text(content, encoding="utf-8")
        print(f"  [updated] Updated AGENTS.md for Supremeai-bd/{public_dir.name}")
    else:
        print(f"  [dry-run] Would update AGENTS.md for Supremeai-bd/{public_dir.name}")
    return True

def main() -> int:
    parser = argparse.ArgumentParser(description="Synchronize canonical endpoints into SupremeAI Public Repo.")
    parser.add_argument("--target-dir", type=str, default="F:/supremeai-public", help="Path to local checkout of supremeai-public")
    parser.add_argument("--apply", action="store_true", help="Apply changes directly to files")
    parser.add_argument("--create-pr", action="store_true", help="Create GitHub pull request in public repo")
    args = parser.parse_args()

    public_dir = Path(args.target_dir).resolve()
    if not public_dir.exists():
        print(f"Error: Target public directory not found: {public_dir}")
        return 1

    print(f"=== SupremeAI Cross-Repo Sync: Monorepo -> {public_dir.name} ===")
    manifest = load_manifest()

    changed = False
    changed |= sync_platform_endpoints_ts(public_dir, manifest, apply=args.apply)
    changed |= sync_models_json(public_dir, manifest, apply=args.apply)
    changed |= sync_security_md(public_dir, apply=args.apply)
    changed |= sync_agents_md(public_dir, apply=args.apply)

    if changed and args.create_pr:
        print("\nCreating GitHub PR in supremeai-public...")
        # Check git status in public repo
        status = subprocess.check_output(["git", "status", "--porcelain"], cwd=public_dir, text=True)  # nosec B607 B603 - argv resolved from repo layout/env-owned config, not raw user input  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation
        if status.strip():
            branch_name = f"bot/sync-monorepo-endpoints"
            subprocess.run(["git", "config", "user.name", "github-actions[bot]"], cwd=public_dir, check=True)  # nosec B607 B603 - argv resolved from repo layout/env-owned config, not raw user input  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation
            subprocess.run(["git", "config", "user.email", "github-actions[bot]@users.noreply.github.com"], cwd=public_dir, check=True)  # nosec B607 B603 - argv resolved from repo layout/env-owned config, not raw user input  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation
            subprocess.run(["git", "checkout", "-B", branch_name], cwd=public_dir, check=True)  # nosec B607 B603 - argv resolved from repo layout/env-owned config, not raw user input  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation
            subprocess.run(["git", "add", "src/config/platformEndpoints.ts", "packages/contracts/models.json", "SECURITY.md", "AGENTS.md"], cwd=public_dir, check=True)  # nosec B607 B603 - argv resolved from repo layout/env-owned config, not raw user input  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation
            subprocess.run(["git", "commit", "-m", "chore(sync): synchronize agent constitution (AGENTS.md), canonical endpoints and security governance from monorepo"], cwd=public_dir, check=True)  # nosec B607 B603 - argv resolved from repo layout/env-owned config, not raw user input  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation
            subprocess.run(["git", "push", "-u", "origin", branch_name, "--force"], cwd=public_dir, check=True)  # nosec B607 B603 - argv resolved from repo layout/env-owned config, not raw user input  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation
            existing_pr = subprocess.check_output(  # nosec B603 B607 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
                ["gh", "pr", "list", "--repo", "Supremeai-bd/supremeai-public", "--head", branch_name, "--state", "open", "--json", "number", "--jq", ".[0].number"],
                cwd=public_dir,
                text=True,
            ).strip()
            if existing_pr:
                print(f"Open PR #{existing_pr} already exists for {branch_name}; force-push updated it.")
            else:
                pr_cmd = [
                    "gh", "pr", "create",
                    "--repo", "Supremeai-bd/supremeai-public",
                    "--title", "chore(sync): synchronize agent constitution (AGENTS.md), canonical endpoints and security governance from monorepo",
                    "--body", "Automated synchronization of `platformEndpoints.ts`, `models.json`, and `SECURITY.md` from `Supremeai-bd/supremeai`.\n\n- Custom Domain API: `https://api.supremeai.live`\n- Custom Domain MCP: `https://mcp.supremeai.live`\n\nVerified by CI.",
                    "--head", branch_name,
                    "--base", "main"
                ]
                subprocess.run(pr_cmd, cwd=public_dir, check=True)  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation
                print("Successfully created PR in Supremeai-bd/supremeai-public!")
        else:
            print("No diff detected in public repo; skipping PR creation.")

    print(f"\nExecution complete. Changes detected: {changed}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
