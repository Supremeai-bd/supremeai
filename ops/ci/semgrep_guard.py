"""বাংলা: local invariant rules-এর shared fail-closed changed-file scanner; নতুন workflow নয়।"""
from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / ".semgrep/supremeai-invariants.yaml"
ENGINE = Path(sys.executable).with_name("semgrep.exe" if sys.platform == "win32" else "semgrep")


def scan(files: list[str]) -> list[str]:
    # বাংলা: deleted/non-Python path scan নয়; শূন্য Python change-এ engine দরকার নেই।
    python_files = [Path(f).resolve() for f in files if f.endswith(".py")]
    if any(not p.is_file() for p in python_files):
        return ["Semgrep target unavailable; security verification incomplete"]
    targets = sorted({str(p) for p in python_files})
    if not targets:
        return []
    if not CONFIG.is_file() or not ENGINE.is_file():
        return ["Semgrep engine/config unavailable; security verification incomplete"]
    try:
        # বাংলা: engine recovery-parser অসম্পূর্ণ Python-ও tolerate করতে পারে; AST fail-closed।
        for target in targets:
            ast.parse(Path(target).read_bytes(), filename=target)
        result = subprocess.run(  # nosec B603 - local engine, static options and explicit argv targets
            [str(ENGINE), "scan", "--oss-only", "--strict", "--error",
             "--metrics=off", "--disable-version-check", "--no-git-ignore", "--json", "--quiet",
             "--severity=ERROR", "--config", str(CONFIG), "--", *targets],
            cwd=ROOT, capture_output=True, text=True, timeout=120, check=False,
        )
        data = json.loads(result.stdout)
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            return ["Semgrep returned invalid verification evidence"]
        if result.returncode not in (0, 1) or data.get("errors"):
            return ["Semgrep scan/parse failed; security verification incomplete"]
        paths = data.get("paths")
        scanned = paths.get("scanned") if isinstance(paths, dict) else None
        if not isinstance(scanned, list) or not set(targets) <= {str((ROOT / p).resolve()) for p in scanned}:
            return ["Semgrep omitted targets; security verification incomplete"]
        if any(not isinstance(r, dict) or not isinstance(r.get("check_id"), str) for r in data["results"]):
            return ["Semgrep returned invalid findings"]
        findings = [f"Semgrep finding: {r.get('check_id', 'unknown rule')}" for r in data["results"]]
        # বাংলা: code/snippet/stderr log করি না; engine failure কখনো clean নয়।
        return findings or (["Semgrep failed without findings"] if result.returncode else [])
    except (OSError, ValueError, SyntaxError, subprocess.SubprocessError):
        return ["Semgrep execution failed; security verification incomplete"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--base-ref")
    group.add_argument("--files", nargs="+")
    parser.add_argument("--json", action="store_true", help="stdout-এ JSON (agent contract)")
    args = parser.parse_args()
    dest = sys.stderr if args.json else sys.stdout
    def _emit(payload: dict) -> None:
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
    files = args.files
    if args.base_ref:
        # বাংলা: Actions payload argv/env-তে; unknown base-এ fallback করে scan বাদ নয়।
        if not re.fullmatch(r"[0-9a-f]{40}", args.base_ref):
            parser.error("base-ref must be a full commit SHA")
        try:
            diff = subprocess.run(  # nosec B603, B607 - validated SHA, fixed git operation (git from PATH, shell=False)
                ["git", "diff", "--name-only", "-z", "--diff-filter=ACMR", f"{args.base_ref}...HEAD"],
                cwd=ROOT, capture_output=True, text=True, timeout=30, check=True,
            )
            files = [str(ROOT / f) for f in diff.stdout.split("\0") if f]
        except (OSError, subprocess.SubprocessError):
            print("Semgrep base comparison unavailable; verification incomplete", file=sys.stderr)
            _emit({"ok": False, "reason": "base comparison unavailable",
                   "files_scanned": 0, "errors": []})
            return 1
    errors = scan(files)
    for error in errors:
        print(error, file=sys.stderr)
    if not errors:
        print("Semgrep changed-Python-file check completed (no Python changes is a no-op).", file=dest)
    _emit({"ok": not errors,
           "files_scanned": len([f for f in (files or []) if str(f).endswith(".py")]),
           "errors": errors})
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
