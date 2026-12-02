"""pr_preflight_guard.py — pre-submission guard for SupremeAI PRs."""
from __future__ import annotations

import argparse
import contextlib
import json as _json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    with contextlib.suppress(Exception):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

BRANCH_RE = re.compile(r"^(feat|fix|chore|docs|ci|test|refactor|perf|bridge|hotfix|agent)/[a-z0-9][a-z0-9._/-]*$")
ISSUE_RE = re.compile(r"(Closes|Fixes|Refs|Resolves)\s+#\d+", re.IGNORECASE)
TOWER_SIG_RE = re.compile(r"##\s+Reflection Evidence", re.IGNORECASE)
VERIFY_SIG_RE = re.compile(r"(3[- ]?Tier|Test Evidence)", re.IGNORECASE)

# Six active domain prefixes for Federation boundary check
DOMAIN_PREFIXES = ("studio/", "gateway/", "core/", "browser/", "vscode/", "scripts/", "tests/", "docs/", ".agents/", ".github/")

def run(cmd): return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")

def check_branch(branch):
    if branch in ("main","master"): return []
    return [] if BRANCH_RE.match(branch) else [f"branch name {branch!r} invalid"]

def check_issue_ref(text):
    errs = []
    if not ISSUE_RE.search(text):
        errs.append("missing issue reference (Closes/Fixes/Refs/Resolves #N)")
    if not TOWER_SIG_RE.search(text):
        errs.append("missing '## Reflection Evidence' header (Tower verification signature)")
    if not VERIFY_SIG_RE.search(text):
        errs.append("missing '3-Tier Verify' or 'Test Evidence' section (Tower verification signature)")
    return errs

def check_boundary(files):
    existing = [f for f in files if Path(f).exists()]
    if not existing: return []
    r = run([sys.executable, "scripts/ci/boundary_sanitization_guard.py", "--files", *existing])
    return [l for l in (r.stdout+r.stderr).splitlines() if l.strip()] if r.returncode != 0 else []

def check_lint(files):
    errs = []
    for f in files:
        if f.endswith(".py") and Path(f).is_file():
            if run([sys.executable, "-m", "py_compile", f]).returncode != 0:
                errs.append(f"python syntax error: {f}")
        if f.endswith(".json") and Path(f).is_file():
            if run([sys.executable, "-c", "import json,sys; json.load(open(sys.argv[1],encoding='utf-8'))", f]).returncode != 0:
                errs.append(f"json syntax error: {f}")
    return errs

# Shield 1: Task-Scope Domain Fence
def check_scope_fence(branch: str | None, files: list[str]) -> list[str]:
    if not branch or not files:
        return []
    domain_tags = {
        "studio": "studio/",
        "gateway": "gateway/",
        "core": "core/",
        "browser": "browser/",
        "vscode": "vscode/",
    }
    matched_domain = None
    for tag in domain_tags:
        if f"/{tag}-" in branch or f"/{tag}/" in branch:
            matched_domain = tag
            break
    if not matched_domain:
        return []
    domain_tags[matched_domain]
    errs = []
    for f in files:
        f_norm = f.replace("\\", "/")
        if f_norm.startswith(("docs/", "tests/", ".agents/")):
            continue
        for other_tag, other_prefix in domain_tags.items():
            if other_tag != matched_domain and f_norm.startswith(other_prefix):
                errs.append(
                    f"cross-domain collision: branch {branch} is scoped to '{matched_domain}' "
                    f"but modified out-of-scope domain file '{f}'"
                )
    return errs

# Shield 2: Stale-Base
def check_stale_base() -> list[str]:
    r = run(["git", "rev-parse", "--verify", "origin/main"])
    if r.returncode != 0:
        return []
    r_behind = run(["git", "rev-list", "--count", "HEAD..origin/main"])
    if r_behind.returncode == 0:
        count = r_behind.stdout.strip()
        if count.isdigit() and int(count) > 0:
            return [
                (f"stale base: local branch is {count} commit(s) behind origin/main. "
                f"Rebase or merge origin/main to prevent overwriting co-landed agent work.")
            ]
    return []

# Shield 3: AST Anti-Regression
def check_ast_regressions(files: list[str]) -> list[str]:
    errs = []
    for f in files:
        if not (f.endswith(".py") and Path(f).is_file() and ("test_" in f or "tests/" in f)):
            continue
        r_diff = run(["git", "diff", "origin/main", "--", f])
        if r_diff.returncode == 0 and r_diff.stdout:
            deleted_tests = [
                line for line in r_diff.stdout.splitlines()
                if line.startswith(("-def test_", "-    def test_"))
            ]
            added_tests = [
                line for line in r_diff.stdout.splitlines()
                if line.startswith(("+def test_", "+    def test_"))
            ]
            if deleted_tests and len(deleted_tests) > len(added_tests):
                errs.append(
                    f"anti-regression alert: {len(deleted_tests)} test(s) deleted in '{f}'. "
                    f"Agents must not delete failing tests to pass CI."
                )
    return errs

# Shield 4: Semgrep Policy Shield
def check_semgrep(files: list[str]) -> list[str]:
    errs = []
    repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    cfg_path = os.path.join(repo_root, ".semgrep", "supremeai-invariants.yaml")
    if not os.path.isfile(cfg_path):
        return []
    if shutil.which("semgrep") is None:
        return []
    target_files = []
    for f in files:
        p = f if os.path.isabs(f) else os.path.join(repo_root, f)
        if os.path.isfile(p):
            target_files.append(p)
    if not target_files:
        return []
    r = run(["semgrep", "--config", cfg_path, "--quiet", "--json", *target_files])
    try:
        data = _json.loads(r.stdout or "{}")
        results = data.get("results", []) if isinstance(data, dict) else []
        for res in results:
            msg = (res.get("extra", {}) or {}).get("message") or res.get("message") or "semgrep finding"
            path = res.get("path", "?")
            line = (res.get("start") or {}).get("line", "?")
            errs.append(f"semgrep: {path}:{line} {msg}")
    except Exception as exc:
        import logging
        logging.getLogger(__name__).debug("Suppressed exception (%s)", type(exc).__name__)
    return errs

def check_runner_hierarchy(files: list[str]) -> list[str]:
    has_wf = not files or any(f.replace("\\", "/").startswith(".github/workflows/") for f in files)
    if not has_wf:
        return []
    repo_root = Path(__file__).resolve().parents[2]
    guard_script = repo_root / "scripts" / "ci" / "runner_hierarchy_guard.py"
    if not guard_script.is_file():
        return []
    r = run([sys.executable, str(guard_script), "--strict"])
    if r.returncode != 0:
        return [f"runner_hierarchy_guard failed: {line}" for line in (r.stdout + r.stderr).splitlines() if line.strip()]
    return []

def self_test():
    fails = 0
    if check_branch("feat/foo-bar"): fails+=1; print("FAIL branch-ok")
    else: print("PASS branch-ok")
    if not check_branch("badbranch"): fails+=1; print("FAIL branch-bad")
    else: print("PASS branch-bad")
    good_body = "Closes #123\n## Reflection Evidence\n3-Tier Verify passed"
    if check_issue_ref(good_body): fails+=1; print("FAIL issue-ok")
    else: print("PASS issue-ok")
    if not check_issue_ref("no ref"): fails+=1; print("FAIL issue-missing")
    else: print("PASS issue-missing")

    scope_bad = check_scope_fence("feat/studio-login", ["studio/src/app.ts", "core/engine/auth.py"])
    if not scope_bad: fails+=1; print("FAIL scope-bad")
    else: print("PASS scope-bad")

    scope_good = check_scope_fence("feat/studio-login", ["studio/src/app.ts", "docs/login.md"])
    if scope_good: fails+=1; print("FAIL scope-good")
    else: print("PASS scope-good")

    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p=os.path.join(d,"bad.py")
        open(p,"w").write("def broken(: pass\n")
        if not check_lint([p]): fails+=1; print("FAIL lint-bad")
        else: print("PASS lint-bad")
        p2=os.path.join(d,"good.py")
        open(p2,"w").write("x=1\n")
        if check_lint([p2]): fails+=1; print("FAIL lint-good")
        else: print("PASS lint-good")
    print("self-test: %d failure(s)" % fails)
    return 0 if fails==0 else 1

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--branch", default=None)
    ap.add_argument("--files", nargs="*", default=[])
    ap.add_argument("--pr-body", default=None)
    ap.add_argument("--check-stale", action="store_true", help="Check if branch is behind origin/main")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test: return self_test()
    errs = []
    if args.branch:
        errs += check_branch(args.branch)
        errs += check_scope_fence(args.branch, args.files)
    if args.pr_body:
        errs += check_issue_ref(Path(args.pr_body).read_text(encoding="utf-8", errors="replace"))
    if args.check_stale:
        errs += check_stale_base()
    errs += check_boundary(args.files)
    errs += check_lint(args.files)
    errs += check_runner_hierarchy(args.files)
    errs += check_ast_regressions(args.files)
    if args.files:
        errs += check_semgrep(args.files)
    if errs:
        print("pr_preflight_guard: FAIL")
        for e in errs: print(" -", e)
        return 1
    print("pr_preflight_guard: PASS")
    return 0

if __name__ == "__main__":
    sys.exit(main())
