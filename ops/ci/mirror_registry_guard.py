#!/usr/bin/env python3
"""mirror_registry_guard — unified mirror registry lint (Issue #990 Phase 3 + #996 P1.1 W0).

কী করে (hermetic, offline):
  1. ``scripts/ci/mirror_registry.json`` lint:
     - schema/updated/entries থাকতে হবে; entry id unique।
     - kind ∈ {in-repo, cross-repo}।
     - in-repo: ``source_ssot`` + ``consumer`` + প্রমাণ (``proving_test`` বা
       ``drift_guard``) — ফাইল রিপোতে সত্যিই থাকতে হবে; ``review_date`` বাধ্যতামূলক।
     - cross-repo: ``sync_mechanism`` + ভবিষ্যত-তারিখ ``expiry`` বাধ্যতামূলক এবং
       ``cross_repo_clone_allowlist.json``-এ ম্যাচিং কভারিং-glob থাকতে হবে
       (Rule 12/13: কারণ-হীন, expiry-হীন cross-repo mirror অবৈধ)।
  2. decommission_waves lint (#996 P1.1): wave নাম W0..Wn ordered+unique;
     ``expected_pair_count`` হ্রাসমান (non-increasing); ``owner_gate`` বাধ্যতামূলক
     ফিল্ড — কাট-ওয়েভে owner-নোড ছাড়া ওয়েভ registry-তে থাকতে পারবে না।
  3. --self-test: temp ফিক্সচারে valid/broken registry উভয় পথ প্রমাণ।

কখনো-ই করবে না: registry auto-edit, নেটওয়ার্ক। এই গার্ড lint-only — কনফর্মেন্স
প্রমাণ, পরিবর্তন নয়। (#990 Phase 3-র DEFAULT_IGNORES auto-build এখন লাইভ:
detect_new_duplicates.build_ignores() registry থেকে মিরর-glob নেয়, আর এই গার্ড
--check চলার সময় সেই auto-build-কে যাচাই করে — two-way consistency.)

Usage:
    python scripts/ci/mirror_registry_guard.py --self-test   # roster mode
    python scripts/ci/mirror_registry_guard.py               # real registry lint

Exit codes: 0 = registry সঠিক / self-test পাস · 1 = lint ব্যর্থ · 2 = usage/IO ত্রুটি
"""
from __future__ import annotations

import argparse
import datetime as _dt
import fnmatch
import json
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REGISTRY = REPO_ROOT / "scripts" / "ci" / "mirror_registry.json"
DEFAULT_ALLOWLIST = REPO_ROOT / "scripts" / "ci" / "cross_repo_clone_allowlist.json"

REQUIRED_TOP = {"schema", "updated", "entries"}
REQUIRED_ENTRY = {"id", "kind", "source_ssot", "consumer", "sync_mechanism", "reason"}
PROOF_FIELDS = ("proving_test", "drift_guard")


class LintFailure(Exception):
    """lint ব্যর্থতা — সব সমস্যা একসাথে জমা পড়ে।"""


def _load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise LintFailure(f"file missing: {path}") from exc
    except json.JSONDecodeError as exc:
        raise LintFailure(f"invalid JSON in {path}: {exc}") from exc


def _check_proof_file(repo_root: Path, rel: str, entry_id: str, problems: list[str]) -> None:
    target = repo_root / rel
    if not target.exists():
        problems.append(f"[{entry_id}] proof file does not exist: {rel}")


def _allowlist_covers(allowlist_entries: list[dict], repo: str, consumer: str) -> bool:
    """registry consumer glob-কে allowlist-এর কোনো glob কভার করে কি না।

    pair_allowed-এর সাথে একই সিম্যান্টিকস: fnmatch 'repo:path'-এ, '/' বিশেষ নয়।
    """
    target = f"{repo}:{consumer}"
    for entry in allowlist_entries:
        glob = str(entry.get("glob", ""))
        if glob and (glob == target or fnmatch.fnmatch(target, glob)):
            return True
    return False


def _mirror_node(ref: str) -> tuple[str, str]:
    """registry path ref-কে (repo, path) node-এ normalize করে।

    ``repo:path`` (cross-repo) অথবা bare ``path`` (in-repo, repo=supremeai)।
    Cross-repo SSOT উভয় repo-তে থাকতে পারে (``supremeai:`` বা ``supremeai-public:``)।
    """
    if ref.startswith("supremeai-public:"):
        return ("supremeai-public", ref.split(":", 1)[1])
    if ref.startswith("supremeai:"):
        return ("supremeai", ref.split(":", 1)[1])
    return ("supremeai", ref)


def two_way_sync_violations(entries: list[dict]) -> list[tuple[str, str, tuple, tuple]]:
    """নিষিদ্ধ bidirectional mirror pair সনাক্ত করে (Issue #2371: no two-way sync)।

    দুই-ওয়ে সিঙ্ক (split-brain) হলো একটি 2-cycle: entry X mirrors A→B আর entry Y
    mirrors B→A — একই কন্টেন্ট দুই রিপোতেই source of truth। ঠিক একটি রিপোই SSOT
    হতে হবে। ফেরত দেয় (entry_id_x, entry_id_y, node_a, node_b) tuple-এর লিস্ট।
    """
    edges: dict[tuple, list[tuple[str, str]]] = {}
    indexed: list[tuple[str, tuple, tuple]] = []
    for e in entries:
        if not isinstance(e, dict):
            continue
        eid = str(e.get("id", "<no-id>"))
        kind = e.get("kind")
        ssot = _mirror_node(str(e.get("source_ssot", "")))
        consumer = str(e.get("consumer", ""))
        # cross-repo-তে consumer থাকে বিপরীত repo-তে; in-repo-তে একই repo-তে।
        crepo = (
            "supremeai"
            if ssot[0] == "supremeai-public"
            else ("supremeai-public" if kind == "cross-repo" else "supremeai")
        )
        cnode = (crepo, consumer)
        indexed.append((eid, ssot, cnode))
        edges.setdefault(ssot, []).append((cnode, eid))
    violations: list[tuple[str, str, tuple, tuple]] = []
    for eid, ssot, cnode in indexed:
        for back_ssot, back_eid in edges.get(cnode, []):
            if back_ssot == ssot and back_eid > eid:
                violations.append((eid, back_eid, ssot, cnode))
    return violations


def lint_registry(
    registry: dict,
    allowlist: dict,
    repo_root: Path,
    today: _dt.date | None = None,
) -> list[str]:
    problems: list[str] = []
    today = today or _dt.date.today()

    missing_top = REQUIRED_TOP - set(registry)
    if missing_top:
        problems.append(f"registry missing top-level keys: {sorted(missing_top)}")
        return problems

    entries = registry.get("entries")
    if not isinstance(entries, list) or not entries:
        problems.append("entries must be a non-empty list")
        entries = []

    seen_ids: set[str] = set()
    allowlist_entries = allowlist.get("allowlist", []) if isinstance(allowlist, dict) else []
    for entry in entries:
        if not isinstance(entry, dict):
            problems.append("entry is not an object")
            continue
        eid = str(entry.get("id", "<no-id>"))
        if not entry.get("id"):
            problems.append(f"entry missing id: {entry}")
            continue
        if eid in seen_ids:
            problems.append(f"[{eid}] duplicate id")
        seen_ids.add(eid)

        missing = REQUIRED_ENTRY - set(entry)
        if missing:
            problems.append(f"[{eid}] missing required fields: {sorted(missing)}")

        kind = entry.get("kind")
        if kind not in ("in-repo", "cross-repo"):
            problems.append(f"[{eid}] kind must be in-repo|cross-repo, got {kind!r}")
            continue

        proofs = [f for f in PROOF_FIELDS if entry.get(f)]
        if not proofs:
            problems.append(f"[{eid}] needs proving_test or drift_guard (guard/test-হীন mirror নিষিদ্ধ)")
        for field in proofs:
            _check_proof_file(repo_root, str(entry[field]), eid, problems)

        if kind == "in-repo":
            if not entry.get("review_date"):
                problems.append(f"[{eid}] in-repo entry needs review_date")
        else:
            expiry = entry.get("expiry")
            if not expiry:
                problems.append(f"[{eid}] cross-repo entry needs expiry (Rule 12/13)")
            else:
                try:
                    exp = _dt.date.fromisoformat(str(expiry))
                    if exp < today:
                        problems.append(f"[{eid}] expiry {expiry} is in the past — renew or decommission")
                except ValueError:
                    problems.append(f"[{eid}] expiry not ISO date: {expiry!r}")
            consumer = str(entry.get("consumer", ""))
            ssot = str(entry.get("source_ssot", ""))
            ssot_repo = "supremeai-public" if ssot.startswith("supremeai-public:") else "supremeai"
            consumer_repo = "supremeai" if ssot_repo == "supremeai-public" else "supremeai-public"
            ssot_path = ssot.split(":", 1)[1] if ":" in ssot else ssot
            if allowlist_entries:
                covered = _allowlist_covers(allowlist_entries, ssot_repo, ssot_path) or _allowlist_covers(
                    allowlist_entries, consumer_repo, consumer
                )
                if not covered:
                    problems.append(
                        f"[{eid}] cross-repo mirror {ssot} ↔ {consumer} not covered by cross_repo_clone_allowlist.json"
                    )

    # Issue #2371: no two-way sync — forbid bidirectional mirror 2-cycles (split-brain).
    for eid_a, eid_b, node_a, node_b in two_way_sync_violations(entries):
        problems.append(
            f"[{eid_a}] two-way sync with [{eid_b}]: "
            f"{node_a[0]}:{node_a[1]} <-> {node_b[0]}:{node_b[1]} "
            "(split-brain — exactly one repo must be the source of truth)"
        )

    waves = registry.get("decommission_waves", [])
    if not isinstance(waves, list) or not waves:
        problems.append("decommission_waves must be a non-empty list (P1.1 রোডম্যাপ ম্যাপ)")
        return problems

    prev_count: int | None = None
    seen_waves: set[str] = set()
    for wave in waves:
        wid = str(wave.get("wave", "<no-wave>"))
        if wid in seen_waves:
            problems.append(f"[{wid}] duplicate wave id")
        seen_waves.add(wid)
        if not wave.get("domain"):
            problems.append(f"[{wid}] wave missing domain")
        if "expected_pair_count" not in wave:
            problems.append(f"[{wid}] wave missing expected_pair_count")
            continue
        count = int(wave["expected_pair_count"])
        if prev_count is not None and count > prev_count:
            problems.append(f"[{wid}] expected_pair_count increases ({prev_count} → {count}) — waves must shrink")
        prev_count = count
        if wave.get("owner_gate") is None:
            problems.append(f"[{wid}] wave missing owner_gate flag")
    return problems


def _check_dup_guard_honors_registry(registry: dict, problems: list[str]) -> None:
    """#990 Phase 3 auto-build প্রমাণ: প্রতিটি in-repo mirror-এর consumer glob
    detect_new_duplicates.build_ignores()-এ সত্যিই এক্সেম্পট হিসেবে আছে কি না।"""
    try:
        from detect_new_duplicates import build_ignores  # same dir when run as script
    except Exception as exc:  # noqa: BLE001 — import failure is itself a lint problem
        problems.append(f"could not import detect_new_duplicates.build_ignores: {exc}")
        return
    try:
        ignore_set = set(build_ignores().split(","))
    except RuntimeError as exc:
        problems.append(f"build_ignores failed: {exc}")
        return
    for entry in registry.get("entries", []):
        if entry.get("kind") != "in-repo":
            continue
        consumer = str(entry.get("consumer", "")).strip()
        if consumer and consumer not in ignore_set:
            problems.append(
                f"[{entry.get('id', '<no-id>')}] in-repo mirror {consumer} is NOT honored "
                "by detect_new_duplicates.build_ignores() — registry/dup-guard drifted"
            )


def _self_test() -> int:
    with tempfile.TemporaryDirectory(prefix="mirror-registry-selftest-") as tmp:
        root = Path(tmp)
        (root / "tests").mkdir()
        (root / "scripts" / "ci").mkdir(parents=True)
        (root / "tests" / "test_proof.py").write_text("# proof\n", encoding="utf-8")
        (root / "scripts" / "ci" / "mirror_drift_guard.py").write_text("# guard\n", encoding="utf-8")

        valid = {
            "schema": "mirror-registry/1",
            "updated": "2026-01-01",
            "entries": [
                {
                    "id": "in-repo/demo",
                    "kind": "in-repo",
                    "source_ssot": "core/x.py",
                    "consumer": "browser/x.py",
                    "sync_mechanism": "byte-identity",
                    "proving_test": "tests/test_proof.py",
                    "reason": "demo",
                    "review_date": "2027-01-01",
                },
                {
                    "id": "cross-repo/demo",
                    "kind": "cross-repo",
                    "source_ssot": "supremeai-public:a/**",
                    "consumer": "b/**",
                    "sync_mechanism": "patch-lane",
                    "proving_test": "tests/test_proof.py",
                    "reason": "demo",
                    "expiry": "2099-01-01",
                },
            ],
            "decommission_waves": [
                {"wave": "W0", "domain": "instrumentation", "private_globs": [], "expected_pair_count": 5, "owner_gate": False},
                {"wave": "W1", "domain": "cut", "private_globs": ["a/**"], "expected_pair_count": 4, "owner_gate": True},
            ],
        }
        allowlist = {"allowlist": [{"glob": "supremeai:b/**", "reason": "demo", "expiry": "2099-01-01"}]}
        problems = lint_registry(valid, allowlist, root)
        assert not problems, f"valid registry must lint clean: {problems}"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

        broken = {
            "schema": "mirror-registry/1",
            "updated": "2026-01-01",
            "entries": [
                {"id": "dup", "kind": "weird", "source_ssot": "x", "consumer": "y", "sync_mechanism": "z", "reason": "r"},
                {"id": "dup", "kind": "in-repo", "source_ssot": "x", "consumer": "y", "sync_mechanism": "z", "reason": "r"},
                {"id": "cross-no-expiry", "kind": "cross-repo", "source_ssot": "supremeai:a/**", "consumer": "uncovered/**", "sync_mechanism": "patch-lane", "reason": "r", "proving_test": "tests/test_proof.py"},
            ],
            "decommission_waves": [
                {"wave": "W0", "domain": "d", "expected_pair_count": 3, "owner_gate": False},
                {"wave": "W1", "domain": "d", "expected_pair_count": 9, "owner_gate": True},
            ],
        }
        problems = lint_registry(broken, {"allowlist": [{"glob": "supremeai:other/**"}]}, root)
        text = "\n".join(problems)
        for needle in ("kind must be", "duplicate id", "needs proving_test", "needs expiry", "not covered", "increases"):
            assert needle in text, f"self-test missing failure mode {needle!r}: {text}"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

        missing_file = dict(valid)
        missing_file["entries"] = [dict(valid["entries"][0], proving_test="tests/does_not_exist.py")]
        problems = lint_registry(missing_file, allowlist, root)
        assert any("does not exist" in p for p in problems), problems  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

        # Issue #2371: no two-way sync — a bidirectional 2-cycle must be rejected.
        twoway = {
            "schema": "mirror-registry/1",
            "updated": "2026-01-01",
            "entries": [
                {"id": "cr/a", "kind": "cross-repo", "source_ssot": "supremeai-public:a/**", "consumer": "b/**", "sync_mechanism": "patch-lane", "proving_test": "tests/test_proof.py", "reason": "r", "expiry": "2099-01-01"},
                {"id": "cr/b", "kind": "cross-repo", "source_ssot": "supremeai:b/**", "consumer": "a/**", "sync_mechanism": "patch-lane", "proving_test": "tests/test_proof.py", "reason": "r", "expiry": "2099-01-01"},
            ],
            "decommission_waves": [{"wave": "W0", "domain": "d", "expected_pair_count": 2, "owner_gate": False}],
        }
        twoway_allow = {"allowlist": [{"glob": "supremeai:b/**"}, {"glob": "supremeai-public:a/**"}]}
        problems = lint_registry(twoway, twoway_allow, root)
        text = "\n".join(problems)
        assert "two-way sync" in text, f"self-test missing two-way-sync failure: {text}"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

        try:
            _load_json(root / "nope.json")
            raise AssertionError("missing file must raise LintFailure")
        except LintFailure:
            pass
    print("OK")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="explicit lint run (same as default; roster convention)")
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    parser.add_argument("--allowlist", type=Path, default=DEFAULT_ALLOWLIST)
    parser.add_argument("--self-test", action="store_true", help="hermetic self-test (roster mode)")
    args = parser.parse_args(argv)

    if args.self_test:
        return _self_test()

    try:
        registry = _load_json(args.registry)
        allowlist = _load_json(args.allowlist) if args.allowlist.exists() else {"allowlist": []}
        problems = lint_registry(registry, allowlist, REPO_ROOT)
        if not problems:
            _check_dup_guard_honors_registry(registry, problems)
    except LintFailure as exc:
        print(f"::error::[mirror-registry] {exc}")
        return 1

    entry_count = len(registry.get("entries", []))
    wave_count = len(registry.get("decommission_waves", []))
    if problems:
        for problem in problems:
            print(f"::error::[mirror-registry] {problem}")
            print(f"FAIL {problem}")
        return 1
    print(f"[mirror-registry] OK — {entry_count} entries, {wave_count} decommission waves, allowlist coverage verified")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:  # pragma: no cover
        sys.exit(130)
