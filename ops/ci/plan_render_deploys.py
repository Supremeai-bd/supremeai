#!/usr/bin/env python3
"""Plan Render deploy and rollback matrices from the canonical service registry."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import sys
from fnmatch import fnmatchcase
from pathlib import Path

import yaml

REGISTRY = Path(__file__).resolve().parents[2] / "config" / "service_registry.yaml"
# Blueprint changes warrant checking all registered targets. CI logic and
# registry metadata alone are not runtime source changes.
# Topology SSOT files: any of these widens verification to all registered
# targets (system wiring atlas §5: render.yaml, config/service_registry.yaml,
# ops/ci/plan_render_deploys.py, apps/core/config/service_topology.yaml).
TOPOLOGY_FILES = {
    "render.yaml",
    "config/service_registry.yaml",
    "apps/core/config/service_topology.yaml",
    "ops/ci/plan_render_deploys.py",
}


def validate_build_contexts(services: dict) -> None:
    # বাংলা মন্তব্য (#1502): Docker context-এর বাইরের source এই image-এ ঢুকতে
    # পারে না। Blueprint ব্যতিক্রম; native node ও suspended runner Docker নয়।
    for name, spec in services.items():
        if not spec.get("dockerfile") or spec.get("runtime") == "node":
            continue
        context = spec.get("docker_context", "")
        if (not isinstance(context, str) or not context or context.startswith("/")
                or ".." in context.split("/") or any(c in context for c in "*?[]")):
            raise ValueError(f"{name}: invalid or missing docker_context")
        context = context.removeprefix("./").rstrip("/") or "."
        patterns = spec.get("watch_paths")
        if not isinstance(patterns, list) or not patterns:
            raise ValueError(f"{name}: watch_paths must be a nonempty list")
        for pattern in patterns:
            if (not isinstance(pattern, str) or pattern.startswith("/") or ".." in pattern.split("/")
                    or (context != "." and pattern != "render.yaml" and not pattern.startswith(context + "/"))):
                raise ValueError(f"{name}: watch_paths outside docker_context: {pattern!r}")


def render_services() -> dict:
    services = yaml.safe_load(REGISTRY.read_text(encoding="utf-8"))["services"]
    targets = {name: spec for name, spec in services.items() if spec["platform"] == "render"}
    validate_build_contexts(targets)
    return targets


def changed_files(base: str, head: str) -> list[str]:
    if not base or set(base) == {"0"}:
        base = subprocess.check_output(["git", "rev-parse", f"{head}^"], text=True).strip()  # nosec B607 B603 - argv resolved from repo layout/env-owned config, not raw user input  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation
    return subprocess.check_output(["git", "diff", "--name-only", base, head], text=True).splitlines()  # nosec B607 B603 - argv resolved from repo layout/env-owned config, not raw user input  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation


def resolve_service_id(spec: dict) -> str:
    for name in (spec["canonical_service_id_env"], *spec.get("service_id_aliases", ())):
        if value := os.environ.get(name, "").strip():
            return value
    return ""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="")
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--targets", default="", help="Comma-separated targets or 'all'")
    parser.add_argument("--require-configured", action="store_true", help="Fail on missing targets (rollback)")
    parser.add_argument("--skip-blue-green-pairs", action="store_true", help="Skip services managed by Blue-Green rollout")
    parser.add_argument("--output", default="")
    args = parser.parse_args()
    files = [] if args.force else changed_files(args.base, args.head)
    targets = {t.strip().lower() for t in args.targets.split(",") if t.strip()}
    services = render_services()
    configured_ids = {name: resolve_service_id(spec) for name, spec in services.items()}
    all_targets = not targets or bool(targets & {"all", "render-all"})
    if args.require_configured and not (targets and targets <= services.keys()):
        parser.error("strict planning requires explicit, known Render targets")

    selected: list[dict[str, str]] = []
    unregistered: list[str] = []
    for service, spec in services.items():
        # The suspended CI runner is not a production runtime. No builds for
        # it unless explicitly selected in a forced dispatch.
        if service == "ci-runner" and not (args.force and service in targets):
            continue
        # বাংলা মন্তব্য (P0-3): blue_green_managed স্লট (যেমন mcp_backup) সাধারণ
        # deploy matrix-এ ডুপ্লিকেট হবে না; কেবল explicit --force --targets-এ চলবে।
        if spec.get("blue_green_managed") and not (args.force and service in targets):
            continue
        if args.skip_blue_green_pairs and service in {"api_blue", "api_green", "worker_blue", "worker_green", "mcp_blue", "mcp_green"}:
            continue
        if not all_targets and service not in targets:
            continue
        if not (args.force or TOPOLOGY_FILES.intersection(files) or any(
            any(fnmatchcase(path, pattern) for pattern in spec["watch_paths"])
            and not any(fnmatchcase(path, pattern) for pattern in spec.get("exclude_paths", ()))
            for path in files
        )):
            continue
        service_id = configured_ids[service]
        id_env = spec["canonical_service_id_env"]
        if not re.fullmatch(r"srv-[a-z0-9]+", service_id):
            unregistered.append(f"{service}:{id_env}")
            print(f"::warning::{service}: missing or invalid {id_env}; UNREGISTERED", file=sys.stderr)
            continue
        api_key_env = spec["canonical_api_key_env"]
        display_names = {
            "api_blue": "api-blue",
            "api_green": "api-green",
            "worker_blue": "worker-blue",
            "worker_green": "worker-green",
            "mcp_blue": "mcp-blue",
            "mcp_green": "mcp-green",
            "browser": "browser (Dedicated)",
            "brain": "brain (Reserve)",
        }
        selected.append({
            "service": service,
            "display_name": display_names.get(service, service),
            "service_id": service_id,
            "api_key_env": api_key_env,
            "api_key_alias_env": next(iter(spec.get("api_key_aliases", ())), api_key_env),
            "health_path": spec.get("liveness_path") or spec.get("health_path", ""),
        })

    # Check inactive roles as well: e.g. the separate auxiliary CI runner is
    # never a valid MCP replacement even when only MCP is being deployed.
    for entry in selected:
        if any(name != entry["service"] and sid == entry["service_id"] for name, sid in configured_ids.items()):
            parser.error(f"{entry['service']} resolves to a service ID registered to another role")
    if args.require_configured and unregistered:
        parser.error("rollback targets are not configured: " + ", ".join(unregistered))

    matrix = {"include": selected}
    if output := args.output or os.environ.get("GITHUB_OUTPUT"):
        with Path(output).open("a", encoding="utf-8") as handle:
            handle.write(f"matrix={json.dumps(matrix, separators=(',', ':'))}\n")
            handle.write(f"has_services={'true' if selected else 'false'}\n")
            handle.write(f"unregistered={json.dumps(unregistered, separators=(',', ':'))}\n")
    # Keep environment-sourced IDs in the workflow output, not the run log.
    print(json.dumps({
        "changed_files": files,
        "selected_service_count": len(selected),
        "unregistered": unregistered,
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
