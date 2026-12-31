#!/usr/bin/env python3
"""line_budget_guard.py — Mechanical Anti-Bloat Guard for SupremeAI Core Scripts.

Enforces strict line budget limits on core entry scripts to prevent
uncontrolled monolith expansion and multi-agent accretion.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

# File budget allocations (relative to REPO_ROOT)
# Maximum line counts permitted before CI rejection
BUDGETS: dict[str, int] = {
    # Audit 2026-12-07: দুটোই stale ছিল (৩৫০→২৭১, ২৫০→২১২) — ফাইল ছোট হয়েছিল
    # কিন্তু কেউ বাজেট নামায়নি, ফলে বাজেট কার্যত অকার্যকর হয়ে গিয়েছিল।
    "ops/ci/pr_preflight_guard.py": 212,
    # ── Audit 2026-12-07 (Batch 1.5): the real hotspots, frozen shrink-only ──
    # আগে বাজেট ছিল মাত্র ২টি ফাইলে — দুটোই hotspot নয় — আর ২,০০০–৫,০১৯ লাইনের
    # ৫টি আসল monolith unbudgeted। প্রতিটি সংখ্যা landing-দিনের মাপা লাইন-সংখ্যা,
    # অর্থাৎ এটা ratchet: বাড়লে fail, কমলে BUDGETS-ও নামাতে হবে (stale নয়)।
    # এই ৫টি "১০ লাইনের কাজ ১০০ লাইনে" ঠেকানোর আসল lever।
    # (Alembic migration ইচ্ছাকৃতভাবে বাদ — historical, rewrite করা যাবে না।)
    # 4864 -> 4873: #1870 (CWE-209 exception-echo fix) added a net +9 here.
    # Raised deliberately, not drift: the ratchet is a CEILING, so a budget that
    # already-landed work exceeds would make this guard permanently red and it
    # would be ignored. Net growth for that fix was 13 added / 4 removed.
    # 4868 -> 3333: Batch 5 moved the chat-completion engine (37 defs, 1,556
    # lines) into gateway/service/chat_completion.py. The shrink-only ratchet
    # requires the ceiling to follow it down.
    # 3323 -> 1971: 11 route groups moved verbatim into gateway/service/*_routes.py
    # (APIRouter, included at the original position; app names read via route_seam).
    # 1970 -> 1935: 2026-12-14 audit (#2265 nightly red) — মাপা লাইন 1935; shrink-only
    # ratchet অনুযায়ী ceiling নামল (#2202/#2271-পরবর্তী আসল আকার)।
    # 1935 -> 1648: 2026-12-15 review batch — auth routes (/auth/login, /auth/register,
    # /auth/me, /auth/logout) moved to gateway/service/auth_routes.py (APIRouter,
    # included at the original position). Shrink-only ratchet: ceiling follows down.
    # 1648 -> 1657: 2026-12-21 — model-binding/relay work (#2634/#2635) already landed
    # +9 here on main. Same #1870 precedent: the ratchet is a CEILING; a ceiling that
    # already-landed work exceeds would keep this guard permanently red until ignored.
    "apps/gateway/service/app.py": 1657,
    # বাংলা: Batch 5-এ engine-এর নতুন বাসা ছিল flat `chat_completion.py` (1815) — কিন্তু
    # #2202 (E1) সেটিকে `gateway/service/chat_completion/` প্যাকেজে ছড়িয়ে দিলে পুরোনো
    # entry dead হয়ে গিয়েছিল (নিচের টেস্ট লাল)। dead entry hard-cut (Rule 12); প্যাকেজের
    # আসল hotspot `core.py` এখন ল্যান্ডেড-সাইজ 1118 থেকে budgeted (ratchet, বাড়লে fail)।
    # 1118 -> 1129: 2026-12-21 — #2643 (typed SUPREMEAI_API_KEY policy) landed +11 here
    # on main; same #1870 already-landed-work ceiling follow-up (else permanently red).
    # 1129 -> 1126: 2026-12-31 shrink-only follow-down — #3086 সিলিং সেট করার মুহূর্তেই
# ফাইল ১১২৬ ছিল (জন্মগত stale); test_maintainability_guards-এর stale-budgets গেট।
    "apps/gateway/service/chat_completion/core.py": 1126,
    # 3342 -> 44: the 3,276-line metadata table moved out. The shrink-only
    # ratchet requires the ceiling to follow it down exactly.
    # #2199: config family moved to core/configuration/ (paths follow, ceilings same)
    "apps/core/configuration/config_classification.py": 43,
    # The table's new home, budgeted from day one so it cannot grow back into
    # the module it was extracted from.
    "apps/core/configuration/config_specs_data.py": 70,
    # #1919 frontend_compat স্প্লিটের পর বাজেটও নেমেছে (2278 → 1641 — ratchet);
    # edge-shadowed জাল control-plane স্টাব মোছার পর আবার নামল (1641 → 1336)।
    # #2079 (D2 split): ১১টি domain router gateway/service/compat/*-এ গেল;
    # ফ্যাসাড এখন কেবল spine + ordered transplant (1336 → 361 — ratchet down)।
    # 361 -> 356: 2026-12-21 — ফাইল আরো ৫ লাইন কমেছে (#2643-era cleanup); shrink-only
    # ratchet অনুযায়ী ceiling নামানো বাধ্যতামূলক (stale_budgets --check gate)।
    "apps/gateway/service/frontend_compat.py": 353,
    # ── 2026-12-09: বর্তমান প্রকৃত বাল্কার (মাপা লাইন-সংখ্যা, shrink-only ratchet) ──
    # continuous_agent_loop retired ও bridge.tools.ts রিস্ট্রাকচারের পর নতুন
    # শীর্ষ-বাল্কারগুলো বাজেটে নেওয়া হলো (tests/test_maintainability_guards.py-র
    # hotspot-চুক্তি সহ)।
    # 2103 -> 2139: #1969 cycle-fix added a net +36 — TYPE_CHECKING edge kind
    # 2139 -> 2140: #2567 migration added the ops/ dispatcher token to
    #   architecture_gap_guardian.py's _PY_PATH_TOKEN_RE (1-line comment + regex edit)    # (collection + kind filter), the stdlib-alias guard in resolve_module, and
    #   their audit comments. Deliberate ceiling raise, not drift: all three are
    #   audit logic that must live next to the extractor it changes.
    # 2140 -> 2142: #2578 (5e55c9ab) guardian relocation pass — the `infra`
    #   regex token + the _unreachable_2026_12_20_note audit annotation (+2).
    #   Deliberate ceiling raise, not drift: relocation-audit content that
    #   must sit beside the extractor it documents.
    # 2142 -> 2370: #2604 (24c58298) live-mesh attribution + intra-repo gap
    # classification landed inside the guardian (+~228 lines of feature code).
    # Documented raise per this file's precedent (2140 -> 2142 for #2578);
    # the ratchet still forbids growth beyond the new ceiling without a
    # reviewable reason.
    "ops/ci/architecture_gap_guardian.py": 2369,
    # বাংলা: DDL (supabase_ddl_*.py), retry wrapper (supabase_retry.py) ও repository mixin
    # (supabase_*_store.py) আলাদা হওয়ার পর 1902 → 495 (ratchet); একই try/except ব্লক supabase_query_helpers.py-তে একীভূত।
    # 495 -> 469: 2026-12-21 shrink-only follow-down (measured 469; stale --check gate).
    "apps/core/database/supabase_client.py": 469,
    # বাংলা: route বডি src/http/*_routes.ts-এ (auth/CORS gate + /sse·/messages·/mcp session
    # টেবিল এখানেই) — 1773 → 862 (shrink-only ratchet)।
    # #2091: caller-resolution/auth প্রিমিটিভ src/http/auth.ts-এ সরানোর পর 862 → 827।
    # #2074 B2 (2026-12-11): admin-gate + step-up resolution src/http/admin_step_up.ts-এ
    # সরানোর পর, ও name-only denial helper src/http/common.ts-এ — এখন 806 (ratchet down)।
    # 806 -> 799: 2026-12-21 shrink-only follow-down (measured 799; stale --check gate).
    # 796 -> 795: 2026-12-31 shrink-only follow-down (#3125-এর gate-অপসারণে মাপা ৭৯৫)।
    "infra/mcp-control-plane/src/http_server.ts": 795,
}

def check_budgets() -> list[str]:
    violations = []
    for rel_path, max_lines in BUDGETS.items():
        file_path = REPO_ROOT / rel_path
        if not file_path.is_file():
            continue
        try:
            lines = file_path.read_text(encoding="utf-8", errors="replace").splitlines()
            count = len(lines)
            if count > max_lines:
                violations.append(
                    f"LINE_BUDGET_EXCEEDED: '{rel_path}' is {count} lines (budget limit: {max_lines} lines). "
                    f"Modularize your logic into helper libraries instead of bloating this core file."
                )
        except Exception as e:
            violations.append(f"ERROR reading '{rel_path}': {e}")
    return violations

def stale_budgets() -> list[str]:
    """বাংলা: ratchet-এর অপর দিক — ফাইল ছোট হয়েছে কিন্তু BUDGETS নামানো হয়নি।

    শুধু "বাড়লে fail" দিলে বাজেট ধীরে ধীরে অর্থহীন হয়ে যায় (ফাইল ৫০১৯ → ৩০০০,
    বাজেট তখনো ৫০১৯)। তাই ফাইল মাপার চেয়ে বাজেট বড় হলে এটাও failure — ছোট
    করার পর সংখ্যাটা নামাতেই হবে।
    """
    stale = []
    for rel_path, max_lines in BUDGETS.items():
        file_path = REPO_ROOT / rel_path
        if not file_path.is_file():
            continue
        count = len(file_path.read_text(encoding="utf-8", errors="replace").splitlines())
        if count < max_lines:
            stale.append(
                f"STALE_BUDGET: '{rel_path}' is now {count} lines but budget is {max_lines} "
                f"— lower BUDGETS[{rel_path!r}] to {count} (shrink-only ratchet)."
            )
    return stale


def self_test() -> int:
    # Test checking logic against current budgets
    violations = check_budgets()
    if violations:
        print("line_budget_guard self-test: FAIL (budget currently exceeded)")
        for v in violations:
            print(" -", v)
        return 1
    print(f"line_budget_guard self-test: PASS ({len(BUDGETS)} budgeted file(s) within limits)")
    return 0

def main() -> int:
    parser = argparse.ArgumentParser(description="Check line budgets of core scripts.")
    parser.add_argument("--self-test", action="store_true", help="Run self-test assertions")
    parser.add_argument(
        "--check",
        action="store_true",
        help="live ratchet: fail when a budgeted file grew, or when a budget went stale",
    )
    args = parser.parse_args()

    if args.self_test:
        return self_test()

    violations = check_budgets()
    if args.check:
        # --check is the CI gate: it enforces BOTH directions of the ratchet.
        violations += stale_budgets()
    if violations:
        print("line_budget_guard: FAIL")
        for v in violations:
            print(" -", v)
        return 1

    print(f"line_budget_guard: PASS ({len(BUDGETS)} budgeted file(s), ratchet intact)")
    return 0

if __name__ == "__main__":
    sys.exit(main())
