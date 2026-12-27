# বাংলা মন্তব্য: Render service registry (config/service_registry.yaml) role/ID
# mapping যাচাই — SSOT-এর নিজের invariant গুলো (RENDER_*_SERVICE_ID naming,
# blue/green pair completeness, dockerfile/root_dir/watch_path existence,
# render.yaml-এর সাথে নামের সামঞ্জস্য) machine-checkable করে।
"""Render service registry role/ID mapping verification (P1).

Canonical registry: config/service_registry.yaml (SSOT). This guard checks
the registry's own invariants against the filesystem and render.yaml:

  1. render_name / deploy_key uniqueness across services.
  2. canonical_service_id_env matches RENDER_*_SERVICE_ID (registry invariant #1).
  3. dockerfile / docker_context / root_dir paths exist.
  4. watch_paths static prefixes exist (catches stale pre-reorg paths).
  5. health_path is an absolute path; production_url is https.
  6. Every blue_green_pair has exactly one blue and one green slot.
  7. Every service name in render.yaml exists in the registry.

Usage:
  python3 ops/ci/render_registry_check.py            # real check (exit 1 on violation)
  python3 ops/ci/render_registry_check.py --self-test
"""

from __future__ import annotations

import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REGISTRY_PATH = ROOT / "config" / "service_registry.yaml"
RENDER_YAML_PATH = ROOT / "render.yaml"

SERVICE_ID_ENV_RE = re.compile(r"^RENDER_[A-Z0-9_]+_SERVICE_ID$")


def _static_prefix(pattern: str) -> str:
    """Static (non-glob) leading path of a watch pattern."""
    parts = []
    for seg in pattern.split("/"):
        if "*" in seg or "?" in seg:
            break
        parts.append(seg)
    return "/".join(parts)


def evaluate(registry: dict, render_yaml_names: set[str], root: Path) -> list[str]:
    """Pure-ish evaluation: returns violation strings (empty = clean)."""
    violations: list[str] = []
    services = registry.get("services") or {}

    seen_names: dict[str, str] = {}
    seen_keys: dict[str, str] = {}
    seen_id_envs: dict[str, str] = {}
    pairs: dict[str, list[str]] = {}

    for key, svc in services.items():
        where = f"services.{key}"
        if not isinstance(svc, dict):
            violations.append(f"{where}: not a mapping")
            continue

        render_name = svc.get("render_name")
        if not render_name:
            violations.append(f"{where}: missing render_name")
        elif render_name in seen_names:
            violations.append(
                f"{where}: duplicate render_name {render_name!r} "
                f"(also in {seen_names[render_name]})"
            )
        else:
            seen_names[render_name] = key

        deploy_key = svc.get("deploy_key")
        if deploy_key is not None:
            if deploy_key in seen_keys:
                violations.append(
                    f"{where}: duplicate deploy_key {deploy_key!r} "
                    f"(also in {seen_keys[deploy_key]})"
                )
            else:
                seen_keys[deploy_key] = key

        # Invariant #1 from the registry header: canonical ID env naming.
        # (Only enforced where the field is declared — cloudflare/firebase
        # services legitimately have no Render service ID.)
        id_env = svc.get("canonical_service_id_env")
        if id_env is not None:
            if not SERVICE_ID_ENV_RE.match(str(id_env)):
                violations.append(
                    f"{where}: canonical_service_id_env {id_env!r} "
                    "violates RENDER_*_SERVICE_ID naming invariant"
                )
            elif id_env in seen_id_envs:
                violations.append(
                    f"{where}: canonical_service_id_env {id_env!r} shared with "
                    f"{seen_id_envs[id_env]} (IDs must be 1:1 with services)"
                )
            else:
                seen_id_envs[id_env] = key

        dockerfile = svc.get("dockerfile")
        if dockerfile and not (root / str(dockerfile)).is_file():
            violations.append(f"{where}: dockerfile missing on disk: {dockerfile}")
        for field in ("docker_context", "root_dir"):
            val = svc.get(field)
            if val and not (root / str(val)).is_dir():
                violations.append(f"{where}: {field} missing on disk: {val}")

        health = svc.get("health_path")
        if health is not None and not str(health).startswith("/"):
            violations.append(f"{where}: health_path must be absolute: {health!r}")

        url = svc.get("production_url")
        if url is not None and not str(url).startswith("https://"):
            violations.append(f"{where}: production_url must be https: {url!r}")

        # Retired/external surfaces (frontend, firebase) document paths that
        # live in other repos or only historically — their watch_paths are a
        # record, not a claim about this tree. Live services must be exact.
        status = svc.get("status")
        if not status or status == "live":
            for pattern in svc.get("watch_paths") or []:
                prefix = _static_prefix(str(pattern))
                if prefix and not (root / prefix).exists():
                    violations.append(
                        f"{where}: watch_path prefix does not exist: {pattern!r}"
                    )

        pair = svc.get("blue_green_pair")
        if pair:
            slot = svc.get("slot")
            if slot not in ("blue", "green"):
                violations.append(
                    f"{where}: blue_green_pair {pair!r} but slot={slot!r} "
                    "(expected 'blue' or 'green')"
                )
            else:
                pairs.setdefault(str(pair), []).append(slot)

    for pair, slots in sorted(pairs.items()):
        if sorted(slots) != ["blue", "green"]:
            violations.append(
                f"blue_green_pair {pair!r}: slots {sorted(slots)} "
                "(expected exactly one blue + one green)"
            )

    for name in sorted(render_yaml_names):
        if name not in seen_names:
            violations.append(
                f"render.yaml: service {name!r} has no entry in "
                "config/service_registry.yaml"
            )

    return violations


def _render_yaml_service_names(root: Path) -> set[str]:
    path = root / "render.yaml"
    if not path.is_file():
        return set()
    try:
        import yaml  # local import so --self-test stays dependency-light

        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:
        return set()
    names: set[str] = set()
    for svc in data.get("services") or []:
        if isinstance(svc, dict) and svc.get("name"):
            names.add(str(svc["name"]))
    return names


def check(root: Path = ROOT) -> list[str]:
    import yaml

    registry = yaml.safe_load(
        (root / "config" / "service_registry.yaml").read_text(encoding="utf-8")
    )
    return evaluate(registry or {}, _render_yaml_service_names(root), root)


def _self_test() -> int:
    ok = True

    def expect(label: str, violations: list[str], should_fail: bool) -> None:
        nonlocal ok
        failed = len(violations) > 0
        good = failed == should_fail
        ok = ok and good
        print(f"self-test {label}: {'OK' if good else 'FAIL'} "
              f"({len(violations)} violation(s))")
        if not good:
            for v in violations:
                print(f"  ! {v}")

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "apps" / "core").mkdir(parents=True)
        (root / "apps" / "core" / "Dockerfile").write_text("# fake\n")

        good_registry = {
            "services": {
                "worker_blue": {
                    "render_name": "supremeai-worker-blue",
                    "deploy_key": "worker_blue",
                    "blue_green_pair": "worker",
                    "slot": "blue",
                    "canonical_service_id_env": "RENDER_WORKER_SERVICE_ID",
                    "dockerfile": "apps/core/Dockerfile",
                    "docker_context": "apps/core",
                    "health_path": "/health",
                    "production_url": "https://example.onrender.com",
                    "watch_paths": ["apps/core/**", "render.yaml"],
                },
                "worker_green": {
                    "render_name": "supremeai-worker-green",
                    "deploy_key": "worker_green",
                    "blue_green_pair": "worker",
                    "slot": "green",
                    "canonical_service_id_env": "RENDER_SCRAPER_SERVICE_ID",
                    "health_path": "/health",
                    "production_url": "https://example2.onrender.com",
                    "watch_paths": ["apps/core/**"],
                },
            }
        }
        (root / "render.yaml").write_text("services: []\n")
        expect("valid registry passes",
               evaluate(good_registry, {"supremeai-worker-blue"}, root), False)

        import copy

        bad = copy.deepcopy(good_registry)
        bad["services"]["worker_green"]["canonical_service_id_env"] = (
            "RENDER_WORKER_SERVICE_ID"  # duplicate of blue
        )
        expect("duplicate service-id env caught",
               evaluate(bad, set(), root), True)

        bad2 = copy.deepcopy(good_registry)
        bad2["services"]["worker_blue"]["watch_paths"] = ["infrastructure/**"]
        expect("stale watch_path prefix caught",
               evaluate(bad2, set(), root), True)

        bad3 = copy.deepcopy(good_registry)
        bad3["services"]["worker_green"]["slot"] = "blue"
        expect("broken blue/green pair caught",
               evaluate(bad3, set(), root), True)

        bad4 = copy.deepcopy(good_registry)
        bad4["services"]["worker_blue"]["dockerfile"] = "apps/core/Nopefile"
        expect("missing dockerfile caught",
               evaluate(bad4, set(), root), True)

        expect("render.yaml name without registry entry caught",
               evaluate(good_registry, {"supremeai-ghost"}, root), True)

        retired = copy.deepcopy(good_registry)
        retired["services"]["worker_green"]["status"] = "retired"
        retired["services"]["worker_green"]["watch_paths"] = ["studio/**"]
        expect("retired service watch_paths are historical (skipped)",
               evaluate(retired, set(), root), False)

    print("render_registry_check self-test:", "OK" if ok else "FAIL")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--self-test" in argv:
        return _self_test()
    violations = check()
    if violations:
        print(f"render registry: {len(violations)} violation(s)")
        for v in violations:
            print(f"  FAIL {v}")
        return 1
    print("render registry: OK (role/ID mapping, paths, render.yaml consistent)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
