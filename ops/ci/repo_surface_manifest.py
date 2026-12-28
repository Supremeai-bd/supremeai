#!/usr/bin/env python3
"""Repo surface manifest — workflow/lockfile/script surface-এর snapshot ও drift।

কেন: repo-র বাইরের surface (কোন workflow আছে, কোন lockfile বদলেছে, কোন
নতুন script এসেছে) silently বদলে গেলে কেউ টের পায় না। এই script একটি
deterministic manifest (docs/generated/repo_surface_manifest.json) ধরে
রাখে; nightly advisory step (--check --format md) drift হলে step summary-তে
দেখায় (regression-hunting / manifest-diff pattern)।

Modes:
  --write            manifest লেখে (generatedAt-সহ; তুলনায় generatedAt বাদ)
  --check            committed manifest-এর সঙ্গে এখনকার surface তুলনা; drift হলে exit 1
  --format md        PR/nightly summary-এর জন্য markdown diff
  --json             stdout-এ JSON (check-এর human লাইন stderr-এ — agent contract)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
OUT_JSON = ROOT / "docs/generated/repo_surface_manifest.json"
LOCK_CANDIDATES = ["requirements-dev.lock", "apps/core/requirements.lock",
                   "apps/gateway/requirements.lock", "package-lock.json"]
_NAME_RE = re.compile(r"^name:\s*(.+)$", re.M)
_CRON_RE = re.compile(r"""cron:\s*["']([^"']+)["']""")
_TOOL_CALL_RE = re.compile(r"(?:server\.tool|registerTool)\(")


def _top_level_dirs(root: Path) -> list[str]:
    try:
        out = subprocess.run(["git", "-C", str(root), "ls-tree", "-d", "--name-only", "HEAD"],
                             capture_output=True, text=True, timeout=30, check=True)
        return sorted(line.strip() for line in out.stdout.splitlines() if line.strip())
    except Exception:  # noqa: BLE001 — git নেই এমন temp tree-তে listdir fallback
        return sorted(p.name for p in root.iterdir() if p.is_dir())


def collect_surface(root: Path) -> dict[str, Any]:
    workflows = []
    wf_dir = root / ".github/workflows"
    if wf_dir.is_dir():
        for f in sorted([*wf_dir.glob("*.yml"), *wf_dir.glob("*.yaml")], key=lambda p: p.name):
            text = f.read_text(encoding="utf-8", errors="replace")
            m = _NAME_RE.search(text)
            workflows.append({
                "file": f.name,
                "name": (m.group(1).strip().strip('"\'') if m else ""),
                "schedules": _CRON_RE.findall(text),
            })
    lockfiles = []
    for rel in LOCK_CANDIDATES:
        p = root / rel
        if p.exists():
            lockfiles.append({"path": rel,
                              "sha256_16": hashlib.sha256(p.read_bytes()).hexdigest()[:16]})
    ops_scripts = sorted(p.name for p in (root / "ops/ci").glob("*.py")) if (root / "ops/ci").is_dir() else []
    # নিজের manifest ফাইলটি তালিকা থেকে বাদ: না হলে প্রথম --write-এর পরেই
    # --check drift দেখাবে (ফাইলটি তখন অস্তিত্বে এসেছে বলে)। Deterministic
    # থাকতে self-exclusion সবসময় প্রযোজ্য।
    gen_artifacts = sorted(
        p.relative_to(root).as_posix()
        for p in (root / "docs/generated").iterdir()
        if p.is_file() and p.name != OUT_JSON.name
    ) if (root / "docs/generated").is_dir() else []
    tool_files: list[str] = []
    registrations = 0
    tools_dir = root / "infra/mcp-control-plane/src/tools"
    if tools_dir.is_dir():
        for ts in sorted(tools_dir.glob("*.ts")):
            tool_files.append(ts.name)
            registrations += len(_TOOL_CALL_RE.findall(ts.read_text(encoding="utf-8", errors="replace")))
    return {
        "schema": 1,
        "workflows": workflows,
        "lockfiles": lockfiles,
        "ops_ci_scripts": ops_scripts,
        "generated_artifacts": gen_artifacts,
        "tower_tools": {"files": tool_files, "registrations": registrations},
        "top_level_dirs": _top_level_dirs(root),
    }


def diff_manifests(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    def names(items: list[dict], key: str) -> set[str]:
        return {str(i.get(key)) for i in items}

    def section(old_items: list[Any], new_items: list[Any], key: str) -> dict[str, list[str]]:
        o, n = names(old_items, key), names(new_items, key)
        return {"added": sorted(n - o), "removed": sorted(o - n)}

    wf_old = {w["file"]: w for w in old.get("workflows", [])}
    wf_new = {w["file"]: w for w in new.get("workflows", [])}
    wf_changed = sorted(f for f in set(wf_old) & set(wf_new) if wf_old[f] != wf_new[f])
    lk_old = {l["path"]: l["sha256_16"] for l in old.get("lockfiles", [])}
    lk_new = {l["path"]: l["sha256_16"] for l in new.get("lockfiles", [])}
    lock_changed = sorted(p for p in set(lk_old) & set(lk_new) if lk_old[p] != lk_new[p])
    tower_old, tower_new = old.get("tower_tools", {}), new.get("tower_tools", {})
    sections = {
        "workflows": section(old.get("workflows", []), new.get("workflows", []), "file"),
        "lockfiles": section(old.get("lockfiles", []), new.get("lockfiles", []), "path"),
        "ops_ci_scripts": section([{"n": x} for x in old.get("ops_ci_scripts", [])],
                                  [{"n": x} for x in new.get("ops_ci_scripts", [])], "n"),
        "generated_artifacts": section([{"n": x} for x in old.get("generated_artifacts", [])],
                                       [{"n": x} for x in new.get("generated_artifacts", [])], "n"),
        "tower_tool_files": section([{"n": x} for x in tower_old.get("files", [])],
                                    [{"n": x} for x in tower_new.get("files", [])], "n"),
        "top_level_dirs": section([{"n": x} for x in old.get("top_level_dirs", [])],
                                  [{"n": x} for x in new.get("top_level_dirs", [])], "n"),
    }
    drift = bool(wf_changed or lock_changed
                 or tower_old.get("registrations") != tower_new.get("registrations")
                 or any(s["added"] or s["removed"] for s in sections.values()))
    return {"drift": drift, "sections": sections,
            "workflows_changed": wf_changed, "lockfiles_changed": lock_changed,
            "tower_registrations": {"committed": tower_old.get("registrations"),
                                    "current": tower_new.get("registrations")}}


def render_lines(diff: dict[str, Any], cap: int = 80) -> list[str]:
    lines: list[str] = []
    for section, delta in diff["sections"].items():
        for name in delta["added"]:
            lines.append(f"added {section}: {name}")
        for name in delta["removed"]:
            lines.append(f"removed {section}: {name}")
    for name in diff["workflows_changed"]:
        lines.append(f"changed workflows: {name}")
    for path in diff["lockfiles_changed"]:
        lines.append(f"lockfile changed: {path}")
    reg = diff["tower_registrations"]
    if reg["committed"] != reg["current"]:
        lines.append(f"tower registrations: {reg['committed']} -> {reg['current']}")
    return lines[:cap]


def render_markdown(diff: dict[str, Any]) -> str:
    if not diff["drift"]:
        return "## Repo surface: no drift\n\nCommitted manifest matches the current tree.\n"
    lines = ["::warning::Repo surface drift detected (advisory) — manifest stale, run `python3 ops/ci/repo_surface_manifest.py --write`",
             "", "## Repo surface drift", ""]
    lines += [f"- {line}" for line in render_lines(diff)]
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(ROOT), help="repo root (default: parents[2])")
    parser.add_argument("--write", action="store_true", help="docs/generated/repo_surface_manifest.json লেখো")
    parser.add_argument("--check", action="store_true", help="committed manifest-এর সঙ্গে তুলনা (drift হলে exit 1)")
    parser.add_argument("--format", choices=["text", "md"], default="text")
    parser.add_argument("--json", action="store_true", help="stdout-এ JSON (agent contract)")
    args = parser.parse_args(argv)
    root = Path(args.root)
    out_json = root / "docs/generated/repo_surface_manifest.json"
    use_md = args.format == "md" and not args.json

    def say(*a, **k):
        print(*a, file=sys.stderr if args.json else sys.stdout, **k)

    surface = collect_surface(root)

    if args.check:
        if not out_json.exists():
            say("manifest missing — run with --write first")
            return 1
        committed = json.loads(out_json.read_text(encoding="utf-8"))
        committed.pop("generatedAt", None)
        diff = diff_manifests(committed, surface)
        if args.json:
            print(json.dumps({"drift": diff["drift"], "lines": render_lines(diff)},
                             ensure_ascii=False, indent=2))
        elif use_md:
            print(render_markdown(diff))
        else:
            for line in render_lines(diff):
                say(f"  {line}")
            say("DRIFT: surface manifest stale" if diff["drift"] else "OK: repo surface matches manifest")
        return 1 if diff["drift"] else 0

    if args.write:
        out_json.parent.mkdir(parents=True, exist_ok=True)
        payload = {"generatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), **surface}
        out_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        say(f"wrote {out_json.relative_to(root)}")

    if args.json and not args.check:
        print(json.dumps(surface, ensure_ascii=False, indent=2))
    elif not args.check:
        say(f"workflows={len(surface['workflows'])} lockfiles={len(surface['lockfiles'])} "
            f"ops_ci_scripts={len(surface['ops_ci_scripts'])} "
            f"tower_registrations={surface['tower_tools']['registrations']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
