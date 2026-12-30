#!/usr/bin/env python3
"""Base-refresh reuse: after main moves, re-run only what main's change can affect.

বাংলা — মালিকের নিয়ম (২০২৬-১২-১০): "সব সময় ফুল রিরান লাগে না, আবার চোখ বন্ধ করে রিবেজ করে মার্জও নিরাপদ নয়।"
PR-এর নিজের পরিবর্তন হুবহু একই (শুধু main merge/rebase) আর আগের head-এ **পূর্ণ** CI সবুজ — তখন প্রশ্ন একটাই:
main-এর নতুন পরিবর্তন (Δmain) কি PR-এর পরিবর্তনের (ΔPR) সাথে মিথস্ক্রিয়া করতে পারে?

  * পারে না (disjoint) → REUSE: আগের Heavy Test Battery + CodeQL প্রমাণ বহাল; সস্তা Tier-1 gate-গুলো (fatal,
    guardian, fast, runtime/dup, governance, edge) merged কোডে আবার চলে — এগুলোই "হালকা চেক"।
  * পারে / প্রমাণ অসম্পূর্ণ → FULL CI (fail-closed; অজানা কখনো reuse নয়)।

মিথস্ক্রিয়ার প্রমাণ (যেকোনো একটি = FULL):
  1. একই path দুদিকেই বদলেছে (rename-এর পুরনো নামসহ)।
  2. Δmain shared/core এলাকায়: dependency manifest/lock, CI/guard কোড, test infra (conftest, fixtures), config।
  3. Python import graph — ΔPR-এর কোনো ফাইল Δmain-এর module import করে, বা উল্টোটা (দুই দিকেই; relative
     import resolve; `core/` PYTHONPATH root ও `scripts/ci` sibling import-এর জন্য suffix alias)।
  4. Reference — একদিকের ফাইলের নাম (basename) অন্যদিকের বদলানো ফাইলের লেখায় আছে (JSON/YAML/doc/script path
     — import ছাড়া যে নির্ভরতা)।
  5. আকার/প্রমাণ-সীমা ছাড়ালে (API cap, binary/patch-হীন diff, parse ব্যর্থ) — প্রমাণ করা যায়নি → FULL।

এই module trusted base (main) থেকে চলে: resolve-execution-tier সিদ্ধান্ত নেয়, আর landing guard
(tiny_brain_pr_guard) একই `decide()` আবার চালিয়ে skipped Heavy/CodeQL স্বাধীনভাবে যাচাই করে।
"""
from __future__ import annotations

import argparse
import ast
import base64
import fnmatch
import json
import os
import posixpath
import re
import sys
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import quote

try:
    from pr_ci_runs import pr_runs, runs_path, tested_base as pr_ci_tested_base
except ImportError:  # pragma: no cover - package import path
    from .pr_ci_runs import pr_runs, runs_path, tested_base as pr_ci_tested_base

Api = Callable[[str], Any]

VERIFY_JOB = "PR Verification"
HEAVY_PREFIX = "Tier 2: Heavy Test Battery ("
CODEQL_PREFIX = "Analyze ("
#: বাংলা: GitHub compare API ৩০০ ফাইলে কাটে; আংশিক diff দিয়ে কখনো "disjoint" প্রমাণ নয়।
COMPARE_FILE_CAP = 300
MAX_PR_FILES = 100
MAX_MAIN_FILES = 150
MAX_CONTENT_READS = 200
MAX_RUNS_SCANNED = 10
#: বাংলা (governance fix C, ২০২৬-১২-১২): supremeai-public-এর হুবহু কপি — মনোরেপোর কোনো কোড/PR battery এটা চালায়
#: না (পাবলিক রিপোর নিজস্ব CI আগেই যাচাই করেছে)। শুধু এই ফোল্ডার ছোঁয়া PR-এ Heavy battery + CodeQL অর্থহীন খরচ।
MIRROR_PREFIX = "public-mirror/"

#: বাংলা: Δmain এগুলো ছুঁলে PR-এর পরীক্ষা পুরনো ধরা হয় — dependency/runtime, CI-guard কোড, test infra।
#: (#2094 C) আগে পুরো `scripts/ci/` আর পুরো `config/` global ছিল; মাপা ডেটায় ৪৫টি main commit-এর
#: ৩৪টি এই prefix ছুঁত, তাই প্রায় প্রতিটি PR-এ FULL হতো। এখন দুটোই ভেঙে **গেট-কোর** আলাদা করে
#: চেনা হয় (`is_guard_script` / `is_global_config`), বাকি স্ক্রিপ্ট/config সাধারণ import-graph +
#: reference নিয়মে বিচার হয়। workflow/action/constitution/codeql, `ops/lib/` ও test-infra
#: পুরোটা global-ই থাকে — guard নিজেই এগুলো পড়ে, তাই ওখানে ছাড় নেই।
SHARED_PREFIXES = (
    ".github/", "ops/lib/", "tests/fixtures/", "tests/data/", "tests/helpers/",
)

#: (#2094 C) `scripts/ci/`-এর যে অংশ global থাকবে — **গেট-কোর**।
#:  * নামেই গেট: `*_guard.py`, `*_guardian.py`, `*_gate.py`, `check_*.py`, `detect_*.py`, `audit_*.py`
#:    — `guard_inventory.py` শুধু এই নামগুলোই guard হিসেবে গোনে, তাই এটা হাতে-রক্ষিত তালিকা নয়।
#:  * landing/queue path নিজে: নিচের স্পষ্ট নামগুলো — এগুলো ছাড়া rank/reuse সিদ্ধান্তই চলে না,
#:    তাই এদের বদল কখনো "disjoint" হতে পারে না।
_GUARD_SUFFIXES = ("_guard.py", "_guardian.py", "_gate.py")
_GUARD_PREFIXES = ("check_", "detect_", "audit_")
_GLOBAL_SCRIPTS_CI = frozenset({
    "base_refresh_reuse.py",        # এই মুহূর্তের নিয়ম নিজেই (self-referential)
    "run_all_guards.py",            # গার্ড রোস্টার
    "gh_transport.py",              # প্রতিটি queue/landing API কলের ট্রান্সপোর্ট
    "landing_decision_compose.py",  # landing রায়ের কম্পোজিশন
    "pr_recovery_gate.py",          # recovery-মোডের রায়
    "tiny_brain_pr_guard.py",       # landing guard (একই `decide()` চালায়)
})

#: (#2094 C) `config/`-এ global থাকবে শুধু **গার্ড/CI যে config পড়ে**। বাকি config reference-নিয়মে
#: বিচার হবে (PR-এর লেখায় নাম থাকলে তবেই FULL)। `config/ci/` পুরোটা — সবই কোনো না কোনো
#: গেট/ব্রাঞ্চ-বাজেটের ইনপুট।
_GLOBAL_CONFIG_FILES = frozenset({
    "config/owner_approvers.json",             # approval/owner রায়ের SSOT
    "config/labels.yml",                       # লেবেল SSOT (label_* guard)
    "config/pr_pipeline_queue.yaml",           # queue shard/rank বিন্যাস
    "config/service_registry.yaml",            # deploy/পরিবেশ SSOT
    "config/openapi_parity_baseline.json",     # openapi parity গেটের baseline
    "config/openapi_operations_inventory.json",
})
_GLOBAL_CONFIG_PREFIXES = ("config/ci/",)
SHARED_BASENAMES = (
    "requirements*.txt", "requirements*.in", "constraints*.txt", "pyproject.toml", "setup.py", "setup.cfg",
    "poetry.lock", "uv.lock", "Pipfile", "Pipfile.lock", "package.json", "package-lock.json", "pnpm-lock.yaml",
    "yarn.lock", "tsconfig*.json", "Dockerfile*", "docker-compose*.yml", "docker-compose*.yaml", "conftest.py",
    "pytest.ini", "tox.ini", ".python-version", ".nvmrc", "Makefile", "sitecustomize.py", ".coveragerc",
    "ruff.toml", ".pre-commit-config.yaml", "vitest.config.*", "jest.config.*", ".env.example",
)
#: বাংলা: import alias-এর source root (PYTHONPATH=.:core; scripts/ci-তে sibling import)।
# বাংলা মন্তব্য (#2631): মৃত core/|src/|scripts/ রুট → লাইভ apps/* রুট (pytest.ini pythonpath = . apps apps/core অনুযায়ী)।
# বাংলা মন্তব্য: "apps/" root-ও যোগ — PYTHONPATH-এ apps/ থাকায় `core.billing.*` /
# `gateway.services.*` top-level import হিসেবে আসে (নইলে সেই import মিস হয়ে FULL দরকারি PR reuse পেয়ে যেত)।
SOURCE_ROOTS = ("apps/", "apps/core/", "apps/gateway/", "apps/browser/", "ops/ci/", "ops/lib/")
#: বাংলা: এত সাধারণ নাম যে reference-মিল অর্থহীন শব্দ-মিল হতো।
GENERIC_BASENAMES = {"__init__.py", "README.md", "index.ts", "index.js", "main.py", "app.py", "utils.py"}
MIN_REFERENCE_LEN = 6


class Unproven(Exception):
    """বাংলা: reuse প্রমাণ করা গেল না — FULL CI (কারণসহ)।"""


# ── pure classification ────────────────────────────────────────────────────────────────────


def _paths(files: Iterable[dict]) -> set[str]:
    out: set[str] = set()
    for item in files:
        for key in ("filename", "previous_filename"):
            if item.get(key):
                out.add(str(item[key]))
    return out


def is_guard_script(name: str) -> bool:
    """বাংলা: `scripts/ci`-এর basename কি গেট-কোর? (নামভিত্তিক — হাতে-রক্ষিত তালিকা নয়)।"""
    return name in _GLOBAL_SCRIPTS_CI or name.endswith(_GUARD_SUFFIXES) or name.startswith(_GUARD_PREFIXES)


def is_global_config(path: str) -> bool:
    """বাংলা: `config/`-এর এই ফাইলটি কি গার্ড/CI নিজেই পড়ে? (তবেই global)।"""
    return path in _GLOBAL_CONFIG_FILES or path.startswith(_GLOBAL_CONFIG_PREFIXES)


def is_shared(path: str) -> bool:
    """বাংলা: Δmain-এর এই path কি PR-নির্বিশেষে সবাইকে FULL করতে বাধ্য করে?

    (#2094 C) আগে `scripts/ci/` আর `config/` পুরোটা global ছিল — এখন শুধু গেট-কোর
    (নামভিত্তিক) আর গার্ড-পঠিত config। বাকি সব একই fail-closed পথেই থাকে: overlap,
    import-graph ও reference নিয়ম হুবহু অপরিবর্তিত — অপ্রমাণিত কিছুই reuse হয় না।
    """
    name = posixpath.basename(path)
    if path.startswith("ops/ci/"):
        return is_guard_script(name)
    if path.startswith("config/"):
        return is_global_config(path)
    return path.startswith(SHARED_PREFIXES) or any(fnmatch.fnmatch(name, pat) for pat in SHARED_BASENAMES)


def module_aliases(path: str) -> set[str]:
    """বাংলা: একটি .py path যে নামে import হতে পারে — পূর্ণ dotted নাম + source-root-আপেক্ষিক নাম।"""
    if not path.endswith(".py"):
        return set()
    names = {path}
    for root in SOURCE_ROOTS:
        if path.startswith(root):
            names.add(path[len(root):])
    out = set()
    for name in names:
        parts = name[:-3].split("/")
        if parts[-1] == "__init__":
            parts = parts[:-1]
        if parts and all(p.isidentifier() for p in parts):
            out.add(".".join(parts))
    return out


def imported_names(path: str, source: str) -> set[str]:
    """বাংলা: ফাইলের সব import (relative resolve-সহ)। parse না হলে Unproven — অনুমান নয়।"""
    try:
        tree = ast.parse(source, filename=path)
    except (SyntaxError, ValueError) as exc:
        raise Unproven(f"unparseable:{path}") from exc
    package = path[:-3].split("/")[:-1] if path.endswith(".py") else []
    if path.endswith("/__init__.py"):
        package = path[: -len("/__init__.py")].split("/")
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package[: len(package) - (node.level - 1)] if node.level - 1 <= len(package) else []
                module = ".".join([*base, *(node.module.split(".") if node.module else [])])
                # বাংলা: পূর্ণ dotted নামে resolve — module_aliases-এ পূর্ণ নাম সবসময় থাকে, তাই এটাই যথেষ্ট।
                names.update(m for m in {module, *(f"{module}.{a.name}" for a in node.names)} if m)
            elif node.module:
                names.add(node.module)
                names.update(f"{node.module}.{a.name}" for a in node.names)
    return names


def _import_hit(imports: set[str], modules: set[str]) -> str | None:
    for imp in sorted(imports):
        for mod in sorted(modules):
            if imp == mod or imp.startswith(mod + ".") or mod.startswith(imp + "."):
                return f"{imp}~{mod}"
    return None


def _references(text: str, names: Iterable[str]) -> str | None:
    for path in sorted(names):
        name = posixpath.basename(path)
        if len(name) < MIN_REFERENCE_LEN or name in GENERIC_BASENAMES:
            continue
        if re.search(r"(?<![\w.-])" + re.escape(name) + r"(?![\w-])", text):
            return name
    return None


def classify(pr_files: list[dict], main_files: list[dict], contents: dict[str, str | None],
             *, shared_rule: bool = True) -> tuple[bool, str]:
    """বাংলা: (reuse?, কারণ)। `contents[path]` = PR-ফাইল head-এ / main-ফাইল নতুন base-এ (None = মুছে গেছে)।
    `shared_rule=False` (failed_pr_retry): shared ফোল্ডার একা কারণ নয় — শুধু overlap/import/reference।"""
    try:
        pr_paths, main_paths = _paths(pr_files), _paths(main_files)
        if not main_paths:
            return True, "main_unchanged"
        if overlap := sorted(pr_paths & main_paths):
            return False, f"overlap:{overlap[0]}"
        if shared_rule and (shared := sorted(p for p in main_paths if is_shared(p))):
            return False, f"shared:{shared[0]}"
        pr_modules = set().union(*(module_aliases(p) for p in pr_paths))
        main_modules = set().union(*(module_aliases(p) for p in main_paths))
        for side, own, other_paths, other_modules in (
            ("pr", pr_files, main_paths, main_modules), ("main", main_files, pr_paths, pr_modules),
        ):
            for item in own:
                path = str(item["filename"])
                text = contents.get(path)
                if text is None:
                    if item.get("status") != "removed":
                        raise Unproven(f"content_unavailable:{path}")
                    continue
                if path.endswith(".py") and (hit := _import_hit(imported_names(path, text), other_modules)):
                    return False, f"import:{side}:{path}:{hit}"
                if name := _references(text, other_paths):
                    return False, f"reference:{side}:{path}->{name}"
        return True, "disjoint"
    except Unproven as exc:
        return False, f"unproven:{exc}"


def patch_print(files: list[dict]) -> frozenset | None:
    """বাংলা: PR-এর নিজস্ব পরিবর্তনের হুবহু ছাপ (সব ফাইল, +/- লাইনের multiset); patch-হীন diff = None।"""
    prints = set()
    for item in files:
        patch = item.get("patch")
        if patch is None and item.get("changes"):
            return None
        lines = sorted(line for line in (patch or "").splitlines()
                       if line[:1] in "+-" and not line.startswith(("+++", "---")))
        prints.add((item.get("filename"), item.get("previous_filename"), item.get("status"), tuple(lines)))
    return frozenset(prints)


# ── evidence gathering (GitHub API) ────────────────────────────────────────────────────────


def _compare(repo: str, base: str, head: str, api: Api) -> list[dict]:
    data = api(f"repos/{repo}/compare/{base}...{head}?per_page={COMPARE_FILE_CAP}")
    files = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files, list) or len(files) >= COMPARE_FILE_CAP:
        raise Unproven(f"compare_incomplete:{base[:8]}...{head[:8]}")
    return files


def _fully_verified(jobs: list[dict]) -> bool:
    """বাংলা: সত্যিকারের পূর্ণ run — PR Verification + প্রতিটি Heavy shard + CodeQL সফল (skipped নয়, তাই
    reuse-এর reuse কখনো নয়: reuse run-এ Heavy/CodeQL skipped)।"""
    def ok(prefix: str) -> bool:
        matching = [j for j in jobs if str(j.get("name") or "").startswith(prefix)]
        return bool(matching) and all(j.get("conclusion") == "success" for j in matching)
    # বাংলা: Heavy-র শুধু একটা tier চলে (Render/Emergency সাধারণত skipped)। যে tier চলেছে তার প্রতিটি
    # shard সফল হতে হবে, আর অন্তত একটা tier চলতে হবে — অর্ধেক-চলা tier বা সব-skipped কখনো প্রমাণ নয়।
    tiers: dict[str, list[str]] = {}
    for j in jobs:
        name = str(j.get("name") or "")
        if name.startswith(HEAVY_PREFIX):
            tiers.setdefault(name.split(")", 1)[0], []).append(str(j.get("conclusion")))
    ran = [states for states in tiers.values() if any(s != "skipped" for s in states)]
    heavy_ok = bool(ran) and all(s == "success" for states in ran for s in states)
    return ok(VERIFY_JOB) and heavy_ok and ok(CODEQL_PREFIX)


def verified_runs(repo: str, branch: str, head_sha: str, api: Api):
    """বাংলা: একই branch-এর অন্য head-এর সম্পূর্ণ-যাচাইকৃত run, নতুন থেকে পুরনো (সর্বোচ্চ MAX_RUNS_SCANNED)।"""
    # বাংলা (#2220 ধাপ ৪খ): PR CI = dispatch (`PR CI #`) বা পুরনো pull_request run — `pr_ci_runs` সংজ্ঞা
    runs = api(runs_path(repo, branch=branch, status="completed", per_page=MAX_RUNS_SCANNED))
    for run in pr_runs(runs)[:MAX_RUNS_SCANNED]:
        if run.get("head_sha") == head_sha or run.get("conclusion") != "success":
            continue
        jobs = api(f"repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100")
        if _fully_verified((jobs or {}).get("jobs") or []):
            yield run


def _content(repo: str, path: str, ref: str, api: Api) -> str | None:
    data = api(f"repos/{repo}/contents/{quote(path)}?ref={ref}")
    if not isinstance(data, dict) or data.get("encoding") != "base64" or data.get("content") is None:
        raise Unproven(f"content_unavailable:{path}")
    try:
        return base64.b64decode(data["content"]).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return ""  # বাংলা: binary — import/reference বহন করে না; path-overlap আগেই যাচাই হয়েছে


def mirror_only(files: list[dict], changed_files: int) -> bool:
    """বাংলা: PR-এর *প্রতিটি* path (rename-এর পুরনো নামসহ) `public-mirror/`-এর ভেতরে, আর compare-এর তালিকা
    PR-এর `changed_files`-এর সমান (কাটা তালিকা দিয়ে কখনো প্রমাণ নয়)। খালি PR mirror নয়।"""
    return bool(files) and len(files) == changed_files and all(p.startswith(MIRROR_PREFIX) for p in _paths(files))


def decide(repo: str, number: int, head_sha: str, base_sha: str, *, api: Api) -> dict:
    """বাংলা: {"reuse": bool, "reason": str, ...}। যেকোনো প্রমাণ-ঘাটতি = reuse False।"""
    try:
        pr = api(f"repos/{repo}/pulls/{number}")
        if (pr.get("head") or {}).get("sha") != head_sha or (pr.get("base") or {}).get("sha") != base_sha:
            return {"reuse": False, "reason": "candidate_not_current"}
        changed = pr.get("changed_files")
        pr_now: list[dict] | None = None
        if isinstance(changed, int) and 0 < changed < COMPARE_FILE_CAP:
            # বাংলা (fix C): mirror-only PR — আগের সবুজ run লাগে না; landing guard একই প্রমাণ আবার নেয়।
            pr_now = _compare(repo, base_sha, head_sha, api)
            if mirror_only(pr_now, changed):
                return {"reuse": True, "reason": "mirror_only", "files": changed}
        if not isinstance(changed, int) or changed > MAX_PR_FILES:
            return {"reuse": False, "reason": "pr_too_large_to_prove"}
        if pr_now is None:
            pr_now = _compare(repo, base_sha, head_sha, api)
        now = patch_print(pr_now)
        source, seen = None, False
        # বাংলা: branch পুনঃব্যবহৃত হতে পারে (#2057 → #2062 একই branch) — সবচেয়ে নতুন সবুজ run নয়, বরং
        # সবচেয়ে নতুন যেটার PR-patch হুবহু এক। কোনোটা না মিললে full CI।
        for run in verified_runs(repo, str((pr.get("head") or {}).get("ref") or ""), head_sha, api):
            seen = True
            if now is not None and patch_print(_compare(repo, base_sha, str(run["head_sha"]), api)) == now:
                source = run
                break
        if source is None:
            reason = "pr_changes_differ_from_verified_head" if seen else "no_fully_verified_previous_head"
            return {"reuse": False, "reason": reason}
        src_head = str(source["head_sha"])
        main_files = _compare(repo, src_head, base_sha, api)
        if len(main_files) > MAX_MAIN_FILES:
            return {"reuse": False, "reason": "main_delta_too_large_to_prove"}
        contents: dict[str, str | None] = {}
        wanted = [(f, head_sha) for f in pr_now] + [(f, base_sha) for f in main_files]
        if len(wanted) > MAX_CONTENT_READS:
            return {"reuse": False, "reason": "too_many_files_to_prove"}
        if main_files:
            for item, ref in wanted:
                if item.get("status") != "removed":
                    contents[str(item["filename"])] = _content(repo, str(item["filename"]), ref, api)
        reuse, reason = classify(pr_now, main_files, contents)
        return {"reuse": reuse, "reason": reason, "source_run": source["id"], "source_head": src_head,
                "main_files": len(main_files)}
    except Unproven as exc:
        return {"reuse": False, "reason": f"unproven:{exc}"}
    except Exception as exc:  # noqa: BLE001 - any evidence failure means full CI, never a skipped test
        return {"reuse": False, "reason": f"evidence_unavailable:{type(exc).__name__}"}


def _tested_base(repo: str, number: int, head_sha: str, api: Api) -> str:
    """বাংলা: এই head-এর সর্বশেষ সফল `PR Verification` যে base-এর বিপরীতে চলেছিল।

    pull_request run-এ payload-এর `pull_requests`; PR-mode dispatch run-এ সেটা খালি, তাই resolve-tier-এ
    `pr_run_context`-এর `PR CI context … base=<sha>` notice (merge commit-এর প্রথম parent) — `pr_ci_runs.tested_base`।
    """
    runs = api(runs_path(repo, head_sha=head_sha, status="completed", per_page=MAX_RUNS_SCANNED))
    for run in pr_runs(runs, None, head_sha)[:MAX_RUNS_SCANNED]:  # বাংলা: অন্য PR-এর run = base অজানা, বাদ নয়
        jobs = (api(f"repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100") or {}).get("jobs") or []
        if not any(j.get("name") == VERIFY_JOB and j.get("conclusion") == "success" for j in jobs):
            continue
        base = pr_ci_tested_base(repo, run, jobs, number, api=api)
        if base:
            return base
        raise Unproven("tested_base_unknown")  # বাংলা: সবুজ run আছে কিন্তু base অজানা — অনুমান নয়
    raise Unproven("no_verified_run_for_head")


def evidence_current(repo: str, number: int, head_sha: str, main_sha: str, *, api: Api) -> dict:
    """বাংলা (#2094 F): একই head-এর সবুজ প্রমাণ কি **এখনকার** main-এর বিপরীতে বৈধ? (follower auto-drain-এর জন্য)

    branch protection strict নয় — CLEAN মানে up-to-date নয়। তাই সরাসরি merge-এর আগে: যাচাই-base == main
    হলে বৈধ; নইলে Δmain (যাচাই-base → main) বনাম ΔPR একই `classify()` নিয়মে — disjoint হলেই বৈধ।
    অন্য সব ক্ষেত্রে (মিথস্ক্রিয়া/প্রমাণ-ঘাটতি) {"current": False} — drain নয়, PR নিজের Rank-1 landing পথে যায়।
    """
    try:
        tested = _tested_base(repo, number, head_sha, api)
        if tested == main_sha:
            return {"current": True, "reason": "tested_on_current_main"}
        pr_files = _compare(repo, main_sha, head_sha, api)
        main_files = _compare(repo, tested, main_sha, api)
        if len(pr_files) > MAX_PR_FILES or len(main_files) > MAX_MAIN_FILES:
            return {"current": False, "reason": "delta_too_large_to_prove"}
        wanted = [(f, head_sha) for f in pr_files] + [(f, main_sha) for f in main_files]
        if len(wanted) > MAX_CONTENT_READS:
            return {"current": False, "reason": "too_many_files_to_prove"}
        contents = {str(f["filename"]): _content(repo, str(f["filename"]), ref, api)
                    for f, ref in wanted if f.get("status") != "removed"}
        ok, reason = classify(pr_files, main_files, contents)
        return {"current": ok, "reason": reason, "tested_base": tested, "main_files": len(main_files)}
    except Unproven as exc:
        return {"current": False, "reason": f"unproven:{exc}"}
    except Exception as exc:  # noqa: BLE001 - evidence failure means "not proven current", never a merge
        return {"current": False, "reason": f"evidence_unavailable:{type(exc).__name__}"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=os.getenv("GITHUB_REPOSITORY", "Supremeai-bd/supremeai"))
    parser.add_argument("--pr", type=int, required=True)
    parser.add_argument("--head-sha", required=True)
    parser.add_argument("--base-sha", required=True)
    args = parser.parse_args(argv)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from gh_transport import queue_gh  # noqa: E402 - standalone sibling import

    result = decide(args.repo, args.pr, args.head_sha, args.base_sha,
                    api=lambda endpoint: json.loads(queue_gh(["api", endpoint], attempts=3)))
    print(json.dumps(result))
    if out := os.getenv("GITHUB_OUTPUT"):
        with open(out, "a", encoding="utf-8") as stream:
            stream.write(f"reuse_mode={'true' if result['reuse'] else 'false'}\n")
            stream.write(f"reuse_source_run={result.get('source_run', '')}\n")
    if summary := os.getenv("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as stream:
            verdict = "REUSE — Heavy/CodeQL প্রমাণ বহাল, Tier-1 আবার চলছে" if result["reuse"] else "FULL CI"
            stream.write(f"## Base-refresh: {verdict}\n\n`{result['reason']}`"
                         f"{' (source run ' + str(result['source_run']) + ')' if result.get('source_run') else ''}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
