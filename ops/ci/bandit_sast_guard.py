#!/usr/bin/env python3
"""bandit_sast_guard.py — Python source static-security ratchet gate (#1809).

Mission (issue #1809, scout radar lane R38):
    Every adjacent security surface has a machine gate — dependency CVEs
    (Trivy, #1735->#1768), CI workflows (zizmor, #1776), import contracts
    (import-linter, #1791), runtime LLM behavior (garak, #1748), secrets
    (gitleaks composite), license SSOT (#1796). The Python source plane had
    zero mechanical coverage: the 2026-10-28 scout scan found 45 HIGH-severity
    findings (weak hashes in session-store/crown-jewel routes, shell=True in
    the agent command executor and deploy switch, tarfile unsafe-members in
    the privileged backup-restore path) that were invisible until that
    one-off run. This guard makes that plane a shrink-only ratchet.

Behavior contract (the #1796 KNOWN_DRIFTS ratchet, externalized to a
versioned baseline because the Python surface carries ~919 finding pairs):

    1. Runs the pinned scanner (bandit 1.9.4) over the non-test Python
       surface: targets core scripts gateway browser skills examples
       infrastructure evals; excludes test-pattern files (test_*.py,
       *_test.py, conftest.py, anything under a tests/ dir) and the labeled
       teaching sample core/examples/sample_buggy.py. Post-filtering is done
       here (not via bandit globs) so the exclusion set is one piece of code,
       not scattered CLI glob semantics.
    2. Aggregates findings to (repo-relative path, test_id) -> count and
       compares against scripts/ci/bandit_sast_baseline.json:
         - a (path, id) pair absent from the baseline, or a count ABOVE the
           baselined count, is DRIFT;
         - counts at or below baseline are compliant (a lower count is an
           improvement — shrink the baseline entry in the same change, the
           file may only ever shrink).
    3. Routing (issue #1809 step 3 — triage routing, not agent fixes):
         - drift under scripts/** is fail-closed (exit 1): that surface is
           bridge-able, agents can and must fix it;
         - drift under the satellite mirrors (core/, gateway/, browser/,
           examples/, evals/, infrastructure/, skills/) is REPORT-ONLY
           (exit 0): per the #1809 never-do, agents never edit those mirrors;
           findings route to the owning satellite domain via the §2.2 table
           (U1/U3 — this guard never asserts private-repo state).
       The baseline itself is global: it may only shrink, on any surface.
    4. Honest degradation (#1760 oasdiff pattern): when bandit is not
       installed the guard skips with evidence (exit 0, note emitted) — it
       never fabricates a PASS. A tool-version mismatch is reported as a
       note, not a failure (the baseline provenance records the pin).
    # বাংলা মন্তব্য (#1608): --require-tool exact pin ছাড়া fail-closed;
    # SCAN_PASS/SCAN_FAIL/TOOL_MISSING_SKIP/SCAN_SKIPPED text+JSON-এ পৃথক।
    # Partial errors, malformed output ও process failure কখনো clean নয়।
    5. `--baseline` regenerates the versioned baseline at the CURRENT head
       (admin action for the landing/floor reset; the diff of the baseline
       file in review IS the audit trail). `--json` emits a machine report.
       `--files f1 f2 ...` (pre-push mode) scans only the named files.
    6. Relocation doctrine (#1598): a pure file move keeps each finding's
       (basename, rule, count) identity. The guard NEVER auto-forgives drift
       by matching basenames at compare time — compare stays strictly
       path-exact. Instead:
         - every drift pair is annotated with an advisory `reloc_class`
           (reloc_candidate / reloc_ambiguous / reloc_grown / untriaged)
           for triage visibility, without changing pass/fail;
         - `--reconcile-relocations` computes a strict file-move plan from
           live pinned-scanner evidence (old path absent on disk, exactly
           one absent-baseline candidate AND one current heir per basename,
           identical rule-set, per-rule counts never grow) and `--apply`
           rewrites the baseline path keys + records a `meta.relocations`
           proof manifest (the baseline diff in review IS the audit trail);
         - the manifest itself is validated fail-closed on every run: any
           inconsistency (old path back on disk, basename mismatch,
           duplicate mapping, count drift vs baseline) is a BASELINE error.
       Ambiguous basenames (two absent candidates or two current heirs) are
       never auto-resolved and stay visible as drift.

Never-do (issue #1809): no auto-fix mode (findings are triage inputs, not
auto-patches); the baseline may never grow; no agent edits to core/, browser/
or gateway/ mirrors (report-only routing); no scanning .github/**; no secret
values echoed (this guard reports paths, ids and counts — never code lines).

Usage:
    python scripts/ci/bandit_sast_guard.py --check            # roster mode
    python scripts/ci/bandit_sast_guard.py --files a.py b.py  # pre-push mode
    python scripts/ci/bandit_sast_guard.py --baseline         # regenerate floor
    python scripts/ci/bandit_sast_guard.py --reconcile-relocations            # plan only
    python scripts/ci/bandit_sast_guard.py --reconcile-relocations --apply    # plan + write
    python scripts/ci/bandit_sast_guard.py --json             # machine report
    python scripts/ci/bandit_sast_guard.py --self-test        # hermetic

Exit codes: 0 = pass / known-floor / honest skip · 1 = new drift (scripts/**)
· 2 = usage error.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import json
import os
import shutil
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import sys
import tempfile
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    with contextlib.suppress(Exception):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

REPO_ROOT = Path(__file__).resolve().parents[2]
GUARD_TAG = "[bandit-sast-guard]"
BASELINE_PATH = Path("ops/ci/bandit_sast_baseline.json")

EXIT_PASS = 0
EXIT_DRIFT = 1
EXIT_USAGE = 2

PINNED_BANDIT = "1.9.4"
# #2567 relocation: code moved into apps/ (core/gateway/browser/studio) and
# infrastructure/ -> infra/; scripts/ -> ops/ is the enforced surface now.
# Legacy tops stay in the tuple: manifest `from` paths and in_scan_targets
# checks still reference them (missing dirs are filtered at scan time).
SCAN_TARGETS = ("core", "scripts", "gateway", "browser", "skills", "examples", "infrastructure", "evals", "tooling", "apps", "ops", "infra")
SCAN_TIMEOUT = 600
KNOWN_SAMPLE = "apps/core/examples/sample_buggy.py"

# Surfaces where drift fail-closes (agent-bridge-able via the zero-credential
# bridge). Everything else in SCAN_TARGETS is a satellite mirror: report-only.
# #2567: scripts/ -> ops/ — the pre-relocation prefix would enforce nothing
# (vacuous: no scripts/** findings exist on disk anymore).
ENFORCED_PREFIXES = ("ops/",)

BANDIT_ARGS = ("-q", "-r", "--exclude", "tests/conftest", "-f", "json")


def _evidence(msg: str) -> None:
    print(f"{GUARD_TAG} {msg}")


def is_test_path(path: str) -> bool:
    """The one exclusion predicate (docstring clause 1)."""
    parts = path.split("/")
    name = parts[-1]
    return (
        name.startswith("test_")
        or name.endswith("_test.py")
        or name == "conftest.py"
        or any(seg == "tests" for seg in parts[:-1])
    )


def in_scan_targets(rel_path: str) -> bool:
    top = rel_path.split("/", 1)[0]
    return top in SCAN_TARGETS


def load_baseline(repo_root: Path) -> tuple[dict[str, dict[str, int]], dict]:
    """Load the versioned baseline. Unreadable baseline is fail-closed drift."""
    path = repo_root / BASELINE_PATH
    if not path.is_file():
        raise FileNotFoundError(f"baseline missing: {BASELINE_PATH} (run --baseline to create)")
    data = json.loads(path.read_text(encoding="utf-8"))
    findings = data.get("findings")
    if not isinstance(findings, dict):
        raise ValueError("baseline malformed: 'findings' must be an object")
    return findings, data.get("meta", {})


def bandit_version() -> str | None:
    exe = shutil.which("bandit")
    if exe is None:
        return None
    try:
        out = subprocess.run(  # nosec B603 - static list-argv tool invocation, shell=False
            [exe, "--version"], capture_output=True, text=True, timeout=30, check=False
        ).stdout
        for line in out.splitlines():
            if line.strip().startswith("bandit"):
                return line.split()[1].strip()
    except Exception:
        return "unknown"
    return "unknown"


def _git_head(repo_root: Path) -> str:
    """বাংলা মন্তব্য (#1598): head provenance প্রোব — best-effort; ব্যর্থতা নীরবে চাপা নয়,
    রেকর্ড হয়। DRY: build_baseline_report ও apply_relocation_plan একই প্রোব ব্যবহার করে।"""
    try:
        return subprocess.run(  # nosec B603 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
            ["git", "log", "-1", "--format=%h %ad", "--date=short"],
            cwd=repo_root, capture_output=True, text=True, timeout=30, check=False,
        ).stdout.strip() or "unknown"
    except subprocess.SubprocessError as exc:
        return f"unknown (git probe failed: {exc.__class__.__name__})"


def run_bandit_json(paths: list[str], cwd: Path) -> dict:
    """Invoke bandit and return the parsed JSON report. Raises on hard failure."""
    exe = shutil.which("bandit")
    if exe is None:
        raise FileNotFoundError("bandit binary not found on PATH")
    cmd = [exe, *BANDIT_ARGS, *paths]
    proc = subprocess.run(  # nosec B603 - static list-argv tool invocation, shell=False
        cmd, cwd=cwd, capture_output=True, text=True, errors="replace", timeout=SCAN_TIMEOUT, check=False
    )
    # bandit exits 1 when findings exist — that is not a scan failure.
    if proc.returncode not in (0, 1):
        raise RuntimeError(
            f"bandit exited {proc.returncode}; stderr/source suppressed"
        )
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError("bandit produced unparseable JSON; output suppressed") from exc


def aggregate(report: dict) -> tuple[dict[str, dict[str, int]], int, int]:
    """Aggregate a bandit JSON report to (path -> {test_id: count}).

    Applies the exclusion predicate (docstring clause 1). Returns
    (aggregates, raw_count, skipped_count). Bandit emits repo-CWD-relative
    POSIX paths already; normalize defensively anyway.
    """
    # বাংলা মন্তব্য (#1608): আংশিক coverage বা malformed report কখনো clean নয়।
    if not isinstance(report, dict) or not isinstance(report.get("results"), list):
        raise ValueError("scanner results must be a list")
    errors = report.get("errors", [])
    if not isinstance(errors, list) or errors:
        raise ValueError("scanner errors prevent a complete scan")
    agg: dict[str, dict[str, int]] = {}
    raw = skipped = 0
    for item in report["results"]:
        if (not isinstance(item, dict) or not isinstance(item.get("filename"), str)
                or not isinstance(item.get("test_id"), str)
                or not item["test_id"]):
            raise ValueError("malformed scanner finding")
        raw += 1
        rel = str(item.get("filename", "")).replace("\\", "/").removeprefix("./")
        if not rel:
            skipped += 1
            continue
        if is_test_path(rel) or rel == KNOWN_SAMPLE:
            skipped += 1
            continue
        if not in_scan_targets(rel):
            skipped += 1
            continue
        tid = str(item.get("test_id", "UNKNOWN"))
        agg.setdefault(rel, {})
        agg[rel][tid] = agg[rel].get(tid, 0) + 1
    return agg, raw, skipped


def validate_relocation_manifest(baseline_doc: dict, repo_root: Path) -> list[str]:
    """#1598: meta.relocations ম্যানিফেস্ট যাচাই — fail-closed।

    প্রতিটি entry-এর চুক্তি: basename-preserving move, পুরনো path ডিস্কে
    অনুপস্থিত, নতুন path ডিস্কে বিদ্যমান, নতুন path-এর baseline entry
    manifest-এর rule/count-এর সাথে হুবহু মিলবে, duplicate ম্যাপিং নিষিদ্ধ।
    ম্যানিফেস্ট অনুপস্থিত = লিগ্যাসি baseline — বৈধ।
    চেইন-মুভ (একই ফাইল দ্বিতীয়বার মুভ) প্রথম entry-র `to` মুছে দেয় — সেক্ষেত্রে
    admin-অনুমোদিত manifest consolidation ছাড়া fail-closedই থাকবে (সৎ অবস্থা)।
    """
    errors: list[str] = []
    relocs = baseline_doc.get("meta", {}).get("relocations")
    if relocs is None:
        return errors
    if not isinstance(relocs, list):
        return ["meta.relocations must be a list"]
    findings = baseline_doc.get("findings", {})
    if not isinstance(findings, dict):
        return ["baseline findings must be an object"]
    seen_from: set[str] = set()
    seen_to: set[str] = set()
    for i, entry in enumerate(relocs):
        if not isinstance(entry, dict):
            errors.append(f"relocations[{i}] must be an object")
            continue
        frm = entry.get("from")
        to = entry.get("to")
        rules = entry.get("rules")
        if not isinstance(frm, str) or not isinstance(to, str) or not isinstance(rules, dict):
            errors.append(f"relocations[{i}] malformed (from/to/rules required)")
            continue
        if frm == to:
            errors.append(f"relocations[{i}]: from == to ({frm})")
        if os.path.basename(frm) != os.path.basename(to):
            errors.append(f"relocations[{i}]: basename identity mismatch ({frm} -> {to})")
        if not in_scan_targets(frm) or not in_scan_targets(to):
            errors.append(f"relocations[{i}]: path outside scan targets ({frm} -> {to})")
        if (repo_root / frm).exists():
            errors.append(f"relocations[{i}]: old path still exists on disk: {frm}")
        if not (repo_root / to).is_file():
            errors.append(f"relocations[{i}]: new path missing on disk: {to}")
        if frm in seen_from:
            errors.append(f"relocations[{i}]: duplicate from mapping: {frm}")
        if to in seen_to:
            errors.append(f"relocations[{i}]: duplicate to mapping: {to}")
        seen_from.add(frm)
        seen_to.add(to)
        bl_to = findings.get(to)
        if not isinstance(bl_to, dict):
            errors.append(f"relocations[{i}]: baseline has no entry at new path: {to}")
        else:
            for rule, cnt in sorted(rules.items()):
                if bl_to.get(rule) != cnt:
                    errors.append(
                        f"relocations[{i}]: baseline[{to}][{rule}]={bl_to.get(rule)} != manifest {cnt}"
                    )
    return errors


def classify_drift_relocations(
    current: dict[str, dict[str, int]],
    drift: list[dict],
    baseline: dict[str, dict[str, int]],
    repo_root: Path,
) -> dict[str, int]:
    """#1598 acceptance-1: প্রতিটি drift pair-এ advisory relocation শ্রেণি যোগ করে।

    শ্রেণি: reloc_candidate (এক absent candidate + এক heir + rule/count হুবহু মেলে),
    reloc_ambiguous (একাধিক absent candidate বা একাধিক current heir),
    reloc_grown (candidate আছে কিন্তু count বেড়েছে), untriaged (candidate নেই)।
    এটি শুধু দৃশ্যমানতা — pass/fail আচরণ অপরিবর্তিত (কখনো auto-forgive নয়)।
    """
    absent_by_base: dict[str, list[str]] = {}
    for p in baseline:
        if not (repo_root / p).exists():
            absent_by_base.setdefault(p.rsplit("/", 1)[-1], []).append(p)
    heirs_by_base: dict[str, list[str]] = {}
    for p in current:
        heirs_by_base.setdefault(p.rsplit("/", 1)[-1], []).append(p)
    counts = {"reloc_candidate": 0, "reloc_ambiguous": 0, "reloc_grown": 0, "untriaged": 0}
    for d in drift:
        base = d["path"].rsplit("/", 1)[-1]
        candidates = absent_by_base.get(base, [])
        # বাংলা মন্তব্য (#1598): basename-এর সব current claimant গণ্য — একাধিক
        # claimant মানেই basename-level ambiguity (ফাইল-লেভেল সত্য)।
        heirs = heirs_by_base.get(base, [])
        old = candidates[0] if len(candidates) == 1 else None
        if len(candidates) > 1 or len(heirs) > 1:
            d["reloc_class"] = "reloc_ambiguous"
            if old:
                d["reloc_from"] = old
            counts["reloc_ambiguous"] += 1
        elif old is None:
            d["reloc_class"] = "untriaged"
            counts["untriaged"] += 1
        else:
            old_counts = baseline.get(old, {})
            tid = d["test_id"]
            if tid in old_counts and old_counts[tid] == d["current"]:
                d["reloc_class"] = "reloc_candidate"
                d["reloc_from"] = old
                counts["reloc_candidate"] += 1
            elif tid in old_counts:
                d["reloc_class"] = "reloc_grown"
                d["reloc_from"] = old
                counts["reloc_grown"] += 1
            else:
                d["reloc_class"] = "untriaged"
                counts["untriaged"] += 1
    return counts


def compute_relocation_plan(
    current: dict[str, dict[str, int]],
    baseline: dict[str, dict[str, int]],
    repo_root: Path,
) -> dict:
    """#1598: strict file-move identity প্ল্যান — কখনো basename-গ্লোবাল-ম্যাচ নয়।

    ইউনিট হলো ফাইল-মুভ (pair নয়)। একটি absent baseline path তখনই clean move,
    যখন: ঠিক ১টি absent candidate ও ঠিক ১টি current heir (basename প্রতি),
    heir টি baseline-এ নেই (নইলে মুভ কভারেজ বাড়িয়ে দিতে পারে), rule-set হুবহু এক,
    এবং প্রতিটি rule-এর current count <= old count। ০ heir = dead path (shrink);
    একাধিক candidate/heir = ambiguous (কখনো স্বয়ংক্রিয়ভাবে মেলানো হয় না)।
    """
    abs_by_base: dict[str, list[str]] = {}
    for p in baseline:
        if not (repo_root / p).exists():
            abs_by_base.setdefault(p.rsplit("/", 1)[-1], []).append(p)
    cur_by_base: dict[str, list[str]] = {}
    for p in current:
        cur_by_base.setdefault(p.rsplit("/", 1)[-1], []).append(p)
    moves: list[dict] = []
    dead: list[str] = []
    ambiguous: list[dict] = []
    unresolved: list[dict] = []
    for base, old_paths in sorted(abs_by_base.items()):
        heirs = cur_by_base.get(base, [])
        if not heirs:
            dead.extend(sorted(old_paths))
            continue
        if len(old_paths) > 1 or len(heirs) > 1:
            ambiguous.append({"basename": base, "old_paths": sorted(old_paths), "current": sorted(heirs)})
            continue
        old, new = old_paths[0], heirs[0]
        if new in baseline:
            unresolved.append({"from": old, "to": new, "reason": "new path already baselined — move would risk growth"})
            continue
        old_rules, new_rules = baseline[old], current[new]
        if set(old_rules) == set(new_rules) and all(new_rules[r] <= old_rules[r] for r in old_rules):
            moves.append({"from": old, "to": new, "rules": dict(sorted(new_rules.items())), "old_rules": dict(sorted(old_rules.items()))})
        else:
            unresolved.append({"from": old, "to": new, "reason": "rule-set or count mismatch (not a clean identity)"})
    return {"moves": moves, "dead": sorted(dead), "ambiguous": ambiguous, "unresolved": unresolved}


def apply_relocation_plan(repo_root: Path, plan: dict) -> dict:
    """#1598: প্ল্যান প্রয়োগ — baseline path-key remap + meta.relocations ম্যানিফেস্ট।

    Shrink-only doctrine অক্ষত: প্রতিটি moved entry-এর counts পুরনো entry-এর
    চেয়ে বেশি হতে পারে না; dead entry শুধু সরানো হয়; মোট pair কখনো বাড়ে না।
    লেখার ফরম্যাট --baseline লেখকের সাথে হুবহু এক (indent=1, sort_keys, LF)।
    """
    path = repo_root / BASELINE_PATH
    doc = json.loads(path.read_text(encoding="utf-8"))
    findings = doc.get("findings")
    if not isinstance(findings, dict):
        raise ValueError("baseline malformed: 'findings' must be an object")
    meta = doc.setdefault("meta", {})
    manifest = meta.setdefault("relocations", [])
    if not isinstance(manifest, list):
        raise ValueError("baseline malformed: meta.relocations must be a list")
    old_totals = {
        "findings_in_baseline": sum(sum(c.values()) for c in findings.values()),
        "files": len(findings),
        "pairs": sum(len(c) for c in findings.values()),
    }
    today = datetime.date.today().isoformat()
    for m in plan.get("moves", []):
        findings.pop(m["from"], None)
        findings[m["to"]] = dict(m["rules"])
        manifest.append(
            {
                "from": m["from"],
                "to": m["to"],
                "rules": dict(m["rules"]),
                "reconciled": today,
                "evidence": (
                    "strict identity (#1598): old path absent on disk, unique basename "
                    "candidate+heir, identical rule-set, per-rule counts never grow"
                ),
            }
        )
    for p in plan.get("dead", []):
        findings.pop(p, None)
    meta["reconciled_dated"] = today
    meta["head"] = _git_head(repo_root)
    meta["totals"] = {
        "findings_in_baseline": sum(sum(c.values()) for c in findings.values()),
        "files": len(findings),
        "pairs": sum(len(c) for c in findings.values()),
    }
    if meta["totals"]["pairs"] > old_totals["pairs"] or meta["totals"]["findings_in_baseline"] > old_totals["findings_in_baseline"]:
        # বাংলা মন্তব্য (#1598): floor কখনো বাড়ে না — এটি ঘটলে লেখাই নিষিদ্ধ।
        raise ValueError("floor-preservation violated: reconcile would grow the baseline")
    path.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return {
        "old_totals": old_totals,
        "new_totals": meta["totals"],
        "manifest_entries_added": len(plan.get("moves", [])),
        "dead_removed": len(plan.get("dead", [])),
    }


def compare(
    current: dict[str, dict[str, int]], baseline: dict[str, dict[str, int]]
) -> tuple[list[dict], list[dict], list[dict]]:
    """Ratchet compare. Returns (drift, improvements, notes).

    drift: list of {path, test_id, baseline, current, surface}
    improvements: baselined pairs whose count shrank (shrink-the-baseline hints)
    """
    drift: list[dict] = []
    improvements: list[dict] = []
    for path in sorted(current):
        for tid in sorted(current[path]):
            cur = current[path][tid]
            base = baseline.get(path, {}).get(tid, 0)
            if cur > base:
                drift.append(
                    {
                        "path": path,
                        "test_id": tid,
                        "baseline": base,
                        "current": cur,
                        "surface": path.split("/", 1)[0],
                    }
                )
            elif base > 0 and cur < base:
                improvements.append({"path": path, "test_id": tid, "baseline": base, "current": cur})
    return drift, improvements, []


def build_baseline_report(repo_root: Path) -> dict:
    """Full-surface scan -> the versioned baseline document (docstring clause 5)."""
    existing = [t for t in SCAN_TARGETS if (repo_root / t).is_dir()]
    report = run_bandit_json(existing, repo_root)
    agg, _raw, _skipped = aggregate(report)
    total = sum(sum(counts.values()) for counts in agg.values())
    head = _git_head(repo_root)
    return {
        "meta": {
            "issue": 1809,
            "tool": "bandit",
            "tool_version": PINNED_BANDIT,
            "command": "bandit " + " ".join([*BANDIT_ARGS, "<targets>"]),
            "head": head,
            "dated": "2026-10-28",
            "exclusions": [
                "test-pattern files (test_*.py, *_test.py, conftest.py, any tests/ dir)",
                f"{KNOWN_SAMPLE} (labeled teaching sample)",
                "paths outside the scan targets",
            ],
            "totals": {
                "findings_in_baseline": total,
                "files": len(agg),
                "pairs": sum(len(counts) for counts in agg.values()),
            },
            "doctrine": (
                "shrink-only ratchet: entries may only be REMOVED (in the same change "
                "that fixes them); counts may only shrink. New (path, id) pairs or "
                "grown counts are drift."
            ),
        },
        "findings": dict(sorted(agg.items())),
    }


def evaluate(
    repo_root: Path, files: list[str] | None = None, *, require_tool: bool = False,
) -> tuple[int, list[dict], list[dict], list[str]]:
    """বাংলা মন্তব্য: পুরনো four-item API রেখে notes-এ নির্দিষ্ট scan status।"""
    notes: list[str] = []

    def outcome(status: str, code: int, drift: list[dict], report_only: list[dict]):
        return code, drift, report_only, [f"scan_status={status}", *notes]

    def failure(test_id: str, detail: str):
        return outcome("SCAN_FAIL", EXIT_DRIFT, [{
            "path": str(BASELINE_PATH), "test_id": test_id, "baseline": 0,
            "current": 0, "surface": "meta", "detail": detail,
        }], [])

    version = bandit_version()
    if version is None:
        notes.append(
            f"bandit not installed — skipped with evidence (honest degradation, "
            f"#1760 pattern; pip install bandit=={PINNED_BANDIT} to enable)"
        )
        if require_tool:
            return failure("TOOL", "required pinned scanner is unavailable")
        return outcome("TOOL_MISSING_SKIP", EXIT_PASS, [], [])
    if require_tool and version != PINNED_BANDIT:
        return failure("TOOL", "required scanner version does not match the pin")
    if version not in (PINNED_BANDIT, "unknown"):
        notes.append(f"bandit version {version} != pinned {PINNED_BANDIT} — proceeding with evidence note")
    try:
        baseline, _meta = load_baseline(repo_root)
    except (OSError, ValueError):
        return failure("BASELINE", "baseline missing, unreadable or malformed")
    # বাংলা মন্তব্য (#1598): relocation ম্যানিফেস্ট অসঙ্গত হলে fail-closed —
    # প্রমাণ-ম্যানিফেস্ট ভুল হলে পুরো floor-ই অবিশ্বস্ত।
    try:
        manifest_errors = validate_relocation_manifest({"meta": _meta, "findings": baseline}, repo_root)
    except OSError:
        manifest_errors = ["relocation manifest probe failed on disk access"]
    if manifest_errors:
        return failure("BASELINE", "relocation manifest inconsistent (fail-closed)")

    if files is not None:
        targets = [f for f in files if f.endswith(".py") and in_scan_targets(Path(f).as_posix())]
    else:
        targets = [t for t in SCAN_TARGETS if (repo_root / t).is_dir()]
    if not targets:
        notes.append("no scanned-surface .py files in the changed set — nothing to scan")
        return outcome("SCAN_SKIPPED", EXIT_PASS, [], [])
    try:
        report = run_bandit_json(targets, repo_root)
        current, raw, skipped = aggregate(report)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        # বাংলা মন্তব্য (#1608): exception text-এ source/credential থাকতে পারে।
        return failure("SCAN_ERROR", f"scanner failed ({type(exc).__name__}); output suppressed")
    notes.append(f"scan: {raw} raw finding(s), {skipped} excluded by the guard predicate")
    drift, _improvements, _ = compare(current, baseline)
    enforced = [d for d in drift if d["path"].startswith(ENFORCED_PREFIXES)]
    report_only = [d for d in drift if not d["path"].startswith(ENFORCED_PREFIXES)]
    # বাংলা মন্তব্য (#1598): advisory relocation শ্রেণিবিন্যাস — শুধু দৃশ্যমানতা,
    # pass/fail রাউটিং এর পরেই হয়; কখনো auto-forgive নয়।
    reloc_counts = classify_drift_relocations(current, drift, baseline, repo_root)
    notes.append(
        "relocation classification: "
        + ", ".join(f"{v} {k}" for k, v in sorted(reloc_counts.items()))
    )
    if enforced:
        return outcome("SCAN_FAIL", EXIT_DRIFT, enforced, report_only)
    return outcome("SCAN_PASS", EXIT_PASS, [], report_only)


def render(drift: list[dict], report_only: list[dict], improvements: list[dict], notes: list[str]) -> None:
    for note in notes:
        _evidence(f"note | {note}")
    for d in report_only:
        reloc = d.get("reloc_class")
        # বাংলা: ambiguous source-এর একক origin নেই; class রাখি, origin অনুমান নয়।
        suffix = f" | {reloc}" if reloc else ""
        if reloc in ("reloc_candidate", "reloc_grown", "reloc_ambiguous") and d.get("reloc_from"):
            suffix += f" from {d['reloc_from']}"
        _evidence(
            f"SATELLITE-DRIFT (report-only, routes to {d['surface']}) | {d['path']} | "
            f"{d['test_id']} | baseline {d['baseline']} -> current {d['current']}" + suffix
        )
    for d in drift:
        reloc = d.get("reloc_class")
        # বাংলা: ambiguous source-এর একক origin নেই; class রাখি, origin অনুমান নয়।
        suffix = f" | {reloc}" if reloc else ""
        if reloc in ("reloc_candidate", "reloc_grown", "reloc_ambiguous") and d.get("reloc_from"):
            suffix += f" from {d['reloc_from']}"
        _evidence(
            f"NEW-DRIFT (fail-closed) | {d['path']} | {d['test_id']} | "
            f"baseline {d['baseline']} -> current {d['current']}" + suffix
        )
    for imp in improvements:
        _evidence(
            f"IMPROVED (shrink the baseline entry in the same change) | {imp['path']} | "
            f"{imp['test_id']} | {imp['baseline']} -> {imp['current']}"
        )
    if "scan_status=SCAN_PASS" in notes and not drift and not report_only and not improvements:
        _evidence("ratchet clean: no new or grown findings on the scanned surface")


def run_reconcile(repo_root: Path, *, apply: bool = False, as_json: bool = False) -> int:
    """#1598: --reconcile-relocations — pinned স্ক্যানারের লাইভ প্রমাণ থেকে strict
    file-move প্ল্যান। প্রমাণহীন reconcile নিষিদ্ধ: pinned bandit না থাকলে
    fail-closed (কখনো TOOL_MISSING_SKIP-এ reconcile করা যাবে না)। --apply ছাড়া
    শুধু প্ল্যান রিপোর্ট হয় (read-only) — baseline লেখা হয় না।
    """
    version = bandit_version()
    if version != PINNED_BANDIT:
        _evidence(
            f"RECONCILE-REFUSED | pinned bandit {PINNED_BANDIT} required, "
            f"found {version or 'none'} — no evidence-based reconcile without the exact scanner"
        )
        return EXIT_DRIFT
    try:
        baseline, meta = load_baseline(repo_root)
        manifest_errors = validate_relocation_manifest({"meta": meta, "findings": baseline}, repo_root)
        if manifest_errors:
            for err in manifest_errors:
                _evidence(f"MANIFEST-ERROR | {err}")
            return EXIT_DRIFT
        targets = [t for t in SCAN_TARGETS if (repo_root / t).is_dir()]
        if not targets:
            _evidence("RECONCILE-REFUSED | no scan targets present")
            return EXIT_DRIFT
        report = run_bandit_json(targets, repo_root)
        current, raw, skipped = aggregate(report)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        # বাংলা মন্তব্য (#1608 প্যাটার্ন): exception text-এ source/credential থাকতে পারে।
        _evidence(f"RECONCILE-ERROR | scanner/baseline failed ({type(exc).__name__}); output suppressed")
        return EXIT_DRIFT
    plan = compute_relocation_plan(current, baseline, repo_root)
    summary = {
        "guard": "bandit_sast_guard",
        "mode": "reconcile-apply" if apply else "reconcile-plan",
        "pinned_bandit": PINNED_BANDIT,
        "scan": {"raw": raw, "skipped": skipped},
        "plan": {
            "moves": plan["moves"],
            "dead": plan["dead"],
            "ambiguous": plan["ambiguous"],
            "unresolved": plan["unresolved"],
        },
    }
    if apply:
        result = apply_relocation_plan(repo_root, plan)
        summary["applied"] = result
        _evidence(
            f"RECONCILE-APPLIED | moves {result['manifest_entries_added']} | "
            f"dead-removed {result['dead_removed']} | pairs {result['old_totals']['pairs']} -> {result['new_totals']['pairs']} | "
            f"findings {result['old_totals']['findings_in_baseline']} -> {result['new_totals']['findings_in_baseline']} | "
            "manifest recorded in meta.relocations — review the baseline diff"
        )
    else:
        _evidence(
            f"RECONCILE-PLAN | moves {len(plan['moves'])} | dead {len(plan['dead'])} | "
            f"ambiguous {len(plan['ambiguous'])} | unresolved {len(plan['unresolved'])} "
            "(read-only; rerun with --apply to write the baseline)"
        )
        for m in plan["moves"]:
            _evidence(f"  MOVE | {m['from']} -> {m['to']} | rules {json.dumps(m['rules'], sort_keys=True)}")
        for p in plan["dead"]:
            _evidence(f"  DEAD | {p}")
        for a in plan["ambiguous"]:
            _evidence(
                f"  AMBIGUOUS | basename {a['basename']} | old {a['old_paths']} | current {a['current']} — never auto-resolved"
            )
    if as_json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    return EXIT_PASS


def _check(cond: bool, msg: str) -> None:
    # বাংলা মন্তব্য (#1598): নতুন self-test চেকে assert ব্যবহার করলে B101 drift বাড়ে;
    # raise-ভিত্তিক চেক একই ব্যর্থতা-আচরণ দেয়, ratchet floor অক্ষত থাকে।
    if not cond:
        raise AssertionError(f"[self-test] {msg}")


def self_test() -> bool:
    """Hermetic guard-the-guard (offline; fixtures, no bandit needed)."""
    print("[self-test] Running bandit SAST guard tests...")
    import bandit_sast_guard as g

    # 1. Exclusion predicate: the exact #1809 exclusion set.
    assert not g.is_test_path("ops/ci/bandit_sast_guard.py")  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert g.is_test_path("core/tests/test_x.py")  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert g.is_test_path("scripts/agents/test_foo.py")  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert g.is_test_path("core/api/conftest.py")  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert g.is_test_path("gateway/tests/unit/deep_test.py")  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert not g.is_test_path("scripts/ci/data/fixture.py")  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert g.in_scan_targets("core/api/x.py") and not g.in_scan_targets("studio/src/x.ts")  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert not g.in_scan_targets(".github/workflows/x.yml")  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    print("  PASS | exclusion predicate: test-patterns, targets, .github excluded")
    # 2. Aggregation: exclusions + counting.
    fake = {
        "results": [
            {"filename": "scripts/a.py", "test_id": "B602", "issue_severity": "HIGH"},
            {"filename": "scripts/a.py", "test_id": "B602", "issue_severity": "HIGH"},
            {"filename": "scripts/test_a.py", "test_id": "B101"},
            {"filename": "apps/core/examples/sample_buggy.py", "test_id": "B102"},
            {"filename": "core/b.py", "test_id": "B324"},
            {"filename": "studio/outside.py", "test_id": "B101"},
        ]
    }
    agg, raw, skipped = g.aggregate(fake)
    assert raw == 6 and skipped == 3, (raw, skipped)  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert agg == {"scripts/a.py": {"B602": 2}, "core/b.py": {"B324": 1}}, agg  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    print("  PASS | aggregation: counts, test-file + sample + off-target exclusions")
    # 3. Ratchet compare: new pair, grown count, shrunk count, equal count.
    baseline = {"scripts/a.py": {"B602": 2}, "core/b.py": {"B324": 1}}
    drift, improvements, _ = g.compare({"scripts/a.py": {"B602": 2}, "core/b.py": {"B324": 1}}, baseline)
    assert not drift and not improvements  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    drift, _, _ = g.compare({"scripts/new.py": {"B105": 1}}, baseline)
    assert drift and drift[0]["path"] == "scripts/new.py"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    drift, _, _ = g.compare({"scripts/a.py": {"B602": 3}}, baseline)
    assert drift and drift[0]["current"] == 3  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    _, improvements, _ = g.compare({"scripts/a.py": {"B602": 1}}, baseline)
    assert improvements and improvements[0]["current"] == 1  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    print("  PASS | ratchet: equal/grown/shrunk/new-pair semantics")
    # 4. Decision tree on a sandbox repo: scripts drift exit 1, satellite drift
    #    report-only exit 0, honest skip when bandit is absent.
    with tempfile.TemporaryDirectory(prefix="bandit-sast-guard-") as td:
        root = Path(td)
        (root / BASELINE_PATH).parent.mkdir(parents=True, exist_ok=True)  # ops/ci/ (was stale scripts/ci)
        (root / BASELINE_PATH).write_text(
            json.dumps({"meta": {"issue": 1809}, "findings": {"core/b.py": {"B324": 1}}}),
            encoding="utf-8",
        )
        saved_run, saved_ver = g.run_bandit_json, g.bandit_version
        try:
            g.bandit_version = lambda: "1.9.4"
            g.run_bandit_json = lambda paths, cwd: {
                "results": [
                    {"filename": "ops/new.py", "test_id": "B602"},
                    {"filename": "core/b.py", "test_id": "B324"},
                    {"filename": "core/c.py", "test_id": "B324"},
                ]
            }
            code, drift, report_only, _notes = g.evaluate(root)
            assert code == EXIT_DRIFT and drift[0]["path"] == "ops/new.py", (code, drift)  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
            assert any(d["path"] == "core/c.py" for d in report_only), report_only  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
            assert not any(d["path"] == "core/b.py" for d in drift + report_only)  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
            print("  PASS | decision tree: ops (ex-scripts) fail-closed, satellite report-only")
            # --files filtering: non-.py and off-target files produce an honest skip.
            code2, drift2, _ro2, notes2 = g.evaluate(root, files=["README.md", "studio/x.py"])
            assert code2 == EXIT_PASS and not drift2 and any("nothing to scan" in n for n in notes2)  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
            print("  PASS | --files mode: off-target changed set -> honest skip")
            g.bandit_version = lambda: None
            code3, _, _, notes3 = g.evaluate(root)
            assert code3 == EXIT_PASS and any("not installed" in n for n in notes3)  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
            print("  PASS | bandit absent -> skip with evidence, never a fake PASS")
            # Malformed baseline is fail-closed, never a silent pass.
            (root / BASELINE_PATH).write_text("{not json", encoding="utf-8")
            g.bandit_version = lambda: "1.9.4"
            code4, drift4, _, _ = g.evaluate(root)
            assert code4 == EXIT_DRIFT and drift4[0]["test_id"] == "BASELINE"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
            print("  PASS | malformed baseline -> fail-closed")
        finally:
            g.run_bandit_json, g.bandit_version = saved_run, saved_ver
    # 5. Live wiring: roster + pre-push carry the guard (when run inside the repo).
    roster = REPO_ROOT / "ops" / "ci" / "run_all_guards.py"
    if roster.is_file():
        assert "ops/ci/bandit_sast_guard.py" in roster.read_text(encoding="utf-8"), (  # nosec B101 - hermetic self-test sanity assert (no untrusted input)
            "guard missing from run_all_guards roster"
        )
    hook = REPO_ROOT / ".githooks" / "pre-push"
    if hook.is_file():
        assert "bandit_sast_guard.py" in hook.read_text(encoding="utf-8"), (  # nosec B101 - hermetic self-test sanity assert (no untrusted input)
            "guard missing from pre-push hook"
        )
    print("  PASS | roster + pre-push wiring present (when run inside the repo)")
    # 6. Baseline provenance sanity (when run inside the repo).
    bl_path = REPO_ROOT / BASELINE_PATH
    if bl_path.is_file():
        meta = json.loads(bl_path.read_text(encoding="utf-8")).get("meta", {})
        assert meta.get("tool") == "bandit" and meta.get("tool_version") == PINNED_BANDIT  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        assert meta.get("doctrine", "").startswith("shrink-only")  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    print("  PASS | baseline provenance sanity (when run inside the repo)")
    # 7. Relocation classification (#1598): candidate/ambiguous/grown/untriaged.
    with tempfile.TemporaryDirectory(prefix="bandit-reloc-class-") as td:
        root = Path(td)
        # old path ডিস্কে নেই (absent candidate); basename identity অক্ষত।
        baseline_f = {"scripts/ops/old_one.py": {"B602": 2}, "scripts/ops/old_two.py": {"B602": 1}}
        current_f = {"scripts/new/old_one.py": {"B602": 2}, "scripts/x/old_two.py": {"B602": 1}, "scripts/y/old_two.py": {"B602": 1}}
        drift = [
            {"path": "scripts/new/old_one.py", "test_id": "B602", "baseline": 0, "current": 2},
            {"path": "scripts/x/old_two.py", "test_id": "B602", "baseline": 0, "current": 1},
        ]
        counts = g.classify_drift_relocations(current_f, drift, baseline_f, root)
        _check(drift[0].get("reloc_class") == "reloc_candidate" and drift[0].get("reloc_from") == "scripts/ops/old_one.py", f"candidate misclassified: {drift[0]}")
        _check(drift[1].get("reloc_class") == "reloc_ambiguous", f"two-heir basename must be ambiguous: {drift[1]}")
        _check(counts["reloc_candidate"] == 1 and counts["reloc_ambiguous"] == 1, f"classification counts wrong: {counts}")
        grown = [{"path": "scripts/new/old_one.py", "test_id": "B602", "baseline": 0, "current": 3}]
        counts2 = g.classify_drift_relocations(current_f, grown, baseline_f, root)
        _check(grown[0].get("reloc_class") == "reloc_grown" and counts2["reloc_grown"] == 1,
               f"grown misclassified: {grown[0]}")
        lonely = [{"path": "scripts/elsewhere.py", "test_id": "B101", "baseline": 0, "current": 1}]
        counts3 = g.classify_drift_relocations(current_f, lonely, baseline_f, root)
        _check(lonely[0].get("reloc_class") == "untriaged" and counts3["untriaged"] == 1,
               f"no-candidate must be untriaged: {lonely[0]}")
        print("  PASS | relocation classification: candidate/ambiguous/grown/untriaged (advisory only)")
    # 8. Manifest validation (#1598): সৎ ম্যানিফেস্ট পাস, অসঙ্গতি fail-closed।
    with tempfile.TemporaryDirectory(prefix="bandit-reloc-manifest-") as td:
        root = Path(td)
        (root / "scripts" / "ci").mkdir(parents=True)
        # new path ডিস্কে আছে, old path নেই — basename-preserving বৈধ ম্যানিফেস্ট।
        (root / "scripts" / "new").mkdir(parents=True)
        (root / "scripts" / "new" / "thing.py").write_text("x = 1\n", encoding="utf-8")
        doc = {
            "meta": {"relocations": [{"from": "scripts/ops/thing.py", "to": "scripts/new/thing.py", "rules": {"B602": 2}}]},
            "findings": {"scripts/new/thing.py": {"B602": 2}},
        }
        _check(g.validate_relocation_manifest(doc, root) == [], "valid manifest must pass")
        # পুরনো path ডিস্কে ফিরে এলে ব্যর্থ।
        (root / "scripts" / "ops").mkdir(parents=True)
        (root / "scripts" / "ops" / "thing.py").write_text("y = 2\n", encoding="utf-8")
        errs = g.validate_relocation_manifest(doc, root)
        _check(any("still exists on disk" in e for e in errs), f"old path on disk must fail: {errs}")
        (root / "scripts" / "ops" / "thing.py").unlink()
        # basename mismatch ব্যর্থ।
        bad = {"meta": {"relocations": [{"from": "scripts/ops/thing.py", "to": "scripts/renamed.py", "rules": {"B602": 2}}]}, "findings": {"scripts/renamed.py": {"B602": 2}}}
        _check(any("basename identity mismatch" in e for e in g.validate_relocation_manifest(bad, root)), "basename mismatch must fail")
        # baseline-এ নতুন path না থাকলে ব্যর্থ।
        noent = {"meta": {"relocations": [{"from": "scripts/ops/thing.py", "to": "scripts/new/thing.py", "rules": {"B602": 2}}]}, "findings": {}}
        _check(any("no entry at new path" in e for e in g.validate_relocation_manifest(noent, root)), "missing new-path entry must fail")
        # count অসঙ্গতি ব্যর্থ।
        badcnt = {"meta": {"relocations": [{"from": "scripts/ops/thing.py", "to": "scripts/new/thing.py", "rules": {"B602": 5}}]}, "findings": {"scripts/new/thing.py": {"B602": 2}}}
        _check(any("!= manifest" in e for e in g.validate_relocation_manifest(badcnt, root)), "count mismatch must fail")
        # duplicate from ব্যর্থ।
        (root / "scripts" / "alt").mkdir(parents=True)
        (root / "scripts" / "alt" / "thing.py").write_text("z = 3\n", encoding="utf-8")
        dup = {"meta": {"relocations": [{"from": "scripts/ops/thing.py", "to": "scripts/new/thing.py", "rules": {"B602": 2}}, {"from": "scripts/ops/thing.py", "to": "scripts/alt/thing.py", "rules": {"B602": 2}}]}, "findings": {"scripts/new/thing.py": {"B602": 2}, "scripts/alt/thing.py": {"B602": 2}}}
        _check(any("duplicate from" in e for e in g.validate_relocation_manifest(dup, root)), "duplicate from must fail")
        print("  PASS | manifest validation: disk/basename/entry/count/duplicate fail-closed")
    # 9. Reconcile plan + apply (#1598): strict identity, refusal, floor preservation.
    with tempfile.TemporaryDirectory(prefix="bandit-reloc-plan-") as td:
        root = Path(td)
        (root / "scripts" / "ci").mkdir(parents=True)
        baseline_f = {
            "scripts/ops/moved.py": {"B602": 2},    # clean move প্রার্থী (basename অক্ষত)
            "scripts/grown.py": {"B101": 1},         # count বেড়েছে → unresolved
            "scripts/one/twin.py": {"B101": 1},      # একই basename-এর দুই candidate → ambiguous
            "scripts/two/twin.py": {"B101": 1},
            "scripts/gone.py": {"B101": 3},          # heir নেই → dead
        }
        current_f = {
            "scripts/newdir/moved.py": {"B602": 2},
            "scripts/grown.py": {"B101": 4},
            "scripts/amb/twin.py": {"B101": 1},
        }
        plan = g.compute_relocation_plan(current_f, baseline_f, root)
        _check(len(plan["moves"]) == 1 and plan["moves"][0]["from"] == "scripts/ops/moved.py" and plan["moves"][0]["to"] == "scripts/newdir/moved.py", f"clean move plan wrong: {plan['moves']}")
        _check(plan["dead"] == ["scripts/gone.py"], f"dead detection wrong: {plan['dead']}")
        _check(len(plan["ambiguous"]) == 1 and plan["ambiguous"][0]["basename"] == "twin.py", f"ambiguous detection wrong: {plan['ambiguous']}")
        _check(len(plan["unresolved"]) == 1 and plan["unresolved"][0]["from"] == "scripts/grown.py", f"unresolved detection wrong: {plan['unresolved']}")
        # apply: baseline ফাইলে লেখা হয়, ম্যানিফেস্ট রেকর্ড হয়, floor কমে/সমান থাকে।
        (root / BASELINE_PATH).parent.mkdir(parents=True, exist_ok=True)  # ops/ci/ parent for the versioned floor file
        (root / BASELINE_PATH).write_text(json.dumps({"meta": {"issue": 1809, "tool": "bandit", "tool_version": PINNED_BANDIT}, "findings": baseline_f}), encoding="utf-8")
        result = g.apply_relocation_plan(root, plan)
        after = json.loads((root / BASELINE_PATH).read_text(encoding="utf-8"))
        _check("scripts/ops/moved.py" not in after["findings"] and after["findings"].get("scripts/newdir/moved.py") == {"B602": 2}, f"apply remap wrong: {after['findings'].get('scripts/newdir/moved.py')}")
        _check("scripts/gone.py" not in after["findings"], "dead entry must be removed")
        _check(after["meta"]["relocations"][0]["from"] == "scripts/ops/moved.py" and after["meta"]["relocations"][0]["to"] == "scripts/newdir/moved.py", "manifest record wrong")
        _check(result["new_totals"]["pairs"] <= result["old_totals"]["pairs"], f"floor must not grow: {result}")
        # improved move-ও বৈধ (counts শুধু কমে)।
        plan2 = g.compute_relocation_plan({"scripts/better/better.py": {"B101": 1}}, {"scripts/worse/better.py": {"B101": 3}}, root)
        _check(len(plan2["moves"]) == 1 and plan2["moves"][0]["rules"] == {"B101": 1}, f"improved move wrong: {plan2['moves']}")
        # heir baseline-এ থাকলে unresolved (গ্রো ঝুঁকি)।
        (root / "scripts" / "exists.py").write_text("e = 1\n", encoding="utf-8")
        plan3 = g.compute_relocation_plan({"scripts/exists.py": {"B101": 1}}, {"scripts/oldx/exists.py": {"B101": 1}, "scripts/exists.py": {"B101": 5}}, root)
        _check(len(plan3["moves"]) == 0 and plan3["unresolved"] and "already baselined" in plan3["unresolved"][0]["reason"], f"baselined heir must be unresolved: {plan3}")
        print("  PASS | reconcile plan: strict identity, dead/ambiguous/unresolved, apply + floor preservation")
    print("[self-test] bandit SAST guard self-tests PASSED (9 test cases)!")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Python source static-security ratchet gate (#1809, bandit)"
    )
    parser.add_argument("--check", action="store_true", help="roster mode: full-surface ratchet compare")
    parser.add_argument(
        "--require-tool", action="store_true", default=os.getenv("BANDIT_REQUIRE_TOOL") == "1",
        help="fail closed without the exact pinned scanner (also BANDIT_REQUIRE_TOOL=1)",
    )
    parser.add_argument("--files", nargs="*", help="pre-push mode: scan only these files")
    parser.add_argument("--baseline", action="store_true", help="regenerate the versioned baseline at current head (admin)")
    parser.add_argument(
        "--reconcile-relocations", action="store_true",
        help="#1598: strict file-move plan from live pinned-scan evidence (pinned tool required)",
    )
    parser.add_argument(
        "--apply", action="store_true",
        help="with --reconcile-relocations: write the reconciled baseline + meta.relocations manifest",
    )
    parser.add_argument("--json", action="store_true", help="machine-readable report on stdout")
    parser.add_argument("--self-test", action="store_true", help="hermetic self-test suite (offline)")
    args = parser.parse_args()

    if args.self_test:
        return EXIT_PASS if self_test() else EXIT_DRIFT

    if args.reconcile_relocations:
        return run_reconcile(REPO_ROOT, apply=args.apply, as_json=args.json)

    if args.baseline:
        doc = build_baseline_report(REPO_ROOT)
        out = REPO_ROOT / BASELINE_PATH
        out.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        _evidence(
            f"baseline regenerated at {BASELINE_PATH} | head {doc['meta']['head']} | "
            f"{doc['meta']['totals']['findings_in_baseline']} finding(s) in "
            f"{doc['meta']['totals']['pairs']} pair(s) — review the diff; the file may only shrink"
        )
        return EXIT_PASS

    code, drift, report_only, notes = evaluate(REPO_ROOT, files=args.files, require_tool=args.require_tool)
    if args.json:
        reloc_summary: dict[str, int] = {}
        for entry in (*drift, *report_only):
            cls = entry.get("reloc_class")
            if cls:
                reloc_summary[cls] = reloc_summary.get(cls, 0) + 1
        print(
            json.dumps(
                {
                    "guard": "bandit_sast_guard",
                    "mode": "files" if args.files is not None else "check",
                    "exit": code,
                    "scan_status": notes[0].removeprefix("scan_status="),
                    "pinned_bandit": PINNED_BANDIT,
                    "enforced_prefixes": list(ENFORCED_PREFIXES),
                    "relocation_classification": reloc_summary,
                    "new_drift": drift,
                    "satellite_drift_report_only": report_only,
                    "notes": notes,
                },
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        render(drift, report_only, [], notes)
    if code == EXIT_DRIFT:
        print(
            f"{GUARD_TAG} SCAN_FAIL: source drift or incomplete verification; "
            "inspect the structured evidence — the baseline may never grow.",
            file=sys.stderr,
        )
    return code


if __name__ == "__main__":
    sys.exit(main())
