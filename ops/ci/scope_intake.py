#!/usr/bin/env python3
"""Scope intake — Tower/agent task-এর আগে লিখিত scope, পরে enforce।

কেন (B3): agent কী target-এ কাজ করবে, কোন branch-এ লিখবে, কোন credential
ব্যবহার করবে, কখন থামবে — কাজ শুরুর আগেই লিখিত না হলে ভুল-credential
probe, scope-creep, আর audit trail-এর ফাঁক তৈরি হয়। এই script scope
JSON তৈরি ও যাচাই করে: push/check-এর আগে ফাইল+branch scope-এর ভেতরে
আছে কিনা নিশ্চিত করে। Tower role-scopes (#2919)-এর পরিপূরক — এটা task
স্তরের scope, role স্তরের অনুমতি নয়।

Scope JSON: {schema, task, agent_id, targets:[{glob,reason}],
             branches:[glob], credentials_allowed:[NAME],
             stop_conditions:[...], created_at, expires_at}
নিরাপত্তা: credential শুধু নাম (value কখনো নয় — validate নামের pattern
মিলিয়ে দেখে); check শুধু পড়ে, কিছু লেখে না।

Modes: init (template/--write) · check (--scope F --files/--branch) ·
       validate (--scope F) · --json (agent contract)
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
_CRED_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
DEFAULT_BRANCHES = ["feature/**", "agent/**", "bridge/**", "fix/**", "docs/**"]


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_scope(task: str, targets: list[str], branches: list[str],
              credentials: list[str], agent_id: str = "") -> dict[str, Any]:
    return {
        "schema": 1,
        "task": task,
        "agent_id": agent_id,
        "targets": [{"glob": g, "reason": ""} for g in targets],
        "branches": branches or list(DEFAULT_BRANCHES),
        "credentials_allowed": credentials,
        "stop_conditions": ["stop if a target path is outside the declared globs"],
        "created_at": _now(),
        "expires_at": None,
    }


def validate_scope(scope: Any) -> list[str]:
    """Schema/linkage সমস্যার তালিকা (খালি = বৈধ)।"""
    errors: list[str] = []
    if not isinstance(scope, dict):
        return ["scope root must be a JSON object"]
    if scope.get("schema") != 1:
        errors.append("schema must be 1")
    if not str(scope.get("task") or "").strip():
        errors.append("task is required")
    targets = scope.get("targets")
    if not isinstance(targets, list) or not targets:
        errors.append("targets must be a non-empty list")
    else:
        for t in targets:
            g = (t or {}).get("glob") if isinstance(t, dict) else t
            if not g or not isinstance(g, str):
                errors.append(f"target without glob: {t!r}")
    branches = scope.get("branches")
    if not isinstance(branches, list) or not branches:
        errors.append("branches must be a non-empty list (e.g. feature/**)")
    creds = scope.get("credentials_allowed", [])
    if not isinstance(creds, list):
        errors.append("credentials_allowed must be a list of NAMES")
    else:
        for c in creds:
            if not _CRED_NAME_RE.match(str(c)):
                errors.append(f"credential entry must be a NAME matching [A-Z][A-Z0-9_]*, got: {c!r} (never put values in scope files)")
    if not isinstance(scope.get("stop_conditions", []), list):
        errors.append("stop_conditions must be a list")
    exp = scope.get("expires_at")
    if exp:
        try:
            exp_dt = datetime.strptime(str(exp), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            if exp_dt < datetime.now(timezone.utc):
                errors.append(f"scope expired at {exp}")
        except ValueError:
            errors.append(f"expires_at must be YYYY-MM-DDTHH:MM:SSZ, got: {exp!r}")
    return errors


def check_scope(scope: dict[str, Any], files: list[str], branch: str = "") -> dict[str, Any]:
    violations: list[str] = []
    globs = [(t.get("glob") if isinstance(t, dict) else t) for t in scope.get("targets", [])]
    for f in files:
        if not any(fnmatch.fnmatchcase(f, g) for g in globs):
            violations.append(f"file outside declared targets: {f}")
    if branch:
        bglobs = scope.get("branches", [])
        if not any(fnmatch.fnmatchcase(branch, g) for g in bglobs):
            violations.append(f"branch outside declared branches: {branch}")
    schema_errors = validate_scope(scope)
    violations += [f"invalid scope: {e}" for e in schema_errors]
    return {"ok": not violations, "violations": violations,
            "files_checked": len(files), "branch": branch,
            "credentials_allowed": scope.get("credentials_allowed", [])}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(ROOT), help="repo root (default: parents[2])")
    parser.add_argument("--json", action="store_true", help="stdout-এ JSON (agent contract)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="scope template তৈরি (dry-run default)")
    p_init.add_argument("--task", default="", help="task বিবরণ")
    p_init.add_argument("--target", action="append", default=[], help="target glob (পুনরাবৃত্তিযোগ্য)")
    p_init.add_argument("--branch", action="append", default=[], help="branch glob (পুনরাবৃত্তিযোগ্য)")
    p_init.add_argument("--credential", action="append", default=[], help="credential NAME (value নয়)")
    p_init.add_argument("--agent-id", default="")
    p_init.add_argument("--out", default=None, help="লিখলে এই ফাইলে (না দিলে শুধু প্রিন্ট)")
    p_init.add_argument("--write", action="store_true", help="--out ফাইলে সত্যিই লেখো")

    p_check = sub.add_parser("check", help="ফাইল/branch scope মানে কিনা যাচাই")
    p_check.add_argument("--scope", required=True)
    p_check.add_argument("--files", nargs="*", default=[])
    p_check.add_argument("--files-from", default=None)
    p_check.add_argument("--branch", default="")

    p_val = sub.add_parser("validate", help="শুধু scope schema যাচাই")
    p_val.add_argument("--scope", required=True)

    _raw = list(sys.argv[1:] if argv is None else argv)
    json_flag = "--json" in _raw
    if json_flag:
        _raw = [a for a in _raw if a != "--json"]
    args = parser.parse_args(_raw)
    root = Path(args.root)

    def say(*a, **k):
        print(*a, file=sys.stderr if json_flag else sys.stdout, **k)

    if args.cmd == "init":
        scope = new_scope(args.task, args.target, args.branch, args.credential, args.agent_id)
        written = None
        if args.write:
            out = Path(args.out) if args.out else root / "scope.json"
            out.write_text(json.dumps(scope, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            written = str(out)
        report = {"cmd": "init", "written": written, "scope": scope}
        if json_flag:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            say(f"{'wrote' if written else 'dry-run template'}: {written or '(no file)'}")
            say(json.dumps(scope, ensure_ascii=False, indent=2))
        return 0

    scope_path = Path(args.scope)
    if not scope_path.is_absolute():
        scope_path = root / scope_path
    if not scope_path.exists():
        say(f"scope file not found: {scope_path}")
        return 2
    try:
        scope = json.loads(scope_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        say(f"scope file is not valid JSON: {exc}")
        return 2

    if args.cmd == "validate":
        errors = validate_scope(scope)
        report = {"cmd": "validate", "ok": not errors, "errors": errors}
        if json_flag:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            for e in errors:
                say(f"ERROR {e}")
            say("OK: scope valid" if not errors else f"scope invalid ({len(errors)} error(s))")
        return 1 if errors else 0

    files = list(args.files)
    if args.files_from:
        raw = sys.stdin.read() if args.files_from == "-" else Path(args.files_from).read_text(encoding="utf-8")
        files += [ln.strip() for ln in raw.splitlines() if ln.strip()]
    report = {"cmd": "check", **check_scope(scope, files, args.branch)}
    if json_flag:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for v in report["violations"]:
            say(f"VIOLATION {v}")
        say(f"scope check: files={report['files_checked']} violations={len(report['violations'])}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
