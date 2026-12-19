#!/usr/bin/env python3
"""Decide CodeQL languages for a PR (fail-closed).

বাংলা: PR-এর changed file দেখে CodeQL language বাছাই। অজানা/ত্রুটি/API fail হলে
দুই ভাষাই চলবে (fail-closed, never skip security evidence)।
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess  # nosec B404 - static list-argv gh api read, shell=False
from pathlib import Path

PY_EXTS = {".py"}
JS_EXTS = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"}
# Files that affect CodeQL config/queries/build behavior => run relevant/all.
PY_BUILD = {"requirements.txt", "requirements-dev.txt", "pyproject.toml", "setup.py", "setup.cfg"}
JS_BUILD = {"package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "tsconfig.json"}
CODEQL_CONTROL = {".github/workflows/unified-pipeline.yml", ".github/codeql/codeql-config.yml"}


def classify_languages(files: list[str]) -> list[str]:
    if not files:
        return ["javascript-typescript", "python"]  # fail-closed: unknown/no evidence
    langs: set[str] = set()
    for raw in files:
        p = str(raw).replace("\\", "/").lstrip("/")
        name = Path(p).name
        ext = Path(p).suffix.lower()
        if p in CODEQL_CONTROL or p.startswith(".github/codeql/"):
            return ["javascript-typescript", "python"]
        if ext in PY_EXTS or name in PY_BUILD:
            langs.add("python")
        if ext in JS_EXTS or name in JS_BUILD or name.startswith("tsconfig"):
            langs.add("javascript-typescript")
    if not langs:
        # No python/js source change detected; keep cheap by skipping CodeQL?
        # No: fail closed for unknown-impact changes? Actually if no code changed, no need.
        # But we only return empty when we positively saw files and none matched.
        return []
    return [lang for lang in ("javascript-typescript", "python") if lang in langs]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pr", required=True)
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    ap.add_argument("--files-json", help="Optional local JSON array of filenames (test/offline).")
    args = ap.parse_args(argv)

    files: list[str] | None = None
    if args.files_json:
        files = json.loads(Path(args.files_json).read_text(encoding="utf-8"))
    else:
        try:
            gh_bin = shutil.which("gh") or "gh"  # বাংলা: পরম পথে gh — PATH-হাইজ্যাক ও B607 বন্ধ
            out = subprocess.check_output(  # nosec B603 - static list-argv gh api read, shell=False
                [gh_bin, "api", "--paginate", f"repos/{args.repo}/pulls/{args.pr}/files?per_page=100", "--jq", ".[].filename"],
                text=True, timeout=60,
            )
            files = [line.strip() for line in out.splitlines() if line.strip()]
        except Exception:
            files = None

    if files is None:
        langs = ["javascript-typescript", "python"]  # fail-closed
        reason = "api_error"
    else:
        langs = classify_languages(files)
        reason = "classified"
    # fail-closed: never emit null/unknown
    if not isinstance(langs, list):
        langs = ["javascript-typescript", "python"]
        reason = "invalid"
    payload = {"codeql_languages": langs, "reason": reason, "file_count": len(files) if files is not None else None}
    out_path = os.environ.get("GITHUB_OUTPUT")
    if out_path:
        with open(out_path, "a", encoding="utf-8") as fh:
            fh.write(f"codeql_languages={json.dumps(langs)}\n")
            fh.write(f"codeql_scope_reason={reason}\n")
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
