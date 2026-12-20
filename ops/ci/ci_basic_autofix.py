#!/usr/bin/env python3
"""Deterministic, fail-closed CI auto-fix building block (issue #2278).

Only allowlisted fix actions run. Protected paths are never modified.
Default is dry-run.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess  # nosec B404 - static list-argv tool invocation, shell=False
import sys
from dataclasses import dataclass
from pathlib import Path

# বাংলা: পরম পথে git (shutil.which) — PATH-হাইজ্যাক ও B607 দুটোই বন্ধ; না মিললে নাম-ফলব্যাক।
_GIT = shutil.which("git") or "git"

try:
    import _repo_bootstrap  # noqa: F401  — repo-root import path SSOT (direct-run lane)
except ModuleNotFoundError:  # package-import lane
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import _repo_bootstrap  # noqa: F401


PROTECTED_PREFIXES = (
    ".github/workflows/",
    "core/secrets/",
    "scripts/ci/tiny_brain_pr_guard.py",
    "scripts/ci/base_refresh_reuse.py",
    "config/service_registry.yaml",
    "render.yaml",
)

ALLOWLIST = {
    "module_layout_guard": {
        "cmd": [sys.executable, "scripts/ci/module_layout_guard.py", "--update"],
        "allowed_paths": ("config/ci/module_layout_baseline.json", "docs/architecture/MODULE_MAP.md"),
        "reason": "stale module layout baseline/map",
    },
    "architecture_gap_guardian": {
        "cmd": [sys.executable, "scripts/ci/architecture_gap_guardian.py", "--write"],
        "allowed_paths": (
            "docs/generated/architecture_gap_map.json",
            "docs/generated/architecture_gap_map.mmd",
            "README.md",
        ),
        "reason": "stale architecture gap map",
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


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--action", required=True, choices=sorted(ALLOWLIST.keys()))
    p.add_argument("--root", default=".")
    p.add_argument("--apply", action="store_true", help="Actually apply the fix (default dry-run)")
    args = p.parse_args(argv)
    res = run_action(args.action, root=Path(args.root), apply=args.apply)
    print(json.dumps(res.as_dict(), ensure_ascii=False))
    return 0 if (res.applied or not args.apply and res.reason == "dry_run") else 1


if __name__ == "__main__":
    raise SystemExit(main())
