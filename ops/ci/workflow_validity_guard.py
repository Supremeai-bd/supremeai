#!/usr/bin/env python3
"""Workflow structural validity guard.

Validates the rules GitHub Actions enforces but PyYAML does not. PyYAML will
happily parse a file that GitHub rejects outright, so a green YAML check proves
nothing about whether the workflow will actually run.

Rules
-----
1.  Every `needs:` target names a real job.
2.  Every job has `runs-on` (unless it is a reusable-workflow `uses:` call).
3.  Every job has a non-empty `steps:` (unless `uses:`).
4.  A step has exactly one of `uses:` / `run:`.
5.  Workflow-level `permissions:` values are valid scopes and levels.
6.  An `on:` trigger is present. PyYAML parses the bare key `on` as the
    boolean `True`, so presence must be tested by key membership.
7.  Job-level `permissions:` values are valid scopes and levels.
8.  No duplicate mapping keys anywhere — job ids, step keys such as
    `working-directory`, `env` entries (PyYAML silently keeps the last;
    GitHub rejects the whole file: a `startup_failure` with zero jobs).
9.  `workflow_dispatch.inputs` must not exceed 25.
10. Local composite action run steps must specify a shell.
11. A `run:` step that invokes a repo script (`python ops/...`) must be
    able to find it: when a job checks out ONLY into a sub-path
    (`actions/checkout` with `path:`), the step needs a `working-directory`
    (step, job or workflow default) or an explicit `cd`.
12. (`--check`, cross-file) A local reusable workflow must not request more
    `permissions` than its caller job grants. GitHub rejects the caller run
    as `startup_failure` with zero jobs, so no check ever reports it.

Why rule 11 exists
------------------
PR #2152 made the "Merge Verified PR" job's owner-hold release call
`python3 ops/ci/apply_label.py` — but that job checks out only into
`_verifier-base/`, so Python exited 2 ("can't open file") on every
owner-approved PR, and owner-approved PRs (#2178, #2185) could never land.
YAML, actionlint and the PR's own CI were all green.

Why rule 9 exists
-----------------
On 2026-11-20 a 26th `workflow_dispatch` input was added to
`ops-maintenance.yml` to trigger a newly added job. Every local gate passed and
the pull request was green, because nothing validated this limit. GitHub then
rejected the *entire file*::

    Invalid workflow file: .github/workflows/ops-maintenance.yml#L1
    you may only define up to 25 `inputs` for a `workflow_dispatch` event

The failure surfaced as a run with **zero jobs** on both push and the nightly
cron — no failing step, no log, nothing to click. Because that workflow runs on
pushes to `main` and on a schedule, the breakage was invisible to the pull
request that introduced it.

Usage
-----
    workflow_validity_guard.py --self-test   # exercise the rules themselves
    workflow_validity_guard.py --check       # validate .github/workflows/*.yml
    workflow_validity_guard.py FILE...       # validate specific files

Exit codes: 0 clean, 1 problems found, 2 usage/parse error.
"""

from __future__ import annotations

import json

import re
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover - PyYAML is a CI dependency
    print("ERROR: PyYAML is required", file=sys.stderr)
    sys.exit(2)


#: GitHub's documented maximum. Exceeding it rejects the whole workflow file.
MAX_DISPATCH_INPUTS = 25

#: Permission scopes GitHub accepts.
VALID_SCOPES = {
    "actions", "attestations", "checks", "contents", "deployments",
    "discussions", "id-token", "issues", "models", "packages", "pages",
    "pull-requests", "repository-projects", "security-events", "statuses",
}

#: Access levels GitHub accepts.
VALID_LEVELS = {"read", "write", "none"}

_ABSENT = object()

#: Rule 11: a shell interpreter invoking a repo-relative script path.
# বাংলা: scripts/ → ops/ consolidation-এর পরে ops/-ও repo-relative স্ক্রিপ্ট-গাছ।
_REPO_SCRIPT = re.compile(
    r"(?:^|[\s;&|(])(?:python3?|bash|sh|node)\s+(?:-[\w-]+\s+)*(?:\./)?"
    r"((?:ops|scripts|\.github)/[\w./-]+)"
)
_CD = re.compile(r"(?:^|[\s;&|(])cd\s")


class _UniqueKeyLoader(yaml.SafeLoader):
    """বাংলা (rule 8): SafeLoader-এর মতোই, কিন্তু একই mapping-এ একই key দুবার হলে ConstructorError।

    #2192: automation main-কে PR branch-এ merge করল, main-এ একই fix আগেই ছিল — একটা step-এ দুটো
    `working-directory` হলো। PyYAML শেষটা রেখে সবুজ দেখাল, GitHub পুরো workflow প্রত্যাখ্যান করল (০ job)।
    """

    def construct_mapping(self, node, deep=False):
        seen: dict = {}
        for key_node, _ in node.value:
            if key_node.tag == "tag:yaml.org,2002:merge":
                continue
            key = self.construct_object(key_node, deep=deep)
            try:
                first = seen.setdefault(key, key_node.start_mark.line + 1)
            except TypeError:  # বাংলা: unhashable key — SafeLoader নিজেই পরে আপত্তি করে
                continue
            if first != key_node.start_mark.line + 1:
                raise yaml.constructor.ConstructorError(
                    None, None, f"duplicate key {key!r} (first defined on line {first})", key_node.start_mark)
        return super().construct_mapping(node, deep=deep)


def _load(text: str):
    return yaml.load(text, Loader=_UniqueKeyLoader)  # nosec B506 - SafeLoader subclass


def _triggers(doc: dict):
    """Return the raw `on:` value, or ``_ABSENT``.

    PyYAML resolves the bare key `on` to the boolean ``True`` (YAML 1.1), so a
    present-but-scalar `on: push` arrives as ``{True: "push"}``. Presence must
    therefore be tested by key membership, not by truthiness.
    """
    if "on" in doc:
        return doc["on"]
    if True in doc:
        return doc[True]
    return _ABSENT


def _check_permissions(where: str, block, problems: list[str]) -> None:
    if not isinstance(block, dict):
        return
    for scope, level in block.items():
        if scope not in VALID_SCOPES:
            problems.append(f"{where}: unknown permission scope {scope!r}")
        if level is not None and level not in VALID_LEVELS:
            problems.append(f"{where}: invalid level {level!r} for {scope!r}")


def _run_default_dir(block) -> str | None:
    if not isinstance(block, dict):
        return None
    run = block.get("defaults")
    run = run.get("run") if isinstance(run, dict) else None
    return run.get("working-directory") if isinstance(run, dict) else None


def _check_script_paths(where: str, job: dict, inherited_dir, problems: list[str]) -> None:
    """বাংলা (rule 11): শুধু sub-path checkout হলে root-relative script পাওয়া যায় না।"""
    default_dir = _run_default_dir(job) or inherited_dir
    root_checked_out, sub_paths = False, False
    for step in job.get("steps") or []:
        if not isinstance(step, dict):
            continue
        if str(step.get("uses", "")).startswith("actions/checkout"):
            target = str((step.get("with") or {}).get("path") or "").strip()
            if target in ("", ".", "./"):
                root_checked_out = True
            else:
                sub_paths = True
            continue
        if root_checked_out or not sub_paths or "run" not in step:
            continue
        if step.get("working-directory") or default_dir:
            continue
        script = str(step["run"])
        found = _REPO_SCRIPT.search(script)
        if found and not _CD.search(script):
            label = step.get("name", "<unnamed>")
            problems.append(
                f"{where} step {label!r} runs {found.group(1)!r} but the job only checks "
                "out into a sub-path — add `working-directory` (the script cannot be found)"
            )


def validate(path: str, text: str) -> list[str]:
    """Return a list of structural problems. Empty means clean."""
    problems: list[str] = []
    try:
        doc = _load(text)
    except yaml.YAMLError as exc:
        return [f"{path}: YAML does not parse: {exc}"]

    if not isinstance(doc, dict):
        return [f"{path}: not a mapping at the top level"]

    jobs = doc.get("jobs")
    if not isinstance(jobs, dict) or not jobs:
        return [f"{path}: no `jobs:` block"]

    # 6 + 9 -- triggers.
    raw_triggers = _triggers(doc)
    if raw_triggers is _ABSENT or raw_triggers is None:
        problems.append(f"{path}: no `on:` trigger")
        triggers: dict = {}
    else:
        triggers = raw_triggers if isinstance(raw_triggers, dict) else {}

    dispatch = triggers.get("workflow_dispatch")
    if isinstance(dispatch, dict):
        inputs = dispatch.get("inputs") or {}
        if isinstance(inputs, dict) and len(inputs) > MAX_DISPATCH_INPUTS:
            problems.append(
                f"{path}: {len(inputs)} workflow_dispatch inputs "
                f"(limit {MAX_DISPATCH_INPUTS}) — GitHub rejects the ENTIRE "
                "workflow file and runs zero jobs"
            )

    # 5 -- workflow-level permissions.
    if "permissions" in doc:
        _check_permissions(f"{path}: workflow permissions", doc["permissions"], problems)

    for name, job in jobs.items():
        if not isinstance(job, dict):
            problems.append(f"{path}: job {name!r} is not a mapping")
            continue

        is_reusable = "uses" in job

        # 1 -- needs must resolve.
        needs = job.get("needs")
        if needs is not None:
            wanted = [needs] if isinstance(needs, str) else list(needs)
            for target in wanted:
                if target not in jobs:
                    problems.append(f"{path}: job {name!r} needs unknown job {target!r}")

        # 2 + 3 -- runs-on and steps.
        if not is_reusable:
            if "runs-on" not in job:
                problems.append(f"{path}: job {name!r} has no `runs-on`")
            steps = job.get("steps")
            if not isinstance(steps, list) or not steps:
                problems.append(f"{path}: job {name!r} has no `steps`")

        # 7 -- job-level permissions.
        if "permissions" in job:
            _check_permissions(
                f"{path}: job {name!r} permissions", job["permissions"], problems
            )

        # 11 -- repo scripts must resolve against the checkout location.
        _check_script_paths(f"{path}: job {name!r}", job, _run_default_dir(doc), problems)

        # 4 -- each step has exactly one of uses/run.
        for idx, step in enumerate(job.get("steps") or []):
            if not isinstance(step, dict):
                problems.append(f"{path}: job {name!r} step {idx} is not a mapping")
                continue
            has_uses, has_run = "uses" in step, "run" in step
            if has_uses and has_run:
                problems.append(
                    f"{path}: job {name!r} step {idx} has both `uses` and `run`"
                )
            elif not has_uses and not has_run:
                label = step.get("name", f"#{idx}")
                problems.append(
                    f"{path}: job {name!r} step {label!r} has neither `uses` nor `run`"
                )

    return problems


_RANK = {"none": 0, "read": 1, "write": 2}


def _grants(block) -> dict | None:
    """বাংলা: permissions block → {scope: rank}; `read-all`/`write-all` সব scope-এ; অন্য কিছু হলে None।"""
    if isinstance(block, str) and block in ("read-all", "write-all"):
        return {scope: _RANK[block[:-4]] for scope in VALID_SCOPES}
    if isinstance(block, dict):
        return {scope: _RANK.get(str(level), 0) for scope, level in block.items()}
    return None


def check_reusable_permissions(files: dict[str, str]) -> list[str]:
    """Rule 12: `{"<.github/workflows/x.yml>": text}` — caller job-এর grant ছাড়িয়ে callee চাইলে problem।"""
    problems: list[str] = []
    docs = {}
    for path, text in files.items():
        try:
            docs[path] = _load(text)
        except yaml.YAMLError:
            continue  # বাংলা: parse error per-file validate()-এই রিপোর্ট হয়
    for path, doc in docs.items():
        for name, job in ((doc or {}).get("jobs") or {}).items() if isinstance(doc, dict) else ():
            uses = str(job.get("uses") or "") if isinstance(job, dict) else ""
            granted = _grants(job.get("permissions", doc.get("permissions"))) if uses.startswith("./") else None
            callee = docs.get(uses[2:]) if granted is not None else None
            if not isinstance(callee, dict):
                continue
            blocks = [("workflow", callee.get("permissions"))] + [
                (f"job {cj!r}", cjob.get("permissions"))
                for cj, cjob in (callee.get("jobs") or {}).items() if isinstance(cjob, dict)]
            for where, block in blocks:
                for scope, rank in (_grants(block) or {}).items():
                    if rank > granted.get(scope, 0):
                        problems.append(
                            f"{path}: job {name!r} calls {uses} whose {where} requests {scope}: "
                            f"{block[scope] if isinstance(block, dict) else block} beyond the caller's grant — "
                            "GitHub rejects the whole run (startup_failure, zero jobs)")
    return problems


def validate_composite(path: str, text: str) -> list[str]:
    """বাংলা: composite run-step-এ shell না থাকলে GitHub action-ই লোড করে না।"""
    try:
        doc = _load(text)
    except yaml.YAMLError as exc:
        return [f"{path}: YAML does not parse: {exc}"]
    if not isinstance(doc, dict) or not isinstance(doc.get("runs"), dict):
        return [f"{path}: action has no runs mapping"]
    runs = doc["runs"]
    if runs.get("using") != "composite":
        return []
    steps = runs.get("steps")
    if not isinstance(steps, list) or not steps:
        return [f"{path}: composite action has no steps"]
    problems = []
    for idx, step in enumerate(steps):
        if not isinstance(step, dict):
            problems.append(f"{path}: step {idx} is not a mapping")
        elif ("run" in step) == ("uses" in step):
            problems.append(f"{path}: step {idx} must have exactly one of `run` and `uses`")
        elif "run" in step and not step.get("shell"):
            problems.append(f"{path}: step {idx} is missing required `shell`")
    return problems


def _dispatch_inputs(count: int) -> str:
    inputs = "".join(f"      i{n}:\n        type: boolean\n" for n in range(count))
    return (
        "on:\n  workflow_dispatch:\n    inputs:\n"
        + inputs
        + "jobs:\n  a:\n    runs-on: x\n    steps:\n      - run: e\n"
    )


def _subpath_job(step_extra: str, job_extra: str = "") -> str:
    return (
        "on: push\njobs:\n  a:\n    runs-on: x\n" + job_extra + "    steps:\n"
        "      - uses: actions/checkout@v5\n        with:\n          path: b\n"
        "      - run: python3 ops/ci/x.py\n" + step_extra
    )


_CASES: list[tuple[str, str, bool]] = [
    ("minimal valid", "on: push\njobs:\n  a:\n    runs-on: x\n    steps:\n      - run: e\n", True),
    ("no on: trigger", "jobs:\n  a:\n    runs-on: x\n    steps:\n      - run: e\n", False),
    ("no jobs block", "on: push\n", False),
    ("missing runs-on", "on: push\njobs:\n  a:\n    steps:\n      - run: e\n", False),
    ("missing steps", "on: push\njobs:\n  a:\n    runs-on: x\n", False),
    ("dangling needs", "on: push\njobs:\n  a:\n    needs: ghost\n    runs-on: x\n    steps:\n      - run: e\n", False),
    ("step with neither", "on: push\njobs:\n  a:\n    runs-on: x\n    steps:\n      - name: s\n", False),
    ("step with both", "on: push\njobs:\n  a:\n    runs-on: x\n    steps:\n      - uses: a/b@v1\n        run: e\n", False),
    ("bad permission scope", "on: push\npermissions:\n  bogus: read\njobs:\n  a:\n    runs-on: x\n    steps:\n      - run: e\n", False),
    ("reusable call ok", "on: push\njobs:\n  a:\n    uses: o/r/.github/workflows/w.yml@v1\n", True),
    ("26 dispatch inputs exceed the limit", _dispatch_inputs(26), False),
    ("25 dispatch inputs is exactly at the limit", _dispatch_inputs(25), True),
    ("repo script after sub-path-only checkout", _subpath_job(""), False),
    ("repo script with working-directory", _subpath_job("        working-directory: b\n"), True),
    ("duplicate step key (#2192)", "on: push\njobs:\n  a:\n    runs-on: x\n    steps:\n      - run: e\n"
     "        working-directory: b\n        working-directory: b\n", False),
    ("duplicate job id", "on: push\njobs:\n  a:\n    runs-on: x\n    steps:\n      - run: e\n"
     "  a:\n    runs-on: y\n    steps:\n      - run: e\n", False),
    ("repo script with job default dir", _subpath_job("", "    defaults:\n      run:\n        working-directory: b\n"), True),
]


def self_test(as_json: bool = False) -> int:
    dest = sys.stderr if as_json else sys.stdout
    failures = 0
    failed_titles: list[str] = []
    for title, text, should_pass in _CASES:
        found = validate("<case>", text)
        ok = (not found) if should_pass else bool(found)
        print(f"  [{'ok  ' if ok else 'FAIL'}] {title}", file=dest)
        if not ok:
            failures += 1
            failed_titles.append(title)
            print(f"        expected {'clean' if should_pass else 'problems'}, got {found}", file=dest)
    total = len(_CASES)
    print(f"\n--self-test: {total - failures}/{total} passed", file=dest)
    if as_json:
        print(json.dumps({"ok": failures == 0, "mode": "self-test", "total": total, "passed": total - failures, "failures": failed_titles}, ensure_ascii=False, indent=2))
    return 0 if failures == 0 else 1


def main(argv: list[str]) -> int:
    as_json = "--json" in argv
    argv = [a for a in argv if a != "--json"]
    dest = sys.stderr if as_json else sys.stdout
    if "--self-test" in argv:
        return self_test(as_json=as_json)

    if "--check" in argv or len(argv) == 1:
        root = Path(__file__).resolve().parents[2]
        targets = sorted((root / ".github" / "workflows").glob("*.y*ml"))
        targets += sorted((root / ".github" / "actions").glob("*/action.y*ml"))
    else:
        targets = [Path(a) for a in argv[1:]]

    if not targets:
        print("ERROR: no workflow files found", file=sys.stderr)
        if as_json:
            print(json.dumps({"ok": False, "reason": "no workflow files found", "files": 0, "problems": ["no workflow files found"]}, ensure_ascii=False, indent=2))
        return 2

    problems: list[str] = []
    for path in targets:
        try:
            validator = validate_composite if path.name in ("action.yml", "action.yaml") else validate
            problems.extend(validator(str(path), path.read_text(encoding="utf-8")))
        except OSError as exc:
            problems.append(f"{path}: cannot read: {exc}")

    root = Path(__file__).resolve().parents[2]
    workflows = {}
    for path in targets:
        if path.parent.name == "workflows" and path.is_file():
            rel = path.resolve().relative_to(root).as_posix() if path.resolve().is_relative_to(root) else path.name
            workflows[rel] = path.read_text(encoding="utf-8")
    problems.extend(check_reusable_permissions(workflows))

    if problems:
        print(f"FAIL: {len(problems)} problem(s)", file=dest)
        for problem in problems:
            print(f"  - {problem}", file=dest)
        if as_json:
            print(json.dumps({"ok": False, "files": len(targets), "problems": problems}, ensure_ascii=False, indent=2))
        return 1

    print(f"OK: {len(targets)} workflow/action file(s) structured correctly", file=dest)
    if as_json:
        print(json.dumps({"ok": True, "files": len(targets), "problems": []}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
