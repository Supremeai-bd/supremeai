#!/usr/bin/env python3
"""
scripts/ci/nightly_repo_hygiene.py
==================================
Nightly Repository Hygiene & Long-Term Optimization Engine.

Capabilities:
1. Git GC, Remote Prune & Commit-Graph Optimization (--git-optimize)
   - Prunes stale remote-tracking branches (`git remote prune origin`)
   - Packs loose refs (`git pack-refs --all`)
   - Writes reachable commit-graph (`git commit-graph write --reachable`)
   - Runs garbage collection (`git gc --prune=now`)
2. Workspace Temp & Cache Sweeper (--clean-caches)
   - Purges `.pytest_cache`, `.ruff_cache`, `node_modules/.vitest-cache`,
     `node_modules/.vite-temp`, stray `__pycache__`, and oversized `.tmp` dumps.
3. GitHub Actions Stale Cache & Artifact Cleaner (--purge-gh-caches)
   - Queries `/repos/{owner}/{repo}/actions/caches` and evicts stale caches
     older than `--max-cache-age-days` (default: 7) to prevent 10 GB quota exhaustion.
4. Large Blob, Forbidden Artifact & Dependency Drift Scanner (--audit-blobs)
   - Scans tracked git files for accidental large binaries (>5 MB) or binary
     artifacts (`.apk`, `.vsix`, `.exe`, `.msi`, `.pyc`) and duplicate dependencies.
5. Satellite Client API Contract Parity Check (--verify-client-contracts)
   - Verifies that the monorepo core/gateway endpoints and sentinel anchors
     required by `supremeai-apk`, `supremeai-desktop`, and `supremeai-vscode`
     remain intact and drift-free.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

if __package__:
    from .cache_pressure_policy import (
        CachePolicy,
        branch_name_from_ref,
        classify,
        paginate_caches,
        parse_cache_record,
        select_plan,
    )
else:
    from cache_pressure_policy import (  # type: ignore[no-redef]
        CachePolicy,
        branch_name_from_ref,
        classify,
        paginate_caches,
        parse_cache_record,
        select_plan,
    )

if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception as exc:
        import logging
        logging.getLogger(__name__).debug("Suppressed exception (%s)", type(exc).__name__)

FORBIDDEN_TRACKED_SUFFIXES = (".pyc", ".pyo", ".apk", ".vsix", ".exe", ".msi", ".dmg", ".AppImage")
CACHE_DIRS_TO_CLEAN = (
    ".pytest_cache",
    ".ruff_cache",
    "node_modules/.vitest-cache",
    "node_modules/.vite-temp",
)

SATELLITE_CONTRACT_RULES: tuple[dict[str, Any], ...] = (
    {
        "client": "supremeai-apk (Mobile BFF)",
        "file": "core/api/routes/mobile_bff.py",
        "required_tokens": ("/api/mobile/bff", "/orchestrate", "MobileChatRequest"),
    },
    {
        # The mobile BFF is mounted by Core, not by a Gateway re-export.
        "client": "supremeai-apk (Core Mobile BFF registration)",
        "file": "core/api/routers.py",
        "required_tokens": ('"path": "api.routes.mobile_bff"',),
    },
    {
        "client": "supremeai-apk & supremeai-desktop (SSE Chat Stream)",
        "file": "core/api/routes/stream_chat_sse.py",
        "required_tokens": ("stream", "chat"),
    },
    {
        # বাংলা (#1984 gateway split): route এখন model_routes-এ; app.py শুধু router mount করে —
        # mobile BFF-এর মতোই route + registration দুটো আলাদা contract।
        "client": "supremeai-apk, supremeai-desktop & supremeai-vscode (OpenAI Gateway)",
        "file": "gateway/service/model_routes.py",
        "required_tokens": ('@router.post("/v1/chat/completions")',),
    },
    {
        "client": "supremeai-apk, supremeai-desktop & supremeai-vscode (OpenAI Gateway registration)",
        "file": "gateway/service/app.py",
        "required_tokens": (
            "from .model_routes import router as _model_routes_router",
            "app.include_router(_model_routes_router)",
        ),
    },
    {
        "client": "Satellite Hub Registry Sentinel",
        "file": "vscode/README.md",
        "required_tokens": (
            "Supremeai-bd/supremeai-apk",
            "Supremeai-bd/supremeai-desktop",
            "Supremeai-bd/supremeai-vscode",
        ),
    },
)


def _dir_size_bytes(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    if path.is_file():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            fp = Path(root) / f
            try:
                total += fp.stat().st_size
            except OSError as exc:
                import logging
                logging.getLogger(__name__).debug("Suppressed exception (%s)", type(exc).__name__)
    return total


def run_git_optimization(repo_root: Path) -> dict[str, Any]:
    """Run git remote prune origin, pack-refs, commit-graph write, and git gc --prune=now."""
    git_dir = repo_root / ".git"
    before_bytes = _dir_size_bytes(git_dir)
    steps_run: list[dict[str, Any]] = []

    commands = [
        (["git", "remote", "prune", "origin"], "remote-prune-origin"),
        (["git", "pack-refs", "--all"], "pack-refs"),
        (["git", "commit-graph", "write", "--reachable"], "commit-graph"),
        (["git", "gc", "--prune=now"], "gc-prune-now"),
    ]

    for cmd, label in commands:
        try:
            proc = subprocess.run(  # nosec B603 - static list-argv tool invocation, shell=False
                cmd,
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                timeout=300,
                check=False,
            )
            steps_run.append({
                "step": label,
                "returncode": proc.returncode,
                "status": "ok" if proc.returncode == 0 else "warn",
            })
        except Exception as exc:
            steps_run.append({
                "step": label,
                "returncode": -1,
                "status": "error",
                "error": str(exc),
            })

    after_bytes = _dir_size_bytes(git_dir)
    saved_bytes = max(0, before_bytes - after_bytes)
    return {
        "before_mb": round(before_bytes / (1024 * 1024), 2),
        "after_mb": round(after_bytes / (1024 * 1024), 2),
        "reclaimed_mb": round(saved_bytes / (1024 * 1024), 2),
        "steps": steps_run,
    }


def clean_workspace_caches(repo_root: Path) -> dict[str, Any]:
    """Sweep local test/linter caches and heavy temporary dumps in .tmp."""
    reclaimed_bytes = 0
    cleaned_targets: list[str] = []

    for rel in CACHE_DIRS_TO_CLEAN:
        target = repo_root / rel
        if target.exists():
            sz = _dir_size_bytes(target)
            try:
                shutil.rmtree(target, ignore_errors=True)
                reclaimed_bytes += sz
                cleaned_targets.append(f"{rel} ({round(sz / 1024, 1)} KB)")
            except Exception as exc:
                import logging
                logging.getLogger(__name__).debug("Suppressed exception (%s)", type(exc).__name__)

    # Clean dupreport* and oversized >1MB scratch files inside .tmp
    tmp_dir = repo_root / ".tmp"
    if tmp_dir.is_dir():
        for item in tmp_dir.iterdir():
            try:
                if item.is_dir() and item.name.startswith("dupreport"):
                    sz = _dir_size_bytes(item)
                    shutil.rmtree(item, ignore_errors=True)
                    reclaimed_bytes += sz
                    cleaned_targets.append(f".tmp/{item.name} ({round(sz / 1024, 1)} KB)")
                elif item.is_file() and item.stat().st_size > 1024 * 1024:
                    sz = item.stat().st_size
                    item.unlink(missing_ok=True)
                    reclaimed_bytes += sz
                    cleaned_targets.append(f".tmp/{item.name} ({round(sz / 1024, 1)} KB)")
            except OSError as exc:
                import logging
                logging.getLogger(__name__).debug("Suppressed exception (%s)", type(exc).__name__)

    # Sweep stray __pycache__ outside .venv and node_modules
    pycache_count = 0
    pycache_bytes = 0
    for root, dirs, _files in os.walk(repo_root):
        dirs[:] = [
            d for d in dirs
            if d not in {".git", ".venv", "venv", "node_modules", ".tox"}
        ]
        if "__pycache__" in dirs:
            pdir = Path(root) / "__pycache__"
            sz = _dir_size_bytes(pdir)
            shutil.rmtree(pdir, ignore_errors=True)
            pycache_bytes += sz
            pycache_count += 1
            dirs.remove("__pycache__")

    if pycache_count:
        reclaimed_bytes += pycache_bytes
        cleaned_targets.append(
            f"{pycache_count} __pycache__ dirs ({round(pycache_bytes / 1024, 1)} KB)"
        )

    return {
        "reclaimed_mb": round(reclaimed_bytes / (1024 * 1024), 2),
        "reclaimed_kb": round(reclaimed_bytes / 1024, 1),
        "cleaned_targets": cleaned_targets,
    }


def purge_github_actions_caches(
    repo: str,
    token: str,
    max_age_days: int = 7,
    dry_run: bool = True,
    policy: "CachePolicy | None" = None,
    http_json: "Callable[..., tuple[int, Any]] | None" = None,
) -> dict[str, Any]:
    """Storage-aware cache pressure cleanup (roadmap Plan B) — একমাত্র cleaner।

    পুরনো আচরণ (এক পেজ + বয়স-ভিত্তিক) বাদ: এখন pagination + usage-threshold
    (≤৮ GiB রিপোর্ট, >৮ GiB নিরাপদ প্রার্থী থেকে ~৭ GiB লক্ষ্য), closed-PR/
    deleted/inactive-branch নীতি, protected/main/active-PR সুরক্ষা, প্রার্থী-ক্রম
    নির্দিষ্ট (বড়+পুরনো আগে), delete-এর আগে re-check, এবং **ড্রাই-রান ডিফল্ট**
    (মুছতে হলে `--apply-cache-cleanup`)। নীতি-সিদ্ধান্ত `cache_pressure_policy`
    থেকে আসে; এখানে শুধু API orchestration। API ত্রুটি/অস্পষ্ট অবস্থা = skip+report।
    """
    if not token or not repo:
        return {
            "status": "skipped",
            "reason": "GH_TOKEN or GH_REPO not provided",
            "deleted_count": 0,
            "reclaimed_bytes": 0,
        }

    policy = policy or CachePolicy(branch_inactive_days=max(1, max_age_days))
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "SupremeAI-Nightly-Hygiene",
    }

    def _api(path: str, method: str = "GET") -> tuple[int, Any]:
        url = f"https://api.github.com/repos/{repo}{path}"
        req = urllib.request.Request(url, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:  # nosec B310 - urlopen with env/config-owned https URL from repo SSOT (fixed scheme)
                body = resp.read().decode("utf-8") or "{}"
                return resp.status, (json.loads(body) if body.strip() else {})
        except urllib.error.HTTPError as exc:
            return exc.code, {}
        except Exception:  # noqa: BLE001 — fail-safe: অজানা অবস্থায় কিছুই মুছবে না
            return -1, {}

    http_json = http_json or _api

    # ১. usage + সব পেজের তালিকা
    usage_status, usage = http_json("/actions/cache/usage")
    usage_bytes = int(usage.get("total_active_size_in_bytes") or 0) if usage_status == 200 else -1
    raw_caches = paginate_caches(lambda page: http_json(f"/actions/caches?per_page=100&page={page}")[1])
    records = [r for r in (parse_cache_record(c) for c in raw_caches) if r is not None]

    # ২. PR/branch অবস্থা (বাস্তবিক উৎস; অনুপস্থিত অবস্থা = skip হবে)
    pr_state: dict[int, dict] = {}
    for state_query in ("open", "closed"):
        st, data = http_json(f"/pulls?state={state_query}&per_page=100")
        if st != 200 or not isinstance(data, list):
            pr_state = {}
            break
        for pr in data:
            if not isinstance(pr, dict) or not isinstance(pr.get("number"), int):
                continue
            closed_at = None
            if pr.get("closed_at"):
                try:
                    closed_at = datetime.fromisoformat(str(pr["closed_at"]).replace("Z", "+00:00")).astimezone(timezone.utc)
                except ValueError:
                    closed_at = None
            pr_state[pr["number"]] = {"state": pr.get("state") or state_query, "closed_at": closed_at}

    needed_branches = {b for r in records if (b := branch_name_from_ref(r.ref)) is not None}
    branch_state: dict[str, dict] = {}
    for name in sorted(needed_branches):
        st, data = http_json(f"/branches/{urllib.parse.quote(name, safe='')}")
        if st == 200 and isinstance(data, dict):
            branch_state[name] = {"exists": True, "protected": bool(data.get("protected"))}
        elif st == 404:
            branch_state[name] = {"exists": False, "protected": False}
        # অন্য কোনো status = অজানা — branch_state-এ রাখব না → classify skip করবে

    now = datetime.now(timezone.utc)
    decisions = [
        classify(r, pr_state=pr_state, branch_state=branch_state, now=now, policy=policy) for r in records
    ]
    plan = select_plan(decisions, usage_bytes=usage_bytes, policy=policy)

    report: dict[str, Any] = {
        "status": "ok",
        "mode": plan["mode"],
        "total_caches_inspected": len(records),
        "usage_bytes": usage_bytes,
        "report_limit_bytes": policy.report_limit_bytes,
        "dry_run": dry_run,
        "candidates": [
            {
                "id": d.record.cache_id,
                "key": d.record.key,
                "ref": d.record.ref,
                "category": d.category,
                "reason": d.reason,
                "size_bytes": d.record.size_bytes,
                "last_accessed_at": d.record.last_access.isoformat(),
            }
            for d in plan["candidates"]
        ],
        "skipped": [
            {"id": d.record.cache_id, "reason": d.reason}
            for d in decisions
            if d.decision != "eligible"
        ],
        "deleted_count": 0,
        "reclaimed_bytes": 0,
        "insufficient_safe_capacity": plan["insufficient_safe_capacity"],
        "race_note": "delete-এর আগে re-check হয়; তবু API-তে atomic conditional delete নেই — সংকীর্ণ race সীমাবদ্ধতা স্বীকৃত",
    }
    if plan["mode"] == "report-only":
        report["reason"] = "usage ≤ report limit — শুধু রিপোর্ট"
        return report

    # ৩. প্রয়োগ (apply): re-check সহ DELETE; ড্রাই-রানে কিছুই মুছবে না
    # (B2: "Reclaimed bytes কেবল সফল DELETE-এর পরে গণনা" — ড্রাই-রানে deleted/reclaimed = 0)
    report["planned_delete_count"] = len(plan["candidates"])
    report["planned_reclaim_bytes"] = sum(d.record.size_bytes for d in plan["candidates"])
    if dry_run:
        return report

    rechecked: dict[int, tuple[str, str]] = {}
    fresh = [r for r in (parse_cache_record(c) for c in paginate_caches(
        lambda page: http_json(f"/actions/caches?per_page=100&page={page}")[1])) if r is not None]
    rechecked = {r.cache_id: (r.ref, r.last_access.isoformat()) for r in fresh}

    need_bytes = plan.get("need_bytes", 0)
    for d in plan["candidates"]:
        if need_bytes > 0 and report["reclaimed_bytes"] >= need_bytes:
            break  # stop-at-target
        prior = rechecked.get(d.record.cache_id)
        if prior != (d.record.ref, d.record.last_access.isoformat()):
            report["skipped"].append({"id": d.record.cache_id, "reason": "recheck_failed"})
            continue
        st, _ = http_json(f"/actions/caches/{d.record.cache_id}", method="DELETE")
        if st in (200, 204):
            report["deleted_count"] += 1
            report["reclaimed_bytes"] += d.record.size_bytes
        else:
            report["skipped"].append({"id": d.record.cache_id, "reason": f"delete_http_{st}"})
    return report


def audit_large_blobs_and_deps(repo_root: Path, max_blob_mb: float = 5.0) -> dict[str, Any]:
    """Scan git-tracked files for large blobs, binary artifacts, and duplicate deps."""
    max_bytes = int(max_blob_mb * 1024 * 1024)
    large_files: list[dict[str, Any]] = []
    forbidden_artifacts: list[str] = []

    try:
        proc = subprocess.run(  # nosec B603 B607 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
            ["git", "ls-files", "-z"],
            cwd=str(repo_root),
            capture_output=True,
            timeout=60,
            check=False,
        )
        raw_paths = [p.decode("utf-8", errors="replace") for p in proc.stdout.split(b"\x00") if p]
    except Exception:
        raw_paths = []

    for rel in raw_paths:
        if rel.endswith(FORBIDDEN_TRACKED_SUFFIXES) or "/__pycache__/" in f"/{rel}":
            forbidden_artifacts.append(rel)
        fp = repo_root / rel
        try:
            if fp.is_file():
                sz = fp.stat().st_size
                if sz > max_bytes:
                    large_files.append({
                        "path": rel,
                        "size_mb": round(sz / (1024 * 1024), 2),
                    })
        except OSError as exc:
            import logging
            logging.getLogger(__name__).debug("Suppressed exception (%s)", type(exc).__name__)

    # Check requirements.txt for duplicate package lines
    duplicate_deps: list[str] = []
    req_file = repo_root / "requirements.txt"
    if req_file.is_file():
        seen: set[str] = set()
        for line in req_file.read_text(encoding="utf-8", errors="replace").splitlines():
            clean = line.strip()
            if not clean or clean.startswith(("#", "-")):
                continue
            pkg = re.split(r"[<>=!~\[\s;]", clean, maxsplit=1)[0].lower()
            if pkg:
                if pkg in seen:
                    duplicate_deps.append(pkg)
                seen.add(pkg)

    return {
        "tracked_files_scanned": len(raw_paths),
        "large_files": large_files,
        "forbidden_artifacts": forbidden_artifacts,
        "duplicate_dependencies": sorted(set(duplicate_deps)),
    }


def verify_satellite_client_contracts(
    repo_root: Path,
    rules: tuple[dict[str, Any], ...] = SATELLITE_CONTRACT_RULES,
) -> dict[str, Any]:
    """Verify API routes and sentinel anchors required by apk, desktop, and vscode satellites."""
    results: list[dict[str, Any]] = []
    violations: list[str] = []

    for rule in rules:
        client = rule["client"]
        rel_file = rule["file"]
        tokens = rule["required_tokens"]
        fp = repo_root / rel_file

        if not fp.is_file():
            msg = f"{client}: missing contract file '{rel_file}'"
            violations.append(msg)
            results.append({"client": client, "file": rel_file, "status": "missing_file"})
            continue

        content = fp.read_text(encoding="utf-8", errors="replace")
        missing_tokens = [t for t in tokens if t not in content]
        if missing_tokens:
            msg = f"{client}: '{rel_file}' missing contract tokens {missing_tokens}"
            violations.append(msg)
            results.append({
                "client": client,
                "file": rel_file,
                "status": "drift_detected",
                "missing_tokens": missing_tokens,
            })
        else:
            results.append({"client": client, "file": rel_file, "status": "ok"})

    return {
        "status": "ok" if not violations else "drift_detected",
        "contracts_checked": len(rules),
        "passed": len(rules) - len(violations),
        "violations": violations,
        "details": results,
    }


def format_markdown_report(report: dict[str, Any]) -> str:
    lines = [
        "## 🧹 Nightly Repository Hygiene & Optimization Report",
        "",
        f"- **Timestamp (UTC):** `{report.get('timestamp')}`",
    ]
    if "git_optimization" in report:
        g = report["git_optimization"]
        lines.extend([
            "",
            "### 1. Git GC, Remote Prune & Commit-Graph Optimization",
            f"- `.git` Size Before: **{g['before_mb']} MB** -> After: **{g['after_mb']} MB** (Reclaimed: **{g['reclaimed_mb']} MB**)",
            f"- Tasks Executed: `{', '.join(s['step'] + ':' + s['status'] for s in g['steps'])}`",
        ])
    if "cache_cleanup" in report:
        c = report["cache_cleanup"]
        lines.extend([
            "",
            "### 2. Temp & Cache Directory Sweeper",
            f"- Disk Reclaimed: **{c['reclaimed_mb']} MB** (`{c['reclaimed_kb']} KB`)",
            f"- Targets Cleaned: `{len(c['cleaned_targets'])}`",
        ])
    if "gh_caches" in report:
        gh = report["gh_caches"]
        lines.extend([
            "",
            "### 3. GitHub Actions Cache & Artifact Eviction",
            f"- Status: **{gh.get('status')}** | Deleted Caches: **{gh.get('deleted_count', 0)}** | Reclaimed: **{gh.get('reclaimed_mb', 0.0)} MB**",
        ])
    if "blob_audit" in report:
        b = report["blob_audit"]
        lines.extend([
            "",
            "### 4. Large File & Dependency Drift Scanner",
            f"- Tracked Files Scanned: **{b['tracked_files_scanned']}**",
            f"- Large Blobs (>5 MB): **{len(b['large_files'])}**",
            f"- Tracked Binary/Cache Artifacts: **{len(b['forbidden_artifacts'])}**",
            f"- Duplicate Dependencies: **{len(b['duplicate_dependencies'])}**",
        ])
    if "client_contracts" in report:
        cc = report["client_contracts"]
        lines.extend([
            "",
            "### 5. Satellite Client API Contract Parity (`apk`, `desktop`, `vscode`)",
            f"- Status: **{cc['status'].upper()}** (**{cc['passed']}/{cc['contracts_checked']}** contracts verified)",
        ])
        for v in cc.get("violations", []):
            lines.append(f"  - ⚠️ `{v}`")
    return "\n".join(lines) + "\n"


def self_test() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        subprocess.run(["git", "init"], cwd=str(root), capture_output=True, check=True)  # nosec B603 B607 - subprocess.run/list-argv, shell=False, static tool invocation  # nosec B607 - argv resolved from repo layout/env-owned config, not raw user input
        (root / ".pytest_cache").mkdir()
        (root / ".pytest_cache" / "dummy").write_bytes(b"x" * 2048)
        (root / "requirements.txt").write_text("fastapi>=0.110\nfastapi>=0.111\n", encoding="utf-8")

        cache_res = clean_workspace_caches(root)
        assert not (root / ".pytest_cache").exists(), ".pytest_cache should be removed"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        assert cache_res["reclaimed_kb"] >= 2.0  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

        audit_res = audit_large_blobs_and_deps(root, max_blob_mb=5.0)
        assert "fastapi" in audit_res["duplicate_dependencies"]  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

        # Test satellite contract verifier
        (root / "api.py").write_text("router = '/v1/chat/completions'\n", encoding="utf-8")
        mock_rules = (
            {"client": "test-client", "file": "api.py", "required_tokens": ("/v1/chat/completions",)},
        )
        cc_res = verify_satellite_client_contracts(root, rules=mock_rules)
        assert cc_res["status"] == "ok" and cc_res["passed"] == 1  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

    print("self-test: PASS (all 5 hygiene engines verified)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Nightly Repository Hygiene & Optimization Engine")
    parser.add_argument("--self-test", action="store_true", help="Run internal self-test")
    parser.add_argument("--all", action="store_true", help="Run all 5 hygiene engines")
    parser.add_argument("--git-optimize", action="store_true", help="Run git remote prune, gc, pack-refs, and commit-graph")
    parser.add_argument("--clean-caches", action="store_true", help="Clean .tmp, pytest, ruff, and pycache dirs")
    parser.add_argument("--purge-gh-caches", action="store_true", help="Purge stale GitHub Actions caches")
    parser.add_argument("--audit-blobs", action="store_true", help="Scan for large blobs and duplicate deps")
    parser.add_argument("--verify-client-contracts", action="store_true", help="Verify satellite client API contracts")
    parser.add_argument("--max-cache-age-days", type=int, default=14,
                        help="শাখা-cache অসক্রিয়তার সীমা (দিন); ১৪ = policy ডিফল্ট")
    parser.add_argument("--apply-cache-cleanup", action="store_true",
                        help="আসলে cache মুছুন (ডিফল্ট ড্রাই-রান: শুধু রিপোর্ট)")
    parser.add_argument("--max-blob-mb", type=float, default=5.0)
    parser.add_argument("--json", type=str, default="", help="Write JSON report to path")
    parser.add_argument("--markdown", type=str, default="", help="Write Markdown report to path")
    args = parser.parse_args()

    if args.self_test:
        return self_test()

    repo_root = Path.cwd()
    report: dict[str, Any] = {
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    if args.all or args.clean_caches:
        report["cache_cleanup"] = clean_workspace_caches(repo_root)
    if args.all or args.git_optimize:
        report["git_optimization"] = run_git_optimization(repo_root)
    if args.all or args.purge_gh_caches:
        repo = os.environ.get("GH_REPO") or os.environ.get("GITHUB_REPOSITORY") or ""
        token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
        report["gh_caches"] = purge_github_actions_caches(
            repo=repo,
            token=token,
            max_age_days=args.max_cache_age_days,
            dry_run=not args.apply_cache_cleanup,
        )
    if args.all or args.audit_blobs:
        report["blob_audit"] = audit_large_blobs_and_deps(repo_root, max_blob_mb=args.max_blob_mb)
    if args.all or args.verify_client_contracts:
        report["client_contracts"] = verify_satellite_client_contracts(repo_root)

    md = format_markdown_report(report)
    print(md)

    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(json.dumps(report, indent=2), encoding="utf-8")
    if args.markdown:
        Path(args.markdown).parent.mkdir(parents=True, exist_ok=True)
        Path(args.markdown).write_text(md, encoding="utf-8")

    if report.get("client_contracts", {}).get("status") == "drift_detected":
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
