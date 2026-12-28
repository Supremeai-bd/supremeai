#!/usr/bin/env python3
"""JSON session state (C6 হালকা সংস্করণ) — multi-step ops-এর resume-able state।

কেন: deploy-window, ledger reconcile, Tower multi-step task-এর মতো
কাজ মাঝপথে থামলে (agent context শেষ, crash) কোথায় ছিল বোঝা যায় না।
Session state ছোট JSON ফাইলে ধাপের তালিকা + অবস্থা রাখে: নতুন agent/
process `resume` দিয়ে বাকি ধাপ দেখে সেখান থেকে শুরু করতে পারে।
ভারী REPL framework নয় — শুধু stdlib JSON + atomic write (tmp+replace)।

State: {schema, task, created_at, steps:[{id,title,status,evidence,updated_at}]}
নিরাপত্তা: corrupt/missing state → exit 2 (চুপচাপ শুরু নয়); init overwrite
করে না (--force ছাড়া); writes atomic — অর্ধেক লেখা ফাইল কখনো থাকে না।

Modes: init · done · fail-step · status · resume · --json (agent contract)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class StateError(Exception):
    pass


def new_state(task: str, step_ids: list[str]) -> dict[str, Any]:
    if not step_ids:
        raise StateError("at least one step id is required")
    if len(set(step_ids)) != len(step_ids):
        raise StateError("step ids must be unique")
    return {"schema": 1, "task": task, "created_at": _now(),
            "steps": [{"id": s, "title": s, "status": "pending",
                       "evidence": "", "updated_at": None} for s in step_ids]}


def load_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise StateError(f"state file not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise StateError(f"state file is corrupt JSON: {exc}") from exc
    if not isinstance(data, dict) or data.get("schema") != 1 or "steps" not in data:
        raise StateError("state file has unexpected schema (expected schema=1 with steps)")
    return data


def save_state(path: Path, state: dict[str, Any]) -> None:
    """Atomic write: একই ডিরেক্টরির temp ফাইলে লিখে replace।"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp", prefix=path.name + ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def mark_step(state: dict[str, Any], step_id: str, status: str, evidence: str = "") -> dict[str, Any]:
    for step in state["steps"]:
        if step["id"] == step_id:
            step["status"] = status
            step["evidence"] = evidence
            step["updated_at"] = _now()
            return state
    raise StateError(f"unknown step id: {step_id}")


def pending_steps(state: dict[str, Any]) -> list[dict[str, Any]]:
    return [s for s in state["steps"] if s["status"] == "pending"]


def summarize(state: dict[str, Any]) -> dict[str, Any]:
    steps = state["steps"]
    return {"task": state.get("task", ""), "total": len(steps),
            "done": sum(s["status"] == "done" for s in steps),
            "failed": sum(s["status"] == "failed" for s in steps),
            "pending": [s["id"] for s in steps if s["status"] == "pending"]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="stdout-এ JSON (agent contract)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="নতুন session state তৈরি")
    p_init.add_argument("--file", required=True)
    p_init.add_argument("--task", default="")
    p_init.add_argument("--steps", required=True, help="comma-separated step ids")
    p_init.add_argument("--force", action="store_true", help="আগের state থাকলেও overwrite")

    p_done = sub.add_parser("done", help="একটি ধাপ done চিহ্নিত করো")
    p_done.add_argument("--file", required=True)
    p_done.add_argument("step_id")
    p_done.add_argument("--evidence", default="")

    p_fail = sub.add_parser("fail-step", help="একটি ধাপ failed চিহ্নিত করো")
    p_fail.add_argument("--file", required=True)
    p_fail.add_argument("step_id")
    p_fail.add_argument("--evidence", default="")

    for name in ("status", "resume"):
        p = sub.add_parser(name, help="state সারাংশ" if name == "status" else "বাকি (pending) ধাপ দেখাও")
        p.add_argument("--file", required=True)

    _raw = list(sys.argv[1:] if argv is None else argv)
    json_flag = "--json" in _raw
    if json_flag:
        _raw = [a for a in _raw if a != "--json"]
    args = parser.parse_args(_raw)

    def say(*a, **k):
        print(*a, file=sys.stderr if json_flag else sys.stdout, **k)

    def emit(payload: dict[str, Any], lines: list[str]) -> int:
        if json_flag:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            for line in lines:
                say(line)
        return 0

    try:
        if args.cmd == "init":
            path = Path(args.file)
            if path.exists() and not args.force:
                say(f"state exists (use --force to overwrite): {path}")
                return 1
            state = new_state(args.task, [s.strip() for s in args.steps.split(",") if s.strip()])
            save_state(path, state)
            return emit({"cmd": "init", "file": str(path), **summarize(state)},
                        [f"session initialized: {path} steps={len(state['steps'])}"])
        path = Path(args.file)
        state = load_state(path)
        if args.cmd in ("done", "fail-step"):
            status = "done" if args.cmd == "done" else "failed"
            mark_step(state, args.step_id, status, args.evidence)
            save_state(path, state)
            return emit({"cmd": args.cmd, "step": args.step_id, "status": status,
                         **summarize(state)},
                        [f"step {args.step_id} -> {status}"])
        summary = summarize(state)
        if args.cmd == "resume":
            return emit({"cmd": "resume", **summary},
                        [f"pending: {', '.join(summary['pending']) or '(none — all steps finished)'}"])
        return emit({"cmd": "status", **summary},
                    [f"task={summary['task']!r} done={summary['done']} failed={summary['failed']} "
                     f"pending={len(summary['pending'])}/{summary['total']}"])
    except StateError as exc:
        say(f"error: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
