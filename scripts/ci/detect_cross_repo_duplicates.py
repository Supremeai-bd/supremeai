#!/usr/bin/env python3
"""Cross-repo clone watch — supremeai ↔ supremeai-public (Issue #990 Phase 1).

বাংলা মন্তব্য (owner directive 2026-11-29): একই org-এর দুই রিপোর মধ্যে কপি-পেস্ট
আজ অদৃশ্য — same-repo গার্ড (`detect_new_duplicates.py`) শুধু নিজের রিপো দেখে। এই
watcher combined-tree jscpd স্ক্যানে cross-repair pair বের করে:

  ১. public রিপো **anonymous** codeload tarball থেকে নামায় (zero token/secret —
     PR #984-এর AI-gate শিক্ষা: push-path কখনো secret বহন করবে না);
  ২. private HEAD `git archive` দিয়ে deterministic snapshot হয়;
  ৩. একবার jscpd (exact+ast) parent tree-তে চলে → জোড়া দুই রিপোতে ছড়ালেই pair;
  ৪. committed baseline (`scripts/ci/cross_repo_clone_baseline.json` — .gitignore-এর
     `baselines/` নিয়ম .github/baselines/ ধরে, তাই SSOT-সুবিবাদী স্ক্রিপ্ট-পাশে) + allowlist
     (`cross_repo_clone_allowlist.json`) বাদ দিয়ে **নতুন pair** রিপোর্ট হয়;
  ৫. `--inventory-out`-এ planner-compatible JSON (`plan_duplicate_refactors.py`
     চিনতে পারে এমন `jscpd_*_active` keys) — producer-গ্যাপ বন্ধ।

Phase 1 = report-only (কখনো exit 1 নয়); enforcement পরে owner-অনুমোদিত
`--max-new` দিয়ে। Network না থাকলে সৎ loud SKIP — ভান করা "scan ok" নয়।
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

DEFAULT_PUBLIC_REPO = "Supremeai-bd/supremeai-public"
DEFAULT_BASELINE = "scripts/ci/cross_repo_clone_baseline.json"
DEFAULT_ALLOWLIST = "scripts/ci/cross_repo_clone_allowlist.json"
DEFAULT_IGNORES = (
    "**/archive/**,**/node_modules/**,**/__pycache__/**,**/.venv/**,**/venv/**,"
    "**/dist/**,**/build/**,**/.next/**,**/coverage/**,**/*.min.js,**/*.min.css,"
    "**/generated/**,**/.github/**,**/package-lock.json,**/*lock*,**/*.lock,"
    "**/*.md,**/*.json,**/knowledge-share/**,**/_verifier-base/**"
)
#: বাংলা মন্তব্য: শুধু নিজের org-এর রিপো — Rule 12 source legitimacy।
_ORG_RE = re.compile(r"^Supremeai-bd/[A-Za-z0-9_.\-]+$")


def _date_today() -> str:
    return date.today().isoformat()


def load_allowlist(path: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """বাংলা: allowlist entries + মেয়াদোত্তীর্ণ entry-র সতর্কতা-তালিকা।"""
    if not path.exists():
        return [], []
    data = json.loads(path.read_text(encoding="utf-8"))
    entries = [e for e in (data.get("allowlist") or []) if isinstance(e, dict)]
    today = _date_today()
    expired = [
        f"{e.get('glob')}: expiry {e.get('expiry')} passed ({today})"
        for e in entries
        if str(e.get("expiry") or "") < today
    ]
    return entries, expired


def pair_allowed(entries: list[dict[str, Any]], repo_a: str, path_a: str, repo_b: str, path_b: str) -> bool:
    """glob জোড়া-ম্যাচ: entry.glob দুই পাশের যে-কোনো 'repo:path' ম্যাচ করলে allowed।

    মেয়াদোত্তীর্ণ (expiry < আজ) entry আর রক্ষা করে না — Rule 12: কারণ ছাড়া/মেয়াদ
    পেরোনো mirror নিষিদ্ধ; load_allowlist আলাদা warning দেয়।
    """
    sides = (f"{repo_a}:{path_a}", f"{repo_b}:{path_b}")
    today = _date_today()
    for entry in entries:
        glob = str(entry.get("glob") or "")
        if not glob:
            continue
        if str(entry.get("expiry") or "") < today:
            continue
        if any(fnmatch.fnmatch(side, glob) for side in sides):
            return True
    return False


def _clone_from_jscpd(item: dict[str, Any], kind: str) -> dict[str, Any]:
    first, second = item["firstFile"], item["secondFile"]
    return {
        "kind": kind,
        "format": str(item.get("format", "unknown")),
        "lines": int(item.get("lines", 0)),
        "tokens": int(item.get("tokens", 0)),
        "file_a": _norm(str(first.get("name", ""))),
        "start_a": int(first.get("start", 0)),
        "end_a": int(first.get("end", 0)),
        "file_b": _norm(str(second.get("name", ""))),
        "start_b": int(second.get("start", 0)),
        "end_b": int(second.get("end", 0)),
    }


def _norm(path_str: str) -> str:
    p = path_str.replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p


def _repo_and_rel(snapshot_dir: str, work_path: str) -> tuple[str, str] | None:
    """'public/<rest>' / 'main/<rest>' → ('supremeai-public'|'supremeai', relpath)।"""
    prefix = f"{snapshot_dir}/"
    if not work_path.startswith(prefix):
        return None
    return snapshot_dir, work_path[len(prefix):]


def classify_pairs(clones: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """jscpd clone (workdir-ঘেঁষা path) → cross-repo pair তালিকা (sorted, deduped)।"""
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str, str]] = set()
    for c in clones:
        a = _repo_and_rel("public", c["file_a"])
        b = _repo_and_rel("main", c["file_b"])
        if a and b:
            repo_a, path_a = ("supremeai-public", a[1])
            repo_b, path_b = ("supremeai", b[1])
        else:
            a2 = _repo_and_rel("main", c["file_a"])
            b2 = _repo_and_rel("public", c["file_b"])
            if not (a2 and b2):
                continue  # same-repo pair — same-repo গার্ডের এখতিয়ার
            repo_a, path_a = ("supremeai", a2[1])
            repo_b, path_b = ("supremeai-public", b2[1])
        if (repo_a, path_a) > (repo_b, path_b):
            repo_a, path_a, repo_b, path_b = repo_b, path_b, repo_a, path_a
            c = {**c, "start_a": c["start_b"], "end_a": c["end_b"], "start_b": c["start_a"], "end_b": c["end_a"]}
        key = (repo_a, path_a, repo_b, path_b, c["kind"])
        if key in seen:
            continue
        seen.add(key)
        out.append(
            {
                "repo_a": repo_a,
                "path_a": path_a,
                "start_a": c["start_a"],
                "end_a": c["end_a"],
                "repo_b": repo_b,
                "path_b": path_b,
                "start_b": c["start_b"],
                "end_b": c["end_b"],
                "kind": c["kind"],
                "lines": c["lines"],
                "tokens": c["tokens"],
            }
        )
    out.sort(key=lambda p: (-p["lines"], p["path_a"], p["path_b"]))
    return out


def diff_baseline(baseline: dict[str, Any], pairs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """বাংলা: baseline-এ না থাকা pair-ই নতুন (path-জোড়া+kind মিললেই পুরনো — line drift নিরর্থক)।"""
    known = {
        (p.get("repo_a"), p.get("path_a"), p.get("repo_b"), p.get("path_b"), p.get("kind"))
        for p in (baseline.get("pairs") or [])
    }
    return [p for p in pairs if (p["repo_a"], p["path_a"], p["repo_b"], p["path_b"], p["kind"]) not in known]


def run_jscpd(scan_root: Path, out_dir: Path, min_lines: int, min_tokens: int, similarity: float) -> list[dict[str, Any]]:
    """jscpd binary খোঁজে (PATH → npx fallback); না পেলে RuntimeError।"""
    jscpd = shutil.which("jscpd")
    command_prefix = [jscpd] if jscpd else None
    if command_prefix is None:
        npx = shutil.which("npx")
        if npx:
            command_prefix = [npx, "--yes", "jscpd"]
    if command_prefix is None:
        raise RuntimeError("jscpd not found (install jscpd or provide npx)")
    out_dir.mkdir(parents=True, exist_ok=True)
    clones: list[dict[str, Any]] = []
    for kind in ("exact", "ast"):
        report = out_dir / f"xr-{kind}.json"
        command = [
            *command_prefix,
            str(scan_root),
            "--reporters", "json",
            "--output", str(out_dir),
            "--report-name", f"xr-{kind}",
            "--min-lines", str(min_lines),
            "--min-tokens", str(min_tokens),
            "--ignore", DEFAULT_IGNORES,
            "--kind", kind,
            "--similarity", str(similarity),
        ]
        subprocess.run(command, cwd=str(scan_root), check=False, capture_output=True, text=True)
        if not report.exists():
            raise RuntimeError(f"jscpd did not produce {report.name}")
        payload = json.loads(report.read_text(encoding="utf-8"))
        clones.extend(_clone_from_jscpd(item, kind) for item in payload.get("duplicates", []))
    return clones


def fetch_public_snapshot(repo: str, ref: str, workdir: Path) -> tuple[str, Path]:
    """Anonymous GitHub metadata + codeload tarball → workdir/public/। (সৎ ব্যর্থতায় exception)।"""
    meta = _get_json(f"https://api.github.com/repos/{repo}")
    branch = str(meta.get("default_branch") or ref or "main")
    head = _get_json(f"https://api.github.com/repos/{repo}/commits/{branch}")
    sha = str(head.get("sha") or "")
    if not sha:
        raise RuntimeError(f"public head sha unavailable for {repo}")
    tar_url = f"https://codeload.github.com/{repo}/tar.gz/refs/heads/{branch}"
    dest = workdir / "public-src.tar.gz"
    with urllib.request.urlopen(tar_url, timeout=60) as resp, dest.open("wb") as fh:
        shutil.copyfileobj(resp, fh)
    public_tree = workdir / "scan" / "public"
    public_tree.mkdir(parents=True, exist_ok=True)
    with tarfile.open(dest, "r:gz") as tf:
        tf.extractall(public_tree)
    dest.unlink()
    # tarball-এ top-level dir (<repo>-<ref>/) থাকে — ভেতরের কনটেন্ট এক লেভেল
    # ওপরে তুললে pair-পাথ পরিষ্কার থাকে (functions/_lib/x.ts — নয়
    # supremeai-public-main/functions/_lib/x.ts)।
    inner = next(p for p in public_tree.iterdir() if p.is_dir())
    for child in inner.iterdir():
        shutil.move(str(child), str(public_tree / child.name))
    inner.rmdir()
    return sha, public_tree


def _get_json(url: str) -> dict[str, Any]:
    with urllib.request.urlopen(url, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def snapshot_private(root: Path, workdir: Path) -> Path:
    """`git archive HEAD` → workdir/scan/main/ (working-copy নয় — deterministic)।"""
    dest = workdir / "main-src.tar"
    res = subprocess.run(["git", "archive", "HEAD", "-o", str(dest)], cwd=str(root), capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"git archive failed: {res.stderr.strip()}")
    main_tree = workdir / "scan" / "main"
    main_tree.mkdir(parents=True, exist_ok=True)
    with tarfile.open(dest, "r") as tf:
        tf.extractall(main_tree)
    dest.unlink()
    return main_tree


def domain_of_pair(path_private: str, path_public: str) -> str:
    """প্রতি-ওয়েভ ডিকমিশন ডোমেইন (Issue #996 P1.1 W0)।

    private path-ই মূল সূচক (SSOT পাশ); public path শুধু fallback। ডোমেইনগুলো
    mirror-decommission রোডম্যাপের ওয়েভ W1–W7-এর সাথে সরাসরি মেপে যায়, তাই
    watcher রিপোর্টে প্রতি ডোমেইনের pair সংখ্যা সরাসরি ওয়েভ-প্রগ্রেস মাপ দেয়।
    """
    name = path_private.rsplit("/", 1)[-1].lower()
    pl = path_public.lower()
    if name.startswith("test_") or path_private.startswith("scripts/ci/test_"):
        return "patch-tooling"
    if path_private.startswith("scripts/ci/"):
        return "patch-tooling"
    admin_markers = ("admin", "coreadminbridge", "creditpackages", "githubpullactions",
                     "controlplane", "githubpipelinemetrics", "mcptower")
    if any(m in name.lower() for m in admin_markers):
        return "admin/control-plane"
    if name.startswith("agent") or name == "scheduleexecution.ts":
        return "agent/workspace"
    if name.startswith(("pool", "providervault", "ipclassifier", "poolprovidersmanifest")):
        return "pool/provider"
    if name in ("usermemories.ts", "userteam.ts", "mcpmemory.ts", "mcpmodelregistry.ts",
                "usermemories", "mcpmemory", "mcpmodelregistry"):
        return "user/memory"
    if name.startswith(("passkey", "totp", "verify-2fa")):
        return "auth"
    if "research" in name:
        return "research"
    if "/src/shared/" in pl or "/src/services/" in pl or "/src/api/routes/" in pl:
        return "gateway-core/misc"
    return "gateway-core/misc"


def summarize_per_domain(
    pairs: list[dict[str, Any]], allowed_keys: set[tuple[str, str, str, str, str]] | None = None
) -> dict[str, dict[str, int]]:
    """ডোমেইন-ভিত্তিক pair গণনা — ওয়েভ W1–W7 প্রগ্রেস মেট্রিক (report-only)।"""
    allowed_keys = allowed_keys or set()
    out: dict[str, dict[str, int]] = {}
    for p in pairs:
        private = p["path_a"] if p["repo_a"] == "supremeai" else p["path_b"]
        public = p["path_b"] if p["repo_b"] == "supremeai-public" else p["path_a"]
        dom = domain_of_pair(private, public)
        bucket = out.setdefault(dom, {"pairs": 0, "lines": 0, "allowlisted": 0})
        bucket["pairs"] += 1
        bucket["lines"] += int(p.get("lines", 0))
        key = (p["repo_a"], p["path_a"], p["repo_b"], p["path_b"], p["kind"])
        if key in allowed_keys:
            bucket["allowlisted"] += 1
    return dict(sorted(out.items(), key=lambda kv: (-kv[1]["pairs"], kv[0])))


def build_inventory(cross_pairs: list[dict[str, Any]]) -> dict[str, Any]:
    """planner-compatible inventory (`jscpd_exact_active` / `jscpd_ast_similar_active`)।

    `plan_duplicate_refactors.py` render-এ `file_a/start_a/…/file_b/end_b` চায় —
    তাই pair-কে সেই snake_case shape-এ ম্যাপ করা হয় (repo:path প্রেফিক্সসহ)।
    """

    def _row(p: dict[str, Any]) -> dict[str, Any]:
        return {
            "kind": p["kind"],
            "file_a": f"{p['repo_a']}:{p['path_a']}",
            "start_a": p["start_a"],
            "end_a": p["end_a"],
            "file_b": f"{p['repo_b']}:{p['path_b']}",
            "start_b": p["start_b"],
            "end_b": p["end_b"],
            "lines": p["lines"],
            "tokens": p["tokens"],
        }

    return {
        "jscpd_exact_active": [_row(p) for p in cross_pairs if p["kind"] == "exact"],
        "jscpd_ast_similar_active": [_row(p) for p in cross_pairs if p["kind"] == "ast"],
    }


def render_summary_markdown(
    public_repo: str,
    public_sha: str,
    cross: list[dict[str, Any]],
    new_pairs: list[dict[str, Any]],
    allowed_count: int,
    per_domain: dict[str, dict[str, int]] | None = None,
) -> str:
    lines = [
        "## 🧬 Cross-Repo Clone Watch (report-only)",
        f"- public snapshot: `{public_repo}@{public_sha[:12]}`",
        f"- cross-repo pairs: **{len(cross)}** | new since baseline: **{len(new_pairs)}** | allowlisted: {allowed_count}",
        "",
        "| Lines | Kind | supremeai | | supremeai-public | |",
        "|---:|---|---|---:|---|---:|",
    ]
    for p in cross[:25]:
        marker = " 🆕" if p in new_pairs else ""
        lines.append(
            f"| {p['lines']} | {p['kind']}{marker} | `{p['path_a']}` | {p['start_a']}-{p['end_a']} | `{p['path_b']}` | {p['start_b']}-{p['end_b']} |"
        )
    if len(cross) > 25:
        lines.append(f"| … | | {len(cross) - 25} more pairs in JSON report | | | |")
    if per_domain:
        lines += [
            "",
            "### ডোমেইন-ভিত্তিক breakdown (P1.1 ওয়েভ W1–W7 প্রগ্রেস মেট্রিক)",
            "",
            "| ডোমেইন | pairs | dup লাইন | allowlisted |",
            "|---|---:|---:|---:|",
        ]
        for dom, st in per_domain.items():
            lines.append(f"| {dom} | {st['pairs']} | {st['lines']} | {st['allowlisted']} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public-repo", default=DEFAULT_PUBLIC_REPO)
    parser.add_argument("--public-ref", default="")
    parser.add_argument("--baseline", default=DEFAULT_BASELINE, type=Path)
    parser.add_argument("--allowlist", default=DEFAULT_ALLOWLIST, type=Path)
    parser.add_argument("--report-dir", type=Path, default=None)
    parser.add_argument("--inventory-out", type=Path, default=None)
    parser.add_argument("--min-lines", type=int, default=8)
    parser.add_argument("--min-tokens", type=int, default=50)
    parser.add_argument("--similarity", type=float, default=0.90)
    parser.add_argument("--max-new", type=int, default=None, help="enforce: fail when new pairs exceed N (default: report-only)")
    parser.add_argument("--update-baseline", action="store_true", help="write the current pair set as the new baseline (baseline-regen lane)")
    parser.add_argument("--no-online-skip", action="store_true", help="network failure = hard error instead of honest skip")
    args = parser.parse_args(argv)

    if not _ORG_RE.match(args.public_repo):
        print(f"::error::Refusing non-organization repo: {args.public_repo}", file=sys.stderr)
        return 2

    root = Path.cwd().resolve()
    report_dir = args.report_dir or Path(tempfile.mkdtemp(prefix="xr-clones-"))
    report_dir.mkdir(parents=True, exist_ok=True)

    baseline: dict[str, Any] = {"pairs": []}
    if args.baseline.exists():
        baseline = json.loads(args.baseline.read_text(encoding="utf-8"))

    entries, expired = load_allowlist(args.allowlist)
    for warning in expired:
        print(f"::warning::[cross-repo-clones] allowlist entry EXPIRED — treat as disallowed: {warning}", file=sys.stderr)

    workdir = Path(tempfile.mkdtemp(prefix="xr-work-"))
    try:
        try:
            public_sha, _public_tree = fetch_public_snapshot(args.public_repo, args.public_ref, workdir)
            snapshot_private(root, workdir)
            scan_root = workdir / "scan"
            scan_root.mkdir(exist_ok=True)
            clones = run_jscpd(scan_root, report_dir, args.min_lines, args.min_tokens, args.similarity)
        except (urllib.error.URLError, RuntimeError, OSError, tarfile.TarError) as exc:
            print(f"::warning::[cross-repo-clones] SKIPPED — source unavailable: {exc}", file=sys.stderr)
            print(f"[cross-repo-clones] SKIPPED (source unavailable): {exc}")
            return 0 if not args.no_online_skip else 1

        cross = classify_pairs(clones)
        allowed = [p for p in cross if pair_allowed(entries, p["repo_a"], p["path_a"], p["repo_b"], p["path_b"])]
        allowed_keys = {(p["repo_a"], p["path_a"], p["repo_b"], p["path_b"], p["kind"]) for p in allowed}
        candidate_new = [p for p in diff_baseline(baseline, cross) if (p["repo_a"], p["path_a"], p["repo_b"], p["path_b"], p["kind"]) not in allowed_keys]

        per_domain = summarize_per_domain(cross, allowed_keys)
        summary = {
            "generated_at": datetime.now(UTC).isoformat(),
            "public_repo": args.public_repo,
            "public_head_sha": public_sha,
            "baseline_ref": str(args.baseline),
            "cross_pair_count": len(cross),
            "allowlisted_pair_count": len(allowed),
            "new_pair_count": len(candidate_new),
            "new_pairs": candidate_new,
            "pairs": cross,
            "per_domain": per_domain,
        }
        if args.update_baseline:
            # বাংলা: baseline-regen লেন — বর্তমান pair-সেটই নতুন স্বাভাবিক-ভিত্তি।
            args.baseline.parent.mkdir(parents=True, exist_ok=True)
            args.baseline.write_text(
                json.dumps(
                    {
                        "schema": "cross-repo-clone-baseline/1",
                        "generated_at": summary["generated_at"],
                        "public_repo": args.public_repo,
                        "public_head_sha": public_sha,
                        "pair_count": len(cross),
                        "pairs": cross,
                    },
                    indent=2,
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )
            print(f"[cross-repo-clones] baseline updated: {args.baseline} ({len(cross)} pairs)")
        (report_dir / "cross-repo-clone-summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        if args.inventory_out:
            args.inventory_out.write_text(json.dumps(build_inventory(cross), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

        if step_summary := os.environ.get("GITHUB_STEP_SUMMARY"):
            with Path(step_summary).open("a", encoding="utf-8") as fh:
                fh.write(
                    render_summary_markdown(args.public_repo, public_sha, cross, candidate_new, len(allowed), per_domain)
                )

        print(
            f"[cross-repo-clones] public={args.public_repo}@{public_sha[:12]} pairs={len(cross)} "
            f"allowlisted={len(allowed)} new={len(candidate_new)}"
        )
        for p in candidate_new[:10]:
            print(f"  NEW {p['kind']} {p['lines']}L: {p['repo_a']}:{p['path_a']} ↔ {p['repo_b']}:{p['path_b']}")
            print(f"::warning file={p['path_a']},line={p['start_a']}::new cross-repo clone with {p['repo_b']}:{p['path_b']} ({p['lines']} lines)")

        if args.max_new is not None and len(candidate_new) > args.max_new:
            print(
                "[cross-repo-clones] FAILED: new cross-repo clone pairs exceed --max-new; "
                "reuse the owning side or add an expiry-dated allowlist entry with a reason.",
                file=sys.stderr,
            )
            return 1
        print("[cross-repo-clones] report-only PASS" if args.max_new is None else "[cross-repo-clones] PASS")
        return 0
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
