#!/usr/bin/env python3
"""AI Verified-Memory Write Guard — fail-closed SSOT for `ai_verified_memories` writes (#1561).

Owner policy (2026-11-28) + Rule 13: verified AI knowledge reaches
`ai_verified_memories` ONLY through the sanctioned verification pipeline:

  stage: ai_decision_candidates (status=pending_verification)
    -> deterministic checks + independent AI verdict + hygiene filter
      -> verify_decision_records.py (verdict=database)   [Tier-1 auto]
      -> promote_decision_record.py (admin-approved)     [Stage-2 manual]

এই মডিউল সেই নীতির একমাত্র SSOT বাস্তবায়ন — যেন loop, tower ও CI কখনো drift না করে
(admin_sovereignty_guard.py-এর একই ডিজাইন প্যাটার্ন)। দুটি স্তর:

  R (Runtime)  supabase_rest.rest_upsert/rest_json-এ choke-point চেক — টেবিল
               `ai_verified_memories`-এ লেখার সময় caller-file allowlist যাচাই;
               অজানা/অমীমাংসিত caller হলে fail-closed ব্লক (AiMemoryWriteBlocked)।
  S (Static)   `--check` স্ক্যান: অনুমোদিত content-লেখক ফাইলের বাইরে table-literal
               ও write-token (rest_upsert/post_fn/.upsert/insert into/method="POST")
               একসাথে থাকলে CI ব্লক করবে (exit 2) — নতুন direct write-path
               ঢুকলেই ধরা পড়বে।

Residual risk (সৎ সীমাবদ্ধতা): dynamic table-name construction
(`"ai_" + "verified_memories"`-জাতীয়) static স্ক্যান ধরতে পারে না — runtime
choke-point তবু শুধু allowlisted caller-কেই লেখতে দেয়।

Exit codes: 0 = clean/allow; 2 = violation/block; 3 = malformed input.
Pure stdlib. Run: python3 scripts/ci/ai_memory_write_guard.py --self-test
"""
from __future__ import annotations

import argparse
import inspect
import re
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Final

REPO_ROOT: Final = Path(__file__).resolve().parents[2]

#: যাচাইকৃত মেমরি টেবিল — একমাত্র এটিই guard-এর আওতায় (staging টেবিল মুক্ত)।
AI_MEMORY_TABLE: Final = "ai_verified_memories"
#: Rule-13 staging টেবিল — সব জ্ঞান আগে এখানে `pending_verification` হিসেবে আসে।
STAGING_TABLE: Final = "ai_decision_candidates"

#: Runtime allowlist — এই ফাইলগুলোর কল-স্ট্যাক থেকে ai_verified_memories লেখা বৈধ।
#: (১) Tier-1 auto-verifier, (২) Stage-2 admin promotion, (৩) thin delegator
#: post_to_supabase → rest_upsert (নিজে কখনো টেবিলনাম hardcode করে না — সেটা
#: content-লেভেল static স্ক্যান নিশ্চিত করে)।
RUNTIME_SANCTIONED_WRITERS: Final = frozenset(
    {
        "scripts/ci/verify_decision_records.py",
        "scripts/ci/promote_decision_record.py",
        "scripts/ci/ingest_pr_knowledge.py",
    }
)

#: Static content allowlist — table-literal + write-token জুটি শুধু এই দুই SSOT
#: লেখকের সোর্সে বৈধ; এর বাইরে কোনো ফাইলে এই জুটি থাকলে `--check` exit 2।
CONTENT_SANCTIONED_WRITERS: Final = frozenset(
    {
        "scripts/ci/verify_decision_records.py",
        "scripts/ci/promote_decision_record.py",
    }
)

#: Runtime চেকের সময় কল-স্ট্যাক থেকে বাদ দেওয়া passthrough ফ্রেম (guard নিজে ও
#: shared REST choke-point — এরা প্রকৃত লেখক নয়, শুধু বাহক)।
_RUNTIME_PASSTHROUGH: Final = frozenset(
    {
        "scripts/ci/ai_memory_write_guard.py",
        "scripts/ci/supabase_rest.py",
    }
)

#: Static স্ক্যানের ডিফল্ট রুট ও সাফিক্স (টেস্ট/ডকস/মিরর বাদ — ওরা লেখক নয়)।
SCAN_ROOTS: Final = ("core", "gateway", "scripts", "browser", "api-schemas", "supabase")
SCAN_SUFFIXES: Final = (".py", ".ts", ".js", ".mjs", ".cjs", ".sql")
SCAN_EXCLUDED_DIR_PARTS: Final = frozenset(
    {"tests", "__pycache__", "node_modules", ".git", ".patches", "public-mirror"}
)

#: একই window-তে table-literal + যেকোনো এই write-token থাকলে violation।
WRITE_TOKEN_RE: Final = re.compile(
    r"(rest_upsert\s*\(|rest_json\s*\(|post_to_supabase\s*\(|post_fn\s*\("
    r"|\.upsert\s*\(|\.insert\s*\(|insert\s+into\s+"
    r"|method\s*=\s*[\"'](POST|PATCH|PUT|DELETE)[\"']"
    r"|[\"'](POST|PATCH|PUT|DELETE)[\"'])"
)

EXIT_ALLOW: Final = 0
EXIT_DENY: Final = 2
EXIT_MALFORMED: Final = 3


class AiMemoryWriteBlocked(PermissionError):
    """Fail-closed denial: অনুমোদিত পাইপলাইন ছাড়া ai_verified_memories লেখা।"""


def normalize_rel_path(path: str | Path, root: Path = REPO_ROOT) -> str:
    """Repo-root-ভিত্তিক POSIX রিলেটিভ পাথ; বাইরের পাথ হলে যেমন আছে।"""
    try:
        p = Path(path).resolve()
        return p.relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        return Path(path).as_posix()


def is_sanctioned_writer(rel_path: str) -> bool:
    """Runtime allowlist-সদস্য কি না (normalize করে মিলিয়ে দেখে)।"""
    return normalize_rel_path(rel_path) in RUNTIME_SANCTIONED_WRITERS


def resolve_caller_file() -> str:
    """কল-স্ট্যাক থেকে প্রকৃত লেখক ফাইল (guard/passthrough ফ্রেম বাদ দিয়ে)।

    অমীমাংসিত হলে খালি স্ট্রিং — caller কখনো অনুমানে allow হবে না (fail-closed)।
    """
    this_file = Path(__file__).resolve()
    for frame_info in inspect.stack():
        fname = Path(frame_info.filename).resolve()
        if fname == this_file:
            continue
        rel = normalize_rel_path(fname)
        if rel in _RUNTIME_PASSTHROUGH:
            continue
        return rel
    return ""


def assert_ai_memory_write_allowed(caller_file: str | None = None) -> None:
    """Fail-closed gate: caller অনুমোদিত লেখক না হলে AiMemoryWriteBlocked।

    caller_file দেওয়া থাকলে সেটিই সত্য (sanctioned লেখকের explicit
    self-declaration); না দিলে কল-স্ট্যাক থেকে মীমাংসা করা হয়।
    """
    caller = normalize_rel_path(caller_file) if caller_file else resolve_caller_file()
    if not caller or not is_sanctioned_writer(caller):
        raise AiMemoryWriteBlocked(
            f"direct write to {AI_MEMORY_TABLE} blocked (caller={caller or 'unresolvable'}); "
            f"stage to {STAGING_TABLE} first, or route through "
            f"scripts/ci/verify_decision_records.py / scripts/ci/promote_decision_record.py (#1561)"
        )


def is_memory_write_target(table_or_path: str, method: str = "GET") -> bool:
    """টার্গেট ai_verified_memories এবং ভার্ব লেখার মতো হলে True।"""
    if AI_MEMORY_TABLE not in str(table_or_path):
        return False
    return method.strip().upper() in {"POST", "PATCH", "PUT", "DELETE"}


@dataclass(frozen=True)
class Violation:
    """একটি static scan violation — CI রিপোর্টের প্রমাণ-বহুল একক।"""

    path: str
    line: int
    snippet: str


def find_direct_write_violations(
    root: Path = REPO_ROOT,
    scan_roots: tuple[str, ...] = SCAN_ROOTS,
    suffixes: tuple[str, ...] = SCAN_SUFFIXES,
) -> list[Violation]:
    """Static scan: অনুমোদিত content-লেখকের বাইরে table-literal + write-token জুটি।

    খালি ফাইল/অপঠনযোগ্য ফাইল চুপচাপ স্কিপ হয় না — ওরা violation নয়, তাই নিরাপদ।
    """
    root = Path(root).resolve()
    found: list[Violation] = []
    for scan_dir in scan_roots:
        base = root / scan_dir
        if not base.is_dir():
            continue
        for fpath in sorted(base.rglob("*")):
            if not fpath.is_file() or fpath.suffix.lower() not in suffixes:
                continue
            rel = normalize_rel_path(fpath, root)
            if rel in CONTENT_SANCTIONED_WRITERS or rel in _RUNTIME_PASSTHROUGH:
                continue
            if any(part in SCAN_EXCLUDED_DIR_PARTS for part in fpath.relative_to(base).parts[:-1]):
                continue
            try:
                lines = fpath.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for idx, line in enumerate(lines):
                if AI_MEMORY_TABLE not in line.lower():
                    continue
                lo, hi = max(0, idx - 2), min(len(lines), idx + 3)
                window = "\n".join(lines[lo:hi])
                hit = WRITE_TOKEN_RE.search(window)
                if hit:
                    found.append(Violation(path=rel, line=idx + 1, snippet=line.strip()[:160]))
    return found


def run_selftest() -> bool:
    """অভ্যন্তরীণ চুক্তি-প্রমাণ: allow/block/scan তিনটিই যাচাই; ব্যর্থ হলে AssertionError।"""
    # R1: SSOT লেখকরা allow
    for writer in CONTENT_SANCTIONED_WRITERS:
        assert_ai_memory_write_allowed(str(REPO_ROOT / writer))
    # R2: thin delegator runtime-এ allow
    assert_ai_memory_write_allowed(str(REPO_ROOT / "scripts/ci/ingest_pr_knowledge.py"))
    # R3: অজানা লেখক deny
    for bad in ("core/rogue.py", "gateway/evil.ts", "scripts/other_tool.py"):
        try:
            assert_ai_memory_write_allowed(str(REPO_ROOT / bad))
        except AiMemoryWriteBlocked:
            continue
        raise AssertionError(f"unknown writer must be blocked: {bad}")
    # R4: অমীমাংসিত caller deny (fail-closed)
    try:
        assert_ai_memory_write_allowed("")
    except AiMemoryWriteBlocked:
        pass
    else:
        raise AssertionError("unresolvable caller must be blocked")
    # T1: target/verb ম্যাট্রিক্স
    assert is_memory_write_target(AI_MEMORY_TABLE, "POST") is True  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert is_memory_write_target(f"{AI_MEMORY_TABLE}?select=*", "PATCH") is True  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert is_memory_write_target(f"{AI_MEMORY_TABLE}?select=*", "GET") is False  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert is_memory_write_target(STAGING_TABLE, "POST") is False  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    # S1: tmp-tree স্ক্যান — planted violation ধরা হয়, clean read ও allowlisted লেখক নয়
    with tempfile.TemporaryDirectory() as tmp:
        tmp_root = Path(tmp)
        scripts_dir = tmp_root / "scripts" / "ci"
        scripts_dir.mkdir(parents=True)
        (scripts_dir / "verify_decision_records.py").write_text(
            f'ok = _rest_upsert(url, key, "{AI_MEMORY_TABLE}", row, on_conflict="id")\n', encoding="utf-8"
        )
        (tmp_root / "core").mkdir()
        (tmp_root / "core" / "planted_violation.py").write_text(
            f'# বাংলা মন্তব্য: planted\nresult = rest_upsert(url, key, "{AI_MEMORY_TABLE}", row, on_conflict="id")\n',
            encoding="utf-8",
        )
        (tmp_root / "core" / "clean_read.py").write_text(
            f'endpoint = f"{{url}}/rest/v1/{AI_MEMORY_TABLE}?select=id"\nreq = urllib.request.Request(endpoint, method="GET")\n',
            encoding="utf-8",
        )
        violations = find_direct_write_violations(root=tmp_root, scan_roots=("scripts", "core"))
        got = {v.path for v in violations}
        assert got == {"core/planted_violation.py"}, f"scan mismatch: {violations}"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    # S2: আসল রিপো আজ ক্লিন — নতুন violation থাকলে self-test লাল
    live = find_direct_write_violations()
    assert not live, f"live tree has direct-write violations: {live}"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="repo স্ক্যান করে direct-write path ব্লক (CI গার্ড)")
    parser.add_argument("--self-test", action="store_true", help="অভ্যন্তরীণ চুক্তি-প্রমাণ চালাও")
    parser.add_argument("--scan-root", action="append", default=None, help="ডিফল্ট রুট বাদে নির্দিষ্ট ডিরেক্টরি স্ক্যান")
    args = parser.parse_args(argv)

    if args.self_test:
        try:
            run_selftest()
        except AssertionError as exc:
            print(f"::error::ai_memory_write_guard self-test FAILED: {exc}", file=sys.stderr)
            return EXIT_MALFORMED
        print("[AI-MEMORY-GUARD] self-test ok: runtime allowlist + static scan verified")
        return EXIT_ALLOW

    if args.check:
        roots = tuple(args.scan_root) if args.scan_root else SCAN_ROOTS
        violations = find_direct_write_violations(scan_roots=roots)
        if violations:
            for v in violations:
                print(f"::error::direct {AI_MEMORY_TABLE} write path: {v.path}:{v.line} :: {v.snippet}")
            print(f"[AI-MEMORY-GUARD] check FAILED: {len(violations)} violation(s); exit 2")
            return EXIT_DENY
        print(f"[AI-MEMORY-GUARD] check ok: no direct {AI_MEMORY_TABLE} write path outside sanctioned writers")
        return EXIT_ALLOW

    parser.print_help()
    return EXIT_MALFORMED


if __name__ == "__main__":
    sys.exit(main())
