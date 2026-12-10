#!/usr/bin/env python3
"""বাংলা: Rank-1 স্বাধীন রেখে eligible waiting PR-এর bounded rolling bundle (#1766)।

Held/failed/conflicting/unknown PR বাদ। আনুমানিক plan-এর পরে main refresh, merge ও
regeneration শেষে actual diff <100000 যাচাই করে push; overflow follower পরের host।
Bundle-এর নতুন revision-এ CI ও প্রযোজ্য human approval বিদ্যমান landing gate-ই মানাবে।
বিদ্যমান --consolidate triggers পুনঃব্যবহার; প্রতি রানে সর্বোচ্চ পাঁচটি চেষ্টা।
"""

from __future__ import annotations

import json
import os
import re
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

try:
    from pr_github_status_labels import gating_checks
except ImportError:
    from scripts.ci.pr_github_status_labels import gating_checks

ORG = "Supremeai-bd"
# বাংলা: owner contract #1766-এর strict <100000 character ceiling; exact-boundary bundle নয়।
DIFF_LIMIT = 100_000
DIFF_BUDGET = DIFF_LIMIT - 1
MAX_FOLDS_PER_RUN = 5
FOLD_CONFLICT_LABEL = "hold:fold-conflict"
# বাংলা (#2049): ক্যানন নাম SSOT থেকে — retired `queue:needs-fix` নয়।
from label_github_io import canonical_labels as _canonical_labels  # noqa: E402
NEEDS_FIX_LABEL = _canonical_labels("queue:needs-fix")[0]
CONSOLIDATED_LABEL = "queue:consolidated"
BATCH_HOST_LABEL = "queue:batch-host"
OPT_OUT_LABEL = "queue:no-consolidate"
# বাংলা (#1420): admin PR routine PR-এ fold হয় না — owner_approval.py-এর নিজস্ব bundle আছে।
# বাংলা (#2049): retired `queue:needs-fix` ক্যাননে রূপান্তরিত হয়, তাই তালিকায় ক্যাননই
# যথেষ্ট — কিন্তু পুরনো নামও **ইনপুট** হিসেবে আসতে পারে, তাই দুটোই রাখা হয়।
OTHER_HOLDS = {
    "hold:needs-fix", "queue:blocked", "hold:owner-review", "hold:ci-failed",
    "queue:ci-pending", "hold:merge-conflict", NEEDS_FIX_LABEL, FOLD_CONFLICT_LABEL,
    "queue:needs-fix", "queue:merge-conflict", "queue:needs-owner-review",
}
BOT_AUTHORS = {"dependabot", "dependabot[bot]", "app/dependabot"}
# বাংলা: CI-স্বাস্থ্য — লাল PR কখনো fold নয় (#1293 লাল অবস্থায় #1289-এ fold হয়ে base-কে লাল করেছিল)।
CI_FAIL_CONCLUSIONS = {"FAILURE", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE", "ERROR", "CANCELLED"}
# বাংলা: merge-এর পর যে generated ফাইল textual merge-এ stale থাকে, সেগুলো পুনর্জেনারেট (generator, output)।
REGENERATORS = (("scripts/ops/generate_script_index.py", "scripts/ops/_INDEX.md"),)


def _parse_ts(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def ci_state(checks: list[dict[str, Any]] | None, main_since: datetime | None = None) -> str:
    """Pure: statusCheckRollup → "failed" | "stale" | "pending" | "unknown" | "ok"।

    বাংলা: main_since (বর্তমান main commit-এর সময়) দিলে — fail হওয়া সব check তার আগে শুরু হলে "stale"।
    কোনো check-এর সময় অজানা হলে fail-safe "failed"।
    """
    rows = gating_checks(checks)
    failing = [c for c in rows if str(c.get("conclusion") or c.get("state") or "").upper() in CI_FAIL_CONCLUSIONS]
    if failing:
        starts = [_parse_ts(c.get("startedAt")) for c in failing]
        if main_since is not None and all(t is not None and t < main_since for t in starts):
            return "stale"
        return "failed"
    if any(str(c.get("status") or c.get("state") or "").upper() in
           {"QUEUED", "IN_PROGRESS", "PENDING", "WAITING", "REQUESTED"} for c in rows):
        return "pending"
    conclusions = [str(c.get("conclusion") or c.get("state") or "").upper() for c in rows]
    if not conclusions or not any(c == "SUCCESS" for c in conclusions):
        return "unknown"
    return "ok" if all(c in {"SUCCESS", "SKIPPED", "NEUTRAL"} for c in conclusions) else "unknown"


def is_excluded(meta: dict[str, Any]) -> bool:
    """Fork / Dependabot / draft / mirror bot / opt-out / hold PR কখনো consolidate হয় না।

    বাংলা: failed/stale/conflicting host-ও বাদ; pending follower plan_consolidation পরে retry করে।
    """
    labels = set(meta.get("labels") or ())
    head = str(meta.get("head") or "")
    return bool(
        meta.get("fork")
        or str(meta.get("author") or "").lower() in BOT_AUTHORS
        or head.startswith(("dependabot/", "mirror/"))
        or meta.get("draft")
        or meta.get("state") != "OPEN"
        or meta.get("base") != "main"
        or meta.get("mergeable") != "MERGEABLE"
        or meta.get("ci") not in {"ok", "pending"}
        or OPT_OUT_LABEL in labels
        or labels & OTHER_HOLDS
        or any(str(label).startswith("hold:") for label in labels)
    )


def plan_consolidation(
    entries: list[dict[str, Any]],
    repo: str,
    meta: dict[int, dict[str, Any]],
    budget: int = DIFF_BUDGET,
) -> list[tuple[int, int]]:
    """Pure core: ক্রমানুসারে (base_pr, follower_pr) fold-জোড়া — rolling base সহ।"""
    folds: list[tuple[int, int]] = []
    base: int | None = None
    total = 0
    base_monoliths: set[str] = set()
    for idx, entry in enumerate(entries):
        if idx == 0 or entry["repo"] != repo or entry.get("status", "open") != "open":
            continue  # Rank 1 স্বাধীন; needs-fix/blocked স্ট্যাটাস বাদ
        pr = int(entry["pr"])
        info = meta.get(pr)
        if info is None or is_excluded(info) or "queue:rank-1" in set(info.get("labels") or ()):
            continue
        size = info.get("size")
        # বাংলা: unknown/invalid/individually oversized PR কোনো bundle-এর host নয়।
        if isinstance(size, bool) or not isinstance(size, int) or not 0 <= size <= min(budget, DIFF_BUDGET):
            continue
        if base is None or total + size > min(budget, DIFF_BUDGET):
            base, total, base_monoliths = pr, size, set(info.get("monolith_files") or ())
            continue
        pr_monoliths = set(info.get("monolith_files") or ())
        if info.get("ci", "ok") != "ok" or (base_monoliths & pr_monoliths):
            continue  # follower সবুজ না হলে বা একই >300L monolith ফাইল স্পর্শ করলে fold নয়
        folds.append((base, pr))
        total += size
        base_monoliths |= pr_monoliths
    return folds


def main_commit_time(repo: str) -> datetime | None:
    """বাংলা: বর্তমান main HEAD-এর committer সময়; না পেলে None (তখন stale-চিহ্ন বন্ধ — fail-safe)।"""
    try:
        raw = subprocess.check_output(  # nosec B603 B607 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
            ["gh", "api", f"repos/{ORG}/{repo}/commits/main", "--jq", ".commit.committer.date"],
            text=True, stderr=subprocess.PIPE, timeout=30,
        )
    except (subprocess.SubprocessError, OSError) as exc:
        print(f"::warning::consolidation: {repo} main commit সময় আনা গেল না — stale-red শনাক্তকরণ বন্ধ ({exc})",
              file=sys.stderr)
        return None
    return _parse_ts(raw.strip())


def _gh_json(args: list[str]) -> Any:
    return json.loads(subprocess.check_output(["gh", *args], text=True, stderr=subprocess.PIPE, timeout=30))  # nosec B607 B603 - argv resolved from repo layout/env-owned config, not raw user input  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation


def collect_meta(repo: str, prs: list[int]) -> dict[int, dict[str, Any]]:
    meta: dict[int, dict[str, Any]] = {}
    main_since = main_commit_time(repo) if prs else None
    for pr in prs:
        try:
            row = _gh_json([
                "pr", "view", str(pr), "--repo", f"{ORG}/{repo}",
                "--json", "headRefName,headRefOid,baseRefName,state,isCrossRepository,isDraft,mergeable,author,labels,statusCheckRollup,title,body",
            ])
            diff = subprocess.check_output(  # nosec B603 B607 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
                ["gh", "pr", "diff", str(pr), "--repo", f"{ORG}/{repo}"],
                text=True, stderr=subprocess.DEVNULL, timeout=60,
            )
        except (subprocess.SubprocessError, OSError, ValueError) as exc:
            print(f"::warning::consolidation: {repo}#{pr} মেটা আনা গেল না — বাদ ({exc})", file=sys.stderr)
            continue
        meta[pr] = {
            "head": row.get("headRefName"),
            "head_sha": row.get("headRefOid"),
            "state": row.get("state"),
            "base": row.get("baseRefName"),
            "mergeable": row.get("mergeable"),
            "fork": bool(row.get("isCrossRepository")),
            "draft": bool(row.get("isDraft")),
            "author": (row.get("author") or {}).get("login", ""),
            "labels": [lbl.get("name") for lbl in row.get("labels") or []],
            "title": row.get("title") or "",
            "body": row.get("body") or "",
            "size": len(diff),
            "ci": ci_state(row.get("statusCheckRollup"), main_since),
            "monolith_files": sorted({
                p for p in re.findall(r"^\+\+\+ b/(.+\.py)$", diff, re.M)
                if Path(p).is_file() and sum(1 for _ in Path(p).open(encoding="utf-8", errors="ignore")) > 300
            }),
        }
    return meta


def fold_branch(
    repo: str, base_head: str, follower_pr: int, token: str, remote: str | None = None,
    *, expected_base: str | None = None, expected_follower: str | None = None,
) -> str:
    """বাংলা: fetched heads যাচাই → refresh/merge/generate/budget → push; ব্যর্থতায় close নয়।"""
    url = remote or f"https://x-access-token:{token}@github.com/{ORG}/{repo}.git"
    ident = ["-c", "user.name=github-actions[bot]", "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com"]
    with tempfile.TemporaryDirectory() as tmp:
        def git(*args: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run(["git", "-C", tmp, *ident, *args], text=True, capture_output=True, timeout=300, check=False)  # nosec B607 B603 - argv resolved from repo layout/env-owned config, not raw user input  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation

        steps = [
            ("init", "-q"),
            ("fetch", "-q", "--filter=blob:none", url,
             f"+refs/heads/{base_head}:refs/remotes/base", f"+refs/pull/{follower_pr}/head:refs/remotes/follower"),
            ("checkout", "-q", "-B", "work", "refs/remotes/base"),
        ]
        for step in steps:
            if git(*step).returncode != 0:
                return "error"
        for ref, expected in (("base", expected_base), ("follower", expected_follower)):
            if expected is not None and git("rev-parse", f"refs/remotes/{ref}").stdout.strip() != expected:
                return "error"  # বাংলা: live metadata থেকে head বদলেছে; নতুন tick-এ আবার যাচাই।
        refresh = _refresh_with_main(url, base_head, git)
        if refresh == "error":
            return "error"  # বাংলা: main conflict follower-এর দোষ নয়; কোনো hold/close নয়।
        contained = git("merge-base", "--is-ancestor", "refs/remotes/follower", "HEAD").returncode == 0
        if not contained:
            merge = git("merge", "--no-ff", "--no-edit", "-m",
                        f"chore(queue): consolidate #{follower_pr} into {base_head}", "refs/remotes/follower")
            if merge.returncode != 0:
                git("merge", "--abort")
                return "conflict"
        if not _regenerate_indexes(tmp, git):
            return "error"
        # বাংলা: planner-এর size sum অনুমান; regenerated actual combined diff hard gate।
        combined = git("diff", "--no-ext-diff", "--no-color", "--binary", "refs/remotes/main...HEAD")
        if combined.returncode != 0:
            return "error"
        if len(combined.stdout) >= DIFF_LIMIT:
            return "over-budget"  # caller follower-কে পরবর্তী rolling host করবে; push/close নয়।
        # বাংলা: মাপার সময়ে remote main/base/follower বদলালে এই snapshot publish নয়।
        refs = {"refs/heads/main": "main", f"refs/heads/{base_head}": "base",
                f"refs/pull/{follower_pr}/head": "follower"}
        live = git("ls-remote", url, *refs)
        if live.returncode != 0:
            return "error"
        actual = dict(line.split()[::-1] for line in live.stdout.splitlines())
        if any(actual.get(ref) != git("rev-parse", f"refs/remotes/{name}").stdout.strip()
               for ref, name in refs.items()):
            return "error"
        if git("diff", "--quiet", "refs/remotes/base", "HEAD").returncode == 0 and refresh == "current" and contained:
            return "noop"
        return "merged" if git("push", "-q", url, f"HEAD:refs/heads/{base_head}").returncode == 0 else "error"


def _refresh_with_main(url: str, base_head: str, git: Callable[..., subprocess.CompletedProcess[str]]) -> str:
    """বাংলা: main refresh-এর explicit outcome; unknown/conflict-এ fail-closed।"""
    if git("fetch", "-q", "--filter=blob:none", url, "+refs/heads/main:refs/remotes/main").returncode != 0:
        return "error"
    if git("merge-base", "--is-ancestor", "refs/remotes/main", "HEAD").returncode == 0:
        return "current"  # base ইতিমধ্যে up-to-date
    merged = git("merge", "--no-ff", "--no-edit", "-m", f"Merge main into {base_head} (pre-consolidation refresh)",
                 "refs/remotes/main")
    if merged.returncode != 0:
        git("merge", "--abort")
        print(f"::notice::consolidation: {base_head}-এ main merge conflict — bundle fold স্থগিত (কোনো push নয়)",
              file=sys.stderr)
        return "error"
    return "updated"


def _regenerate_indexes(tmp: str, git: Callable[..., subprocess.CompletedProcess[str]]) -> bool:
    """বাংলা: দুই PR-ই generated index বদলালে textual merge stale index রাখে — generator চালিয়ে কমিট।"""
    changed = False
    for generator, output in REGENERATORS:
        if not os.path.isfile(os.path.join(tmp, generator)):
            continue
        # বাংলা: PAT-সহ PR-এর executable code নয়; generator ও import-library main-এর সমান চাই।
        if git("diff", "--quiet", "refs/remotes/main", "HEAD", "--", generator, "scripts/lib").returncode != 0:
            return False
        # বাংলা: trusted lib-এর stdlib import scripts/<name> দিয়ে shadow করাও নিষিদ্ধ।
        if any(name.partition(".")[0] in sys.stdlib_module_names
               or (name != "lib" and name.partition(".")[0] == "lib")
               for name in os.listdir(os.path.join(tmp, "scripts"))):
            return False
        # বাংলা: cwd/PYTHONPATH/sitecustomize থেকে secret-bearing process hijack নয়।
        result = subprocess.run([sys.executable, "-I", generator], cwd=tmp, check=False, capture_output=True, timeout=180)  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation
        if result.returncode != 0:
            return False
        changed |= bool(git("status", "--porcelain", "--", output).stdout.strip())
    if changed:
        if git("add", "--", *(output for _, output in REGENERATORS if os.path.isfile(os.path.join(tmp, output)))).returncode != 0:
            return False
        return git("commit", "-q", "-m", "chore(queue): regenerate generated indexes after consolidation").returncode == 0
    return True


def _api(method: str, path: str, payload: dict[str, Any] | None = None) -> None:
    cmd = ["gh", "api", "-X", method, path]
    subprocess.run(cmd + (["--input", "-"] if payload else []), input=json.dumps(payload) if payload else None,  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation
                   text=True, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)


def append_consolidated_title(title: str, follower_pr: int) -> str:
    """Host PR টাইটেলের শেষে `[+#1884]` বা `[+#1884, +#1885]` যুক্ত করে (idempotent)।"""
    tag = f"+#{follower_pr}"
    m = re.search(r"\s*\[(\+#\d+(?:,\s*\+#\d+)*)\]\s*$", title)
    if m:
        existing = [x.strip() for x in m.group(1).split(",")]
        if tag in existing:
            return title
        return f"{title[:m.start()]} [{', '.join([*existing, tag])}]"
    return f"{title.rstrip()} [{tag}]" if title.strip() else f"[{tag}]"


def append_consolidated_body(body: str, follower_pr: int, follower_title: str = "") -> str:
    """Host PR বডিতে `<!-- consolidated-prs -->` তালিকা যোগ/আপডেট করে (idempotent)।"""
    marker = "<!-- consolidated-prs -->"
    line = f"- #{follower_pr}: {follower_title}".rstrip(": ")
    if re.search(rf"(?m)^- #{follower_pr}\b", body):
        return body
    if marker in body:
        return body.rstrip() + "\n" + line
    prefix = (body.rstrip() + "\n\n") if body.strip() else ""
    return f"{prefix}{marker}\n### Consolidated PRs\n{line}"


def _relabel(repo: str, pr: int, labels: list[str]) -> None:
    _api("PUT", f"repos/{ORG}/{repo}/issues/{pr}/labels", {"labels": labels})


def _comment(repo: str, pr: int, body: str) -> None:
    _api("POST", f"repos/{ORG}/{repo}/issues/{pr}/comments", {"body": body})


def consolidate(
    entries: list[dict[str, Any]],
    repo: str,
    *,
    dry: bool = False,
    collector: Callable[[str, list[int]], dict[int, dict[str, Any]]] = collect_meta,
    folder: Callable[[str, str, int, str], str] = fold_branch,
    max_folds: int = MAX_FOLDS_PER_RUN,
) -> dict[str, list[str]]:
    """Impure orchestration: plan → fold → close / conflict-hold। ব্যর্থতায় ক্লোজ নয় (fail-safe)।
    বাংলা: অ-Rank-1 PR-এর branch update এখানে হয় না — শুধু Rank-1 updater-এর কাজ।"""
    report: dict[str, list[str]] = {"folded": [], "conflict": [], "error": []}
    prs = [int(e["pr"]) for i, e in enumerate(entries) if i and e["repo"] == repo and e.get("status", "open") == "open"]
    if not prs:
        return report
    meta = collector(repo, prs)
    token = os.environ.get("GH_TOKEN", "")
    folds = plan_consolidation(entries, repo, meta)[:max_folds]
    rolling_hosts: dict[int, int] = {}
    for planned_base, follower in folds:
        base = rolling_hosts.get(planned_base, planned_base)
        tag = f"{repo}#{follower}→#{base}"
        if dry:
            print(f"[dry] consolidate {tag}")
            report["folded"].append(tag)
            continue
        # বাংলা: plan-এর পরে hold/head বদলালে পুরোনো অনুমতিতে fold নয়।
        fresh = collector(repo, [base, follower])
        if any(p not in fresh or is_excluded(fresh[p]) or "queue:rank-1" in fresh[p].get("labels", [])
               for p in (base, follower)) or fresh[follower].get("ci") != "ok":
            report["error"].append(tag)
            continue
        meta.update(fresh)
        if folder is fold_branch:
            if not all(meta[p].get("head_sha") for p in (base, follower)):
                report["error"].append(tag)
                continue
            result = folder(repo, str(meta[base]["head"]), follower, token,
                            expected_base=meta[base]["head_sha"], expected_follower=meta[follower]["head_sha"])
        else:
            result = folder(repo, str(meta[base]["head"]), follower, token)
        labels = [lbl for lbl in meta[follower]["labels"] if not lbl.startswith("queue:rank-")]
        if result in ("merged", "noop"):
            latest = collector(repo, [follower]).get(follower)
            if (latest is None or is_excluded(latest)
                    or latest.get("head_sha") != meta[follower].get("head_sha")):
                report["error"].append(tag)
                continue  # বাংলা: push-এর মাঝে follower বদলেছে; নতুন commit বন্ধ করে হারাব না।
            _relabel(repo, follower, sorted({*labels, CONSOLIDATED_LABEL} - {FOLD_CONFLICT_LABEL, NEEDS_FIX_LABEL}))
            base_labels = sorted({*(meta[base].get("labels") or []), BATCH_HOST_LABEL})
            meta[base]["labels"] = base_labels
            _relabel(repo, base, base_labels)
            if "title" in meta[base] or "body" in meta[base]:
                new_title = append_consolidated_title(str(meta[base].get("title") or ""), follower)
                new_body = append_consolidated_body(
                    str(meta[base].get("body") or ""), follower, str(meta[follower].get("title") or "")
                )
                meta[base]["title"], meta[base]["body"] = new_title, new_body
                _api("PATCH", f"repos/{ORG}/{repo}/pulls/{base}", {"title": new_title, "body": new_body})
            _comment(repo, follower, f"🔀 Auto-consolidated into #{base} (`{meta[base]['head']}`) — একক Owner Review-এর জন্য বন্ধ করা হলো।")
            _comment(repo, base, f"🔀 #{follower} এই PR-এ consolidate হয়েছে (queue auto-consolidation)।")
            _api("PATCH", f"repos/{ORG}/{repo}/pulls/{follower}", {"state": "closed"})
            report["folded"].append(tag)
        elif result == "over-budget":
            # বাংলা: follower বন্ধ/hold নয়; পরের candidate এই নতুন host-এ যাবে।
            rolling_hosts[planned_base] = follower
            report.setdefault("over_budget", []).append(tag)
        elif result == "conflict":
            if FOLD_CONFLICT_LABEL not in meta[follower]["labels"]:
                _relabel(repo, follower, sorted({*labels, NEEDS_FIX_LABEL, FOLD_CONFLICT_LABEL}))
                _comment(repo, follower, f"⚠️ #{base}-এ consolidate করতে গিয়ে merge conflict — `queue:needs-fix`। "
                                         "কনফ্লিক্ট মিটিয়ে push করলে নতুন revision পুনর্যাচাই করে আবার চেষ্টা হবে।")
            report["conflict"].append(tag)
        else:
            report["error"].append(tag)
    for key, items in report.items():
        if items:
            print(f"::notice::consolidation {key}: {', '.join(items)}", file=sys.stderr)
    return report
