#!/usr/bin/env python3
"""js_dep_cve_guard.py — JavaScript dependency CVE ratchet gate (#1913; multi-surface since #1069).

Mission (issue #1913, scout radar lane R41; surface swap per issue #1069):
    Every adjacent security surface has a machine gate — dependency CVEs for
    the backend image (Trivy contract, #1735->#1768), Python source SAST
    (bandit, #1829), CI workflows (zizmor, #1776), import contracts
    (import-linter, #1791), secrets (gitleaks composite), license SSOT
    (#1796). The JavaScript dependency plane got zero-credential OSV
    coverage from this guard. The original implementation pinned a single
    hardcoded surface — the removed studio manifest plus its pnpm lock pair;
    the studio SPA has since moved to its own public repo
    (`Supremeai-bd/supremeai-studio`), so the guard degraded into a silent
    no-op — every run printed "JS dependency surface absent from this tree —
    skipped" and exited 0 while the real production JS packages ran with no
    automated CVE coverage at all (#1069).

Behavior contract (the #1796/#1829 shrink-only ratchet, externalized to a
versioned baseline; since #1069 the floor covers the ACTIVE JS plane's
COMPLEMENT of the sibling npm gate):

    1. Discovers the active JS surfaces of THIS tree — the package
       directories in ``JS_SURFACES`` (infrastructure/mcp-control-plane,
       infrastructure/edge-gateway, vscode, browser/cloudflare-worker) —
       and scans, per surface, the coordinates the sibling gate does NOT
       own: npm_dep_cve_guard.py (#2059 R45, widened #2075 R46) scans the
       PRODUCTION coordinates of tracked npm package-lock.json files and
       deliberately skips dev entries (279 at its seed) — so this guard
       owns (a) the package.json MANIFEST plane of every surface, exact
       (digit-led) pins included and ranged specs reported rather than
       silently dropped (the lock-less infrastructure/edge-gateway is
       invisible to the sibling lock parser — this is its only CVE
       coverage), and (b) the DEV coordinates of tracked npm locks, and
       (c) any pnpm v9 lockfile (``pnpm-lock.yaml``, lockfileVersion 9.0 —
       ``packages:`` + peer-resolved ``snapshots:``, deduplicated,
       non-registry link:/file:/workspace keys skipped), which the npm
       parser cannot read.
    2. Queries api.osv.dev/v1/querybatch once per chunk (zero-credential,
       free public API) and aggregates vulnerable pairs to
       "name@version" -> sorted [primary advisory id] (GHSA-...).
    3. Compares against scripts/ci/js_dep_cve_baseline.json:
       a NEW pair or a NEW advisory id is fail-closed drift (exit 1); a
       resolved pair/id is an improvement routed to the baseline-shrink
       hint. The baseline itself may only shrink — a surface swap re-floors
       it deliberately in the same change (#1069), never silently.
    4. Honest degradation, never a fabricated PASS: unreachable OSV API,
       missing PyYAML (pnpm surfaces only), or an empty plane each emit a
       skip-with-evidence note and exit 0 — with exactly what was (not)
       scanned on the record (#1760 pattern).

Usage:
    python scripts/ci/js_dep_cve_guard.py --check        # roster mode: full-plane ratchet compare
    python scripts/ci/js_dep_cve_guard.py --files ...    # pre-push mode: check only when the JS surface is touched
    python scripts/ci/js_dep_cve_guard.py --baseline     # regenerate the versioned baseline (admin, deliberate floor)
    python scripts/ci/js_dep_cve_guard.py --json         # machine report
    python scripts/ci/js_dep_cve_guard.py --self-test    # hermetic

Exit codes: 0 = pass / known-floor / honest skip · 1 = new drift ·
2 = usage error.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    with contextlib.suppress(Exception):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

REPO_ROOT = Path(__file__).resolve().parents[2]
GUARD_TAG = "[js-dep-cve-guard]"
BASELINE_PATH = Path("scripts/ci/js_dep_cve_baseline.json")

# বাংলা মন্তব্য: #1069 — studio/ পাবলিক রিপোতে (Supremeai-bd/supremeai-studio)
# স্থানান্তরিত, তাই পুরোনো হার্ডকোড LOCKFILE_SURFACE (studio-র ম্যানিফেস্ট ও pnpm লক)
# প্রতি রানে "surface absent — skipped" দেখিয়ে exit 0
# দিত — অথচ প্রোডাকশন JS প্যাকেজগুলো কোনো CVE গার্ড ছাড়াই চলছিল। এই ট্রি-র
# আসল সক্রিয় JS সারফেস নিচের ৪টি প্যাকেজ-ডিরেক্টরি; এদেরই স্ক্যান করা হয়।
JS_SURFACES: tuple[str, ...] = (
    "infrastructure/mcp-control-plane",
    "infrastructure/edge-gateway",
    "vscode",
    "browser/cloudflare-worker",
)
NPM_LOCK_NAME = "package-lock.json"
PNPM_LOCK_NAME = "pnpm-lock.yaml"
# Pre-push --files mode matches on manifests AND both lockfile flavors.
MANIFEST_SURFACE: tuple[str, ...] = tuple(f"{d}/package.json" for d in JS_SURFACES)
LOCKFILE_SURFACE: tuple[str, ...] = MANIFEST_SURFACE + tuple(
    f"{d}/{lock}" for d in JS_SURFACES for lock in (NPM_LOCK_NAME, PNPM_LOCK_NAME)
)

EXIT_PASS = 0
EXIT_DRIFT = 1
EXIT_USAGE = 2

OSV_QUERYBATCH = "https://api.osv.dev/v1/querybatch"
OSV_CHUNK = 250
OSV_TIMEOUT = 120
OSV_RETRIES = 3
ECOSYSTEM = "npm"

# Peer-suffix-aware pnpm v9 key splitter. The version starts right after the
# '@' that terminates the package name: for scoped names ('@scope/pkg@ver')
# that is the SECOND '@'; for plain names the FIRST. Everything from the
# first '(' onward is the peer-resolution suffix and is stripped.
_SNAP_KEY_RE = re.compile(r"\((?:.*)$")
# Exact-pin probe for manifest-only surfaces: a digit-led version is an exact
# pin OSV can match; "^1.2.3" / "~2.0" / "*" / "workspace:" / "github:..." are
# ranges or non-registry specs — reported, never silently dropped (#1069).
_EXACT_PIN_RE = re.compile(r"^\d")


def _evidence(msg: str) -> None:
    print(f"{GUARD_TAG} {msg}")


def split_lock_key(key: str) -> tuple[str, str] | None:
    """Split a pnpm v9 'name@version[(...peers)]' key into (name, version).

    Returns None for keys that do not resolve to a registry coordinate
    (no version terminator, or a non-semver version such as link:/file:
    protocols). The second-@ rule for scoped names is load-bearing:
    a greedy first-@ split turns '@dnd-kit/core@6.3.1(react-dom@19.3.1)'
    into name '@dnd-kit/core@6.3.1(react-dom', version '19.3.1'.
    """
    if key.startswith("@"):
        idx = key.find("@", 1)
    else:
        idx = key.find("@")
    if idx <= 0:
        return None
    name = key[:idx]
    rest = key[idx + 1:]
    version = _SNAP_KEY_RE.sub("", rest).strip()
    if not version or not version[0].isdigit():
        return None
    return name, version


def load_lock_pairs(lock_path: Path) -> tuple[list[tuple[str, str]], list[str]]:
    """Parse the pnpm v9 lockfile into its unique (name, version) pin set.

    Reads both `packages:` and `snapshots:` (peer-resolved) sections and
    deduplicates. Returns (sorted pairs, skipped non-registry keys).
    Raises the PyYAML ImportError to the caller (honest-skip decision lives
    in evaluate) and ValueError/IOError for structural unreadability.
    """
    import yaml  # deferred: honest-skip when PyYAML is absent (#1760 pattern)

    doc = yaml.safe_load(lock_path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise ValueError("lockfile malformed: top level must be a mapping")
    pairs: set[tuple[str, str]] = set()
    skipped: list[str] = []
    for section in ("packages", "snapshots"):
        entries = doc.get(section) or {}
        if not isinstance(entries, dict):
            raise ValueError(f"lockfile malformed: '{section}' must be a mapping")
        for key in entries:
            split = split_lock_key(str(key))
            if split is None:
                skipped.append(str(key))
                continue
            pairs.add(split)
    return sorted(pairs), skipped


def _npm_key_to_name(key: str) -> str | None:
    """Map a package-lock 'packages' key to the innermost package name.

    'node_modules/react' -> 'react'; 'node_modules/a/node_modules/b' -> 'b'
    (nested install wins); 'node_modules/@scope/pkg' -> '@scope/pkg'.
    """
    # বাংলা মন্তব্য: npm লক-কি থেকে ভেতরতম node_modules সেগমেন্ট = প্যাকেজ-নাম।
    parts = [seg for seg in str(key).split("node_modules/") if seg]
    return parts[-1] if parts else None


def load_npm_lock_pairs(lock_path: Path) -> tuple[list[tuple[str, str]], list[tuple[str, str]], list[str]]:
    """Parse an npm package-lock.json (v1/v2/v3) into production/dev pin sets.

    v2/v3: the ``packages`` map — '' is the project root (skipped), registry
    entries carry a digit-led ``version``; link/workspace entries have none
    and are counted as skipped. v1: the recursive ``dependencies`` tree.
    Entries flagged ``dev: true`` are the sibling gate's deliberate exclusion
    (#2059/#2075) — this guard owns them, so they are returned separately.
    Returns (production pairs, dev pairs, skipped keys). Fail-closed on
    unreadable JSON.
    """
    data = json.loads(lock_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("lockfile malformed: top level must be an object")
    prod: set[tuple[str, str]] = set()
    dev: set[tuple[str, str]] = set()
    skipped: list[str] = []

    pkgs = data.get("packages")
    if isinstance(pkgs, dict):
        # বাংলা মন্তব্য: v3 packages-map — '' রুট-এন্ট্রি, dev:true সহিং গেট
        # (#2059/#2075) ইচ্ছাকৃতভাবে বাদ দেয় — এই গার্ড সেই dev-coordinate প্লেন
        # নিজের দায়িত্বে নেয়, প্রোডাকশন কোঅর্ডিনেট সহিং গেটের ফ্লোরেই থাকে।
        for key, entry in pkgs.items():
            if not key:
                continue
            if not isinstance(entry, dict):
                skipped.append(str(key))
                continue
            name = _npm_key_to_name(str(key))
            version = str(entry.get("version") or "")
            if not (name and version and version[0].isdigit()):
                skipped.append(str(key))
                continue
            (dev if entry.get("dev") else prod).add((name, version))

    def _walk_v1(block: dict, inherited_dev: bool) -> None:
        # বাংলা মন্তব্য: v1 legacy dependencies-ট্রি — dev ফ্ল্যাগ ইনহেরিট করে;
        # প্রতিটি (নাম, version) নেয় এবং নেস্টেড dependencies-এ পুনরাবৃত্তি হয়।
        for name, entry in block.items():
            if not isinstance(entry, dict):
                skipped.append(str(name))
                continue
            version = str(entry.get("version") or "")
            is_dev = inherited_dev or bool(entry.get("dev"))
            if version and version[0].isdigit():
                (dev if is_dev else prod).add((str(name), version))
            nested = entry.get("dependencies")
            if isinstance(nested, dict):
                _walk_v1(nested, is_dev)

    deps = data.get("dependencies")
    if isinstance(deps, dict):
        _walk_v1(deps, False)

    if not isinstance(pkgs, dict) and not isinstance(deps, dict):
        raise ValueError("lockfile malformed: neither 'packages' nor 'dependencies' is a mapping")
    return sorted(prod), sorted(dev), skipped


def load_manifest_pins(manifest_path: Path) -> tuple[list[tuple[str, str]], list[str]]:
    """Exact pins + ranged specs from a package.json's dependency blocks.

    dependencies/devDependencies/optionalDependencies; a digit-led spec is an
    exact pin OSV can match, everything else (^, ~, *, workspace:, git:, ...)
    is returned in ``ranged`` so the un-scanable surface is on the record.
    """
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    exact: list[tuple[str, str]] = []
    ranged: list[str] = []
    for section in ("dependencies", "devDependencies", "optionalDependencies"):
        block = data.get(section) or {}
        if not isinstance(block, dict):
            continue
        for name, spec in sorted(block.items()):
            spec = str(spec).strip()
            # বাংলা মন্তব্য: ডিজিট-লিড ভার্সন = exact pin; বাকি সব range/workspace/git spec।
            if _EXACT_PIN_RE.match(spec):
                exact.append((str(name), spec))
            else:
                ranged.append(f"{name}@{spec}")
    return exact, ranged


def discover_surfaces(repo_root: Path) -> list[dict]:
    """Per-surface scan plan: manifest present? which lockfile (pnpm > npm)?

    Returns a list of {dir, manifest, lock|None, kind} where kind is one of
    'pnpm' | 'npm' | 'manifest-only'.
    """
    plans: list[dict] = []
    for d in JS_SURFACES:
        manifest = repo_root / d / "package.json"
        if not manifest.is_file():
            plans.append({"dir": d, "manifest": False, "lock": None, "kind": "absent"})
            continue
        pnpm = repo_root / d / PNPM_LOCK_NAME
        npm = repo_root / d / NPM_LOCK_NAME
        if pnpm.is_file():
            plans.append({"dir": d, "manifest": True, "lock": pnpm, "kind": "pnpm"})
        elif npm.is_file():
            plans.append({"dir": d, "manifest": True, "lock": npm, "kind": "npm"})
        else:
            # বাংলা মন্তব্য: ম্যানিফেস্ট আছে কিন্তু লকফাইল নেই → manifest-only মোড।
            plans.append({"dir": d, "manifest": True, "lock": None, "kind": "manifest-only"})
    return plans


def collect_surface_pins(
    repo_root: Path,
) -> tuple[set[tuple[str, str]], dict[str, dict], list[str]]:
    """Scan every declared JS surface into its complement-of-sibling pin set.

    Owns (per #1069): manifest exact pins + npm-lock DEV coordinates + any
    pnpm plane. Production lock coordinates are the sibling gate's floor
    (npm_dep_cve_guard #2059/#2075) and are counted, not re-floored here.
    Returns (pairs, per_surface report dict, notes). Honest degradation per
    surface: absent manifest -> skip note; pnpm lock without PyYAML -> skip
    note for THAT surface while the others still scan (never a whole-plane
    silent skip again — the #1069 bug class).
    """
    pairs: set[tuple[str, str]] = set()
    per_surface: dict[str, dict] = {}
    notes: list[str] = []
    for plan in discover_surfaces(repo_root):
        d = plan["dir"]
        if not plan["manifest"]:
            notes.append(
                f"{d}: manifest absent — skipped with evidence (nothing claimed for this surface)"
            )
            per_surface[d] = {"mode": "absent", "pairs": 0}
            continue
        if plan["kind"] == "manifest-only":
            exact, ranged = load_manifest_pins(repo_root / d / "package.json")
            # বাংলা মন্তব্য: লকফাইল-হীন সারফেসে exact pin স্ক্যান হয়, range গুলো
            # নীরবে বাদ নয় — রিপোর্টে স্পষ্টভাবে তুলে ধরা হয় (fail-honest)।
            pairs.update(exact)
            notes.append(
                f"{d}: manifest-only surface (no lockfile) — {len(exact)} exact pin(s) "
                f"scanned, {len(ranged)} ranged spec(s) not OSV-matchable "
                f"({', '.join(ranged) if ranged else 'none'})"
            )
            per_surface[d] = {"mode": "manifest-only", "pairs": len(exact), "ranged": len(ranged)}
            continue
        if plan["kind"] == "pnpm":
            try:
                import yaml  # noqa: F401 - per-surface presence probe

                _pn_prod, pairs_pn, skipped = load_lock_pairs_compat(plan["lock"])
            except ImportError:
                notes.append(
                    f"{d}: PyYAML not installed — pnpm surface skipped with evidence "
                    "(honest degradation, #1760 pattern; pip install pyyaml to enable)"
                )
                per_surface[d] = {"mode": "pyyaml-missing", "pairs": 0}
                continue
            notes.append(
                f"{d}: pnpm lockfile — {len(pairs_pn)} unique (name, version) pair(s) "
                f"scanned, {len(skipped)} non-registry key(s) skipped"
            )
            pairs.update(pairs_pn)
            per_surface[d] = {"mode": "pnpm", "pairs": len(pairs_pn), "skipped_keys": len(skipped)}
            continue
        prod_pairs, dev_pairs, skipped = load_npm_lock_pairs(plan["lock"])
        # বাংলা মন্তব্য: প্রোডাকশন কোঅর্ডিনেট সহিং গেট npm_dep_cve_guard-এর
        # (#2059/#2075) ফ্লোর — এখানে শুধু গোনা হয়; এই গার্ডের ফ্লোর =
        # manifest exact pin + dev কোঅর্ডিনেট (ডুপ্লিকেট ফ্লোর নয়)।
        exact, ranged = load_manifest_pins(repo_root / d / "package.json")
        surface_pairs = set(dev_pairs) | set(exact)
        pairs.update(surface_pairs)
        notes.append(
            f"{d}: npm lockfile — dev plane {len(dev_pairs)} pair(s) + manifest "
            f"{len(exact)} exact pin(s) scanned ({len(ranged)} ranged spec(s) reported, "
            f"{', '.join(ranged) if ranged else 'none'}); {len(prod_pairs)} production "
            f"coordinate(s) owned by the sibling npm gate (counted, not re-floored); "
            f"{len(skipped)} non-registry key(s) skipped"
        )
        per_surface[d] = {
            "mode": "npm-dev+manifest",
            "pairs": len(surface_pairs),
            "dev_pairs": len(dev_pairs),
            "manifest_pins": len(exact),
            "ranged": len(ranged),
            "prod_coords_sibling_floor": len(prod_pairs),
            "skipped_keys": len(skipped),
        }
    return pairs, per_surface, notes


def load_lock_pairs_compat(lock_path: Path) -> tuple[list, list, list]:
    """Adapt the pnpm loader to the (prod, dev, skipped) triple convention.

    The pnpm v9 plane is fully owned here (the sibling npm parser cannot read
    it), so every parsed pair lands in the dev slot of the triple.
    """
    # বাংলা মন্তব্য: pnpm প্লেন সম্পূর্ণ এই গার্ডের — prod স্লট খালি রাখা হয়।
    pairs, skipped = load_lock_pairs(lock_path)
    return [], pairs, skipped


def query_osv_batch(
    pairs: list[tuple[str, str]], endpoint: str = OSV_QUERYBATCH
) -> dict[tuple[str, str], list[str]]:
    """One querybatch POST per OSV_CHUNK pairs; returns pair -> advisory ids.

    Raises ConnectionError-derived RuntimeError after OSV_RETRIES failed
    attempts on any chunk — the honest-skip decision lives in evaluate().
    """
    queries = [
        {"package": {"name": name, "ecosystem": ECOSYSTEM}, "version": version}
        for name, version in pairs
    ]
    found: dict[tuple[str, str], list[str]] = {}
    for start in range(0, len(queries), OSV_CHUNK):
        batch = queries[start:start + OSV_CHUNK]
        body = json.dumps({"queries": batch}).encode("utf-8")
        response: dict = {}
        last_error: Exception | None = None
        for attempt in range(OSV_RETRIES):
            try:
                req = urllib.request.Request(
                    endpoint,
                    data=body,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=OSV_TIMEOUT) as resp:
                    response = json.loads(resp.read().decode("utf-8"))
                last_error = None
                break
            except Exception as exc:  # retried below, evidence kept
                last_error = exc
                if attempt < OSV_RETRIES - 1:
                    time.sleep(2 * (attempt + 1))
        if last_error is not None:
            raise RuntimeError(
                f"OSV querybatch unreachable after {OSV_RETRIES} attempt(s): {last_error}"
            )
        results = response.get("results")
        if not isinstance(results, list) or len(results) != len(batch):
            raise ValueError(
                f"OSV querybatch response malformed: expected {len(batch)} results"
            )
        for query, result in zip(batch, results):
            vulns = (result or {}).get("vulns") or []
            if not vulns:
                continue
            key = (query["package"]["name"], query["version"])
            ids = sorted({str(v.get("id")) for v in vulns if v.get("id")})
            if ids:
                found[key] = ids
        if start + OSV_CHUNK < len(queries):
            time.sleep(1.0)
    return found


def compare(
    current: dict[str, list[str]], baseline: dict[str, list[str]]
) -> tuple[list[dict], list[dict]]:
    """Ratchet compare keyed 'name@version' -> sorted advisory ids.

    drift: new pair, or an id inside a known pair that the baseline omits.
    improvements: baselined ids/pairs that disappeared (shrink-the-floor
    hints — the baseline entry may be removed in the same change).
    """
    drift: list[dict] = []
    improvements: list[dict] = []
    for pair in sorted(current):
        cur = list(current[pair])
        base = baseline.get(pair, [])
        new_ids = [i for i in cur if i not in base]
        if not base:
            drift.append({"pair": pair, "ids": new_ids, "kind": "new-pair"})
        elif new_ids:
            drift.append({"pair": pair, "ids": new_ids, "kind": "new-id"})
    for pair in sorted(baseline):
        gone = [i for i in baseline[pair] if i not in current.get(pair, [])]
        if gone or pair not in current:
            remaining = current.get(pair, [])
            improvements.append(
                {"pair": pair, "resolved_ids": gone, "remaining": remaining}
            )
    return drift, improvements


def git_head(repo_root: Path) -> str:
    try:
        out = subprocess_run(
            ["git", "log", "-1", "--format=%h %ad", "--date=short"], cwd=repo_root
        )
        return out.strip() or "unknown"
    except Exception as exc:  # provenance is best-effort, recorded as evidence
        return f"unknown (git probe failed: {exc.__class__.__name__})"


def subprocess_run(cmd: list[str], cwd: Path) -> str:
    proc = subprocess.run(
        cmd, cwd=cwd, capture_output=True, text=True, timeout=30, check=False
    )
    return proc.stdout


def build_baseline_report(repo_root: Path) -> dict:
    """Live surface scan + OSV probe -> the versioned baseline document."""
    # বাংলা মন্তব্য: বেসলাইন এখন পুরো JS-plane অ্যাগ্রিগেট — প্রতি-সারফেস মোড ও গণনা meta-তে।
    pairs, per_surface, _notes = collect_surface_pins(repo_root)
    found = query_osv_batch(sorted(pairs))
    current = {f"{n}@{v}": ids for (n, v), ids in sorted(found.items())}
    total_ids = sum(len(ids) for ids in current.values())
    return {
        "meta": {
            "issue": "1913 (re-scope #1069: complement of the sibling npm gate)",
            "tool": "osv-querybatch (api.osv.dev/v1/querybatch, zero-credential)",
            "complement_of": (
                "npm_dep_cve_guard.py (#2059 R45, widened #2075 R46) owns the PRODUCTION "
                "coordinates of tracked npm locks; this floor owns manifest exact pins, "
                "npm-lock DEV coordinates, and any pnpm plane — zero overlap"
            ),
            "surfaces": {d: dict(info) for d, info in sorted(per_surface.items())},
            "ecosystem": ECOSYSTEM,
            "head": git_head(repo_root),
            "dated": "2026-12-03",
            "totals": {
                "pairs_scanned": len(pairs),
                "vulnerable_pairs": len(current),
                "vuln_ids": total_ids,
            },
            "doctrine": (
                "shrink-only ratchet: entries and ids may only be REMOVED (in the "
                "same change that resolves them — a pin bump or an upstream fix "
                "absorbed by a floor reset). A new pair or a new advisory id is "
                "drift; the baseline may never grow. The #1069 re-scope re-floored "
                "this baseline deliberately in the same change: the removed studio "
                "plane shrank out, the active-surface complement floor came in."
            ),
        },
        "findings": current,
    }


def load_baseline(repo_root: Path) -> tuple[dict[str, list[str]], dict]:
    """Load the versioned baseline. Unreadable baseline is fail-closed drift."""
    path = repo_root / BASELINE_PATH
    if not path.is_file():
        raise FileNotFoundError(
            f"baseline missing: {BASELINE_PATH} (run --baseline to create)"
        )
    data = json.loads(path.read_text(encoding="utf-8"))
    findings = data.get("findings")
    if not isinstance(findings, dict):
        raise ValueError("baseline malformed: 'findings' must be an object")
    clean: dict[str, list[str]] = {}
    for pair, ids in findings.items():
        if not isinstance(pair, str) or not isinstance(ids, list):
            raise ValueError("baseline malformed: findings must be pair -> id list")
        clean[pair] = [str(i) for i in ids]
    return clean, data.get("meta", {})


def evaluate(repo_root: Path, files: list[str] | None = None) -> tuple[int, list[dict], list[dict], list[str]]:
    """Single decision tree. Returns (exit, drift, improvements, notes)."""
    notes: list[str] = []
    if files is not None:
        touched = [f for f in files if f in LOCKFILE_SURFACE]
        if not touched:
            notes.append(
                "changed set does not touch the JS dependency surface "
                f"({', '.join(MANIFEST_SURFACE)} + lockfiles) — nothing to check"
            )
            return EXIT_PASS, [], [], notes

    # বাংলা মন্তব্য: #1069 — সারফেস-ডিসকভারি ভিত্তিক স্ক্যান; কোনো সারফেস স্ক্যান
    # করতে না পারলেও বাকি সারফেস স্ক্যান হয় (পুরো-প্লেন নীরব স্কিপ আর নেই)।
    pairs, per_surface, scan_notes = collect_surface_pins(repo_root)
    notes.extend(scan_notes)
    scanned_any = any(info.get("pairs") for info in per_surface.values())
    if not pairs:
        if scanned_any or per_surface:
            notes.append(
                "no scannable (name, version) pins on the JS dependency plane — "
                "nothing to query (recorded, not a fabricated PASS)"
            )
            return EXIT_PASS, [], [], notes
        notes.append(
            "JS dependency surface absent from this tree — skipped with evidence "
            f"(none of {', '.join(MANIFEST_SURFACE)} exists). Nothing is claimed "
            "to be scanned."
        )
        return EXIT_PASS, [], [], notes

    try:
        baseline, _meta = load_baseline(repo_root)
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        return (
            EXIT_DRIFT,
            [{"pair": str(BASELINE_PATH), "ids": ["BASELINE"], "kind": "baseline", "detail": str(exc)}],
            [],
            notes,
        )

    try:
        found = query_osv_batch(sorted(pairs))
    except (RuntimeError, ValueError) as exc:
        notes.append(
            f"OSV API unreachable — skipped with evidence (honest degradation, "
            f"#1760 pattern; never a fabricated PASS): {exc}"
        )
        return EXIT_PASS, [], [], notes

    current = {f"{n}@{v}": ids for (n, v), ids in sorted(found.items())}
    notes.append(
        f"osv: {len(current)} vulnerable pair(s), "
        f"{sum(len(i) for i in current.values())} advisory id(s) on the current tree"
    )
    drift, improvements = compare(current, baseline)
    if drift:
        return EXIT_DRIFT, drift, improvements, notes
    return EXIT_PASS, [], improvements, notes


def render(drift: list[dict], improvements: list[dict], notes: list[str]) -> None:
    for note in notes:
        _evidence(f"note | {note}")
    for d in drift:
        _evidence(
            f"NEW-DRIFT (fail-closed) | {d['pair']} | {d['kind']} | ids: {', '.join(d['ids'])}"
        )
    for imp in improvements:
        _evidence(
            f"IMPROVED (remove the baseline entry in the same change) | {imp['pair']} | "
            f"resolved: {', '.join(imp['resolved_ids']) or '(pair gone)'} | "
            f"remaining: {', '.join(imp['remaining']) or 'none'}"
        )
    if not drift and not improvements:
        _evidence("ratchet clean: no new advisory ids on the JS dependency plane")


def self_test() -> bool:
    """Hermetic guard-the-guard (offline; fixtures, no network, no PyYAML need)."""
    print("[self-test] Running JS dependency CVE guard tests...")
    import js_dep_cve_guard as g

    # 1. The load-bearing scoped-name splitter (radar premise + parser-bug pin).
    assert g.split_lock_key("@dnd-kit/core@6.3.1(react-dom@19.3.1)(react@19.3.1)") == (
        "@dnd-kit/core",
        "6.3.1",
    ), "scoped keys must split on the SECOND '@', version before the first '('"
    assert g.split_lock_key("react@19.3.1") == ("react", "19.3.1")
    assert g.split_lock_key("@scope/pkg@1.2.3-beta.4(peer@2.0.0)") == ("@scope/pkg", "1.2.3-beta.4")
    assert g.split_lock_key("vite@7.3.7(@types/node@24.19.2)") == ("vite", "7.3.7")
    assert g.split_lock_key("@supremeai/studio@link:../studio") is None
    assert g.split_lock_key("some-pkg@file:./local") is None
    assert g.split_lock_key("no-version-here") is None
    print("  PASS | pnpm key splitter: scoped second-@, peer-suffix strip, non-registry skip")
    # 1b. npm lock-key mapper + npm lock parser (v3 map + v1 tree, prod/dev split).
    assert g._npm_key_to_name("node_modules/react") == "react"
    assert g._npm_key_to_name("node_modules/a/node_modules/b") == "b"
    assert g._npm_key_to_name("node_modules/@scope/pkg") == "@scope/pkg"
    with tempfile.TemporaryDirectory(prefix="js-dep-cve-guard-npm-") as td:
        lock = Path(td) / "package-lock.json"
        lock.write_text(_FIXTURE_NPM_LOCK, encoding="utf-8")
        prod, dev, skipped = g.load_npm_lock_pairs(lock)
        assert ("react", "19.3.1") in prod and ("left-pad", "1.3.0") in prod, prod
        assert ("nested-pkg", "0.9.0") in prod, "nested install resolves to the innermost name"
        assert ("right-pad", "2.1.0") in dev, "dev:true entries land in the dev slot (sibling exclusion)"
        assert not any(n == "react" for n, _ in dev), "prod entries must not leak into dev"
        assert skipped, "link/workspace entries must be counted as skipped"
        manifest = Path(td) / "package.json"
        manifest.write_text(_FIXTURE_MANIFEST, encoding="utf-8")
        exact, ranged = g.load_manifest_pins(manifest)
        assert ("wrangler", "4.170.0") in exact and ("hono", "^4.12.9") not in exact
        assert "hono@^4.12.9" in ranged and "typescript@^5.8.2" in ranged
    print("  PASS | npm lock parser (v3 map + v1 tree, prod/dev split, nested/link) + manifest exact-pin split")
    # 2. Ratchet compare: equal/new-pair/new-id/shrunk/disappeared.
    baseline = {"a@1.0.0": ["GHSA-aaa"], "b@2.0.0": ["GHSA-b1", "GHSA-b2"]}
    drift, improvements = g.compare({"a@1.0.0": ["GHSA-aaa"], "b@2.0.0": ["GHSA-b1", "GHSA-b2"]}, baseline)
    assert not drift and not improvements
    drift, _ = g.compare({"c@3.0.0": ["GHSA-ccc"]}, baseline)
    assert drift and drift[0]["kind"] == "new-pair"
    drift, _ = g.compare({"a@1.0.0": ["GHSA-aaa", "GHSA-new"]}, baseline)
    assert drift and drift[0]["kind"] == "new-id" and drift[0]["ids"] == ["GHSA-new"]
    _, improvements = g.compare({"a@1.0.0": ["GHSA-aaa"], "b@2.0.0": ["GHSA-b1"]}, baseline)
    assert improvements and improvements[0]["resolved_ids"] == ["GHSA-b2"]
    _, improvements = g.compare({"a@1.0.0": ["GHSA-aaa"]}, baseline)
    assert improvements and improvements[0]["pair"] == "b@2.0.0"
    print("  PASS | ratchet: equal/new-pair/new-id/shrunk/disappeared semantics")
    # 3. Decision tree on a sandbox repo with the ACTIVE (#1069) surfaces:
    #    npm lock scanned, pnpm surface scanned, manifest-only surface scanned,
    #    absent surface honestly skipped; drift exit 1, honest skip on API
    #    failure, missing lockfile and malformed baseline fail-closed.
    with tempfile.TemporaryDirectory(prefix="js-dep-cve-guard-") as td:
        root = Path(td)
        (root / "scripts" / "ci").mkdir(parents=True)
        for surface in g.JS_SURFACES:
            (root / surface).mkdir(parents=True, exist_ok=True)
        (root / "infrastructure" / "mcp-control-plane" / NPM_LOCK_NAME).write_text(
            _FIXTURE_NPM_LOCK, encoding="utf-8"
        )
        (root / "vscode" / "package.json").write_text(_FIXTURE_MANIFEST, encoding="utf-8")
        # edge-gateway + browser/cloudflare-worker: manifest absent -> honest skips.
        (root / BASELINE_PATH).write_text(
            json.dumps({"meta": {"issue": "1913"}, "findings": {"left-pad@1.3.0": ["GHSA-old"]}}),
            encoding="utf-8",
        )
        saved_query = g.query_osv_batch
        try:
            g.query_osv_batch = lambda pairs, endpoint=g.OSV_QUERYBATCH: {
                ("left-pad", "1.3.0"): ["GHSA-old"],
                ("right-pad", "2.1.0"): ["GHSA-fresh"],
                ("wrangler", "4.170.0"): ["GHSA-wr"],
                ("@cloudflare/workers-types", "5.20261201.1"): ["GHSA-cf"],
            }
            code, drift, _imp, notes = g.evaluate(root)
            assert code == EXIT_DRIFT and any(d["pair"] == "right-pad@2.1.0" for d in drift), (code, drift)
            assert any("manifest absent" in n for n in notes), notes
            print("  PASS | decision tree: npm+manifest surfaces scanned, absent surface skipped, new advisory pair fail-closes")
            clean_query = lambda pairs, endpoint=g.OSV_QUERYBATCH: {
                ("right-pad", "2.1.0"): ["GHSA-old"],
                ("wrangler", "4.170.0"): ["GHSA-wr"],
                ("@cloudflare/workers-types", "5.20261201.1"): ["GHSA-cf"],
            }
            g.query_osv_batch = clean_query
            # Shrink path: baseline carries an id the live tree no longer has.
            # (Floor = manifest exact pins + lock dev coords; left-pad@1.3.0 is a
            # PRODUCTION coordinate owned by the sibling gate — never baselined here.)
            (root / BASELINE_PATH).write_text(
                json.dumps(
                    {
                        "meta": {"issue": "1913"},
                        "findings": {
                            "right-pad@2.1.0": ["GHSA-old", "GHSA-gone"],
                            "wrangler@4.170.0": ["GHSA-wr"],
                            "@cloudflare/workers-types@5.20261201.1": ["GHSA-cf"],
                        },
                    }
                ),
                encoding="utf-8",
            )
            code, drift, imp, _ = g.evaluate(root)
            assert code == EXIT_PASS and drift == [] and imp, (code, imp)
            assert imp[0]["pair"] == "right-pad@2.1.0" and imp[0]["resolved_ids"] == ["GHSA-gone"]
            print("  PASS | shrink path: resolved id routes to baseline-shrink hint")
            (root / BASELINE_PATH).write_text(
                json.dumps({"meta": {"issue": "1913"}, "findings": {"left-pad@1.3.0": ["GHSA-old"]}}),
                encoding="utf-8",
            )

            def _boom(pairs, endpoint=g.OSV_QUERYBATCH):
                raise RuntimeError("api.osv.dev unreachable (simulated)")

            g.query_osv_batch = _boom
            code, drift, _imp, notes = g.evaluate(root)
            assert code == EXIT_PASS and not drift
            assert any("OSV API unreachable" in n for n in notes), notes
            print("  PASS | OSV unreachable -> skip with evidence, never a fake PASS")
            g.query_osv_batch = clean_query
            # --files mode (hermetic: still on clean_query, no network).
            code, drift, _imp, notes = g.evaluate(root, files=["README.md", "core/x.py"])
            assert code == EXIT_PASS and any("nothing to check" in n for n in notes)
            # বাংলা মন্তব্য: on-surface --files কেসে বেসলাইনে সব ফ্লোর-পিন থাকতে হবে
            # (manifest exact pin + dev কোঅর্ডিনেট) — নইলে নতুন drift হয়ে যাবে।
            (root / BASELINE_PATH).write_text(
                json.dumps(
                    {
                        "meta": {"issue": "1913"},
                        "findings": {
                            "right-pad@2.1.0": ["GHSA-old"],
                            "wrangler@4.170.0": ["GHSA-wr"],
                            "@cloudflare/workers-types@5.20261201.1": ["GHSA-cf"],
                        },
                    }
                ),
                encoding="utf-8",
            )
            code, drift, _imp, _ = g.evaluate(root, files=[str(Path("infrastructure") / "mcp-control-plane" / NPM_LOCK_NAME)])
            assert code == EXIT_PASS and not drift
            print("  PASS | --files mode: off-surface skip, on-surface full check")
            # Malformed baseline fail-closed.
            (root / BASELINE_PATH).write_text("{not json", encoding="utf-8")
            code, drift, _imp, _ = g.evaluate(root)
            assert code == EXIT_DRIFT and drift[0]["ids"] == ["BASELINE"]
            print("  PASS | malformed baseline -> fail-closed")
        finally:
            g.query_osv_batch = saved_query
    # 4. Live wiring: roster + pre-push carry the guard (when run inside the repo).
    roster = REPO_ROOT / "scripts" / "ci" / "run_all_guards.py"
    if roster.is_file():
        assert "scripts/ci/js_dep_cve_guard.py" in roster.read_text(encoding="utf-8"), (
            "guard missing from run_all_guards roster"
        )
    hook = REPO_ROOT / ".githooks" / "pre-push"
    if hook.is_file():
        assert "js_dep_cve_guard.py" in hook.read_text(encoding="utf-8"), (
            "guard missing from pre-push hook"
        )
    print("  PASS | roster + pre-push wiring present (when run inside the repo)")
    # 5. Baseline provenance sanity (when run inside the repo).
    bl_path = REPO_ROOT / BASELINE_PATH
    if bl_path.is_file():
        meta = json.loads(bl_path.read_text(encoding="utf-8")).get("meta", {})
        assert "osv" in str(meta.get("tool", "")), "baseline must record the OSV SSOT"
        assert meta.get("doctrine", "").startswith("shrink-only")
    print("[self-test] JS dependency CVE guard self-tests PASSED (5 test cases)!")
    return True


_FIXTURE_NPM_LOCK = json.dumps(
    {
        "name": "fixture",
        "version": "1.0.0",
        "lockfileVersion": 3,
        "requires": True,
        "packages": {
            "": {"name": "fixture", "version": "1.0.0"},
            "node_modules/react": {"version": "19.3.1"},
            "node_modules/left-pad": {"version": "1.3.0"},
            "node_modules/right-pad": {"version": "2.1.0", "dev": True},
            "node_modules/a/node_modules/nested-pkg": {"version": "0.9.0"},
            "node_modules/local-link": {"link": True, "resolved": "packages/local-link"},
        },
        "dependencies": {
            "react": {"version": "19.3.1"},
            "left-pad": {"version": "1.3.0"},
        },
    },
    indent=1,
)

_FIXTURE_MANIFEST = json.dumps(
    {
        "name": "fixture-manifest",
        "version": "1.0.0",
        "dependencies": {"hono": "^4.12.9"},
        "devDependencies": {
            "@cloudflare/workers-types": "5.20261201.1",
            "typescript": "^5.8.2",
            "wrangler": "4.170.0",
        },
    },
    indent=1,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="JavaScript dependency CVE ratchet gate (#1913/#1069, OSV querybatch, multi-surface)"
    )
    parser.add_argument("--check", action="store_true", help="roster mode: full-plane ratchet compare")
    parser.add_argument("--files", nargs="*", help="pre-push mode: full check only when the changed set touches the JS dep surface")
    parser.add_argument("--baseline", action="store_true", help="regenerate the versioned baseline at current head (admin; deliberate floor)")
    parser.add_argument("--json", action="store_true", help="machine-readable report on stdout")
    parser.add_argument("--self-test", action="store_true", help="hermetic self-test suite (offline)")
    args = parser.parse_args()

    if args.self_test:
        return EXIT_PASS if self_test() else EXIT_DRIFT

    if args.baseline:
        doc = build_baseline_report(REPO_ROOT)
        out = REPO_ROOT / BASELINE_PATH
        out.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        _evidence(
            f"baseline regenerated at {BASELINE_PATH} | head {doc['meta']['head']} | "
            f"{doc['meta']['totals']['vulnerable_pairs']} vulnerable pair(s) / "
            f"{doc['meta']['totals']['vuln_ids']} id(s) over "
            f"{doc['meta']['totals']['pairs_scanned']} pair(s) scanned — review the diff; "
            f"the file may only shrink (surface swaps re-floor deliberately, #1069)"
        )
        return EXIT_PASS

    code, drift, improvements, notes = evaluate(REPO_ROOT, files=args.files if args.files is not None else None)
    if args.json:
        print(
            json.dumps(
                {
                    "guard": "js_dep_cve_guard",
                    "mode": "files" if args.files is not None else "check",
                    "exit": code,
                    "endpoint": OSV_QUERYBATCH,
                    "surfaces": list(JS_SURFACES),
                    "new_drift": drift,
                    "improvements_shrink_hints": improvements,
                    "notes": notes,
                },
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        render(drift, improvements, notes)
    if code == EXIT_DRIFT:
        print(
            f"{GUARD_TAG} ❌ NEW JavaScript dependency advisory drift on the active JS plane: "
            f"resolve it (pin bump is a surface-owner decision) or re-floor the baseline "
            f"deliberately — the baseline may never grow.",
            file=sys.stderr,
        )
    return code


if __name__ == "__main__":
    sys.exit(main())
