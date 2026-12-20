"""mirror_pair_policy.py — is a baseline duplicate pair actually justified?

বাংলা (audit 2026-12-07, Batch 3a):

  `detect_new_duplicates.py` ইতিমধ্যে ১,৪৭০ লাইনের; তার উপর ৮৬ লাইনের এই
  নীতিটা বসালে monolith grow হয় (new_code_budget_guard ধরেছে: +১১৯)। তাই
  শ্রেণিবিন্যাসের নীতিটা এখানে আলাদা।

  প্রশ্নটা সহজ কিন্তু গুরুত্বপূর্ণ: baseline-এ থাকা মানে "পুরনো", "ন্যায্য" নয়।
  তিনটি উত্তর:
    intentional — একটা মেয়াদসহ allowlist এন্ট্রি (source_of_truth + reason) আছে
    debt        — আছে, কিন্তু স্পষ্টভাবে "একই লজিক দুই জায়গায়" (intentional নয়)
    unexplained — কোনোটাই নেই ⇒ fail

  `debt` আলাদা রাখা ইচ্ছাকৃত: edge-runtime-এর duplicate গুলোকে "intentional"
  বললে সত্যিকারের কাজটা চিরকালের জন্য ঢাকা পড়ে যেত।
"""

from __future__ import annotations

import fnmatch
from typing import Any


def classify_baseline(
    baseline: dict[str, Any], entries: list[dict[str, Any]], today: str
) -> list[dict[str, Any]]:
    """প্রতিটি baseline pair-কে শ্রেণিবদ্ধ করে; `unexplained` মানে কোনো প্রহরী নেই।

    বাংলা (audit 2026-12-07, Batch 3a — কেন এটা দরকার):

      baseline-এ থাকা মানেই "জ্ঞাত আর গ্রহণযোগ্য" নয়। baseline শুধু `diff_baseline`-এ
      ব্যবহৃত হয় — অর্থাৎ সে বলতে পারে "এটা নতুন নয়", কিন্তু বলতে পারে না "এটা
      কেন আছে, আর কে পাহারা দিচ্ছে"। ফলে একটা pair চিরকাল baseline-এ পড়ে থাকতে
      পারে: না কোনো allowlist glob (মেয়াদসহ), না কোনো proving test। মাপা ফল
      (2026-12-07): ১০টি cross-repo pair-এর ৫টির কোনো ব্যাখ্যাই ছিল না, যার মধ্যে
      ছিল `timingSafeEqualStrings`-এর মতো **security primitive** — দুই রিপোতে
      দুবার লেখা, কোনো sync নেই।

    তিনটি শ্রেণি:

      intentional — একটা নির্দিষ্ট allowlist glob ম্যাচ করে (source_of_truth +
                    expiry আছে)। এটাই একমাত্র "গ্রহণযোগ্য" শ্রেণি।
      lagging     — ওই একই ফাইলের একমাত্র pair, আর সে allowlist glob-এর *নিচে*
                    পড়ে কিন্তু plan ডকে lagging বলে চিহ্নিত। এখানে 별도 চিহ্ন নেই,
                    তাই lagging আলাদা করা যায় না — documented side-effect।
      unexplained — কোনোটাই না। এটাই fail করা উচিত।

    `.importlinter`-এর `ignore_imports`-এর মতোই নীতি: ব্যতিক্রম ঘোষিত হতে হবে,
    নিঃশব্দে সহ্য করা যাবে না।
    """
    out: list[dict[str, Any]] = []
    for pair in baseline.get("pairs") or []:
        repo_a, path_a = pair.get("repo_a", ""), pair.get("path_a", "")
        repo_b, path_b = pair.get("repo_b", ""), pair.get("path_b", "")
        sides = (f"{repo_a}:{path_a}", f"{repo_b}:{path_b}")
        matched: dict[str, Any] | None = None
        expired: dict[str, Any] | None = None
        for entry in entries:
            glob = str(entry.get("glob") or "")
            if not glob or not any(fnmatch.fnmatch(side, glob) for side in sides):
                continue
            if str(entry.get("expiry") or "") < today:
                expired = entry
                continue
            matched = entry
            break
        if matched is not None:
            # `classification` on the allowlist entry distinguishes a pair that is
            # genuinely shared on purpose from one that is merely tolerated. Both
            # carry an expiry, so debt escalates on its own: once the date passes,
            # pair_allowed stops honouring the entry and the pair falls into
            # "unexplained" -> failure. No second registry, no silent forgiveness.
            kind = str(matched.get("classification") or "intentional")
            if kind not in ("intentional", "debt"):
                classification = "unexplained"
                reason = f"allowlist entry {matched['glob']} has unknown classification"
            else:
                classification = kind
                reason = str(matched.get("reason") or f"allowlisted by {matched['glob']}")
        elif expired is not None:
            classification, reason = (
                "unexplained",
                f"allowlist entry {expired['glob']} EXPIRED on {expired.get('expiry')}",
            )
        else:
            classification = "unexplained"
            reason = (
                "no allowlist glob covers this pair — add an expiry-dated entry "
                "with a reason, or reuse the owning side"
            )
        out.append(
            {
                "path_a": path_a,
                "path_b": path_b,
                "kind": pair.get("kind"),
                "lines": pair.get("lines"),
                "classification": classification,
                "reason": reason,
            }
        )
    return out


def unexplained_pairs(
    baseline: dict[str, Any], entries: list[dict[str, Any]], today: str
) -> list[dict[str, Any]]:
    """শুধু `unexplained` — caller এটাকে fail হিসেবে ব্যবহার করে।"""
    return [
        p
        for p in classify_baseline(baseline, entries, today)
        if p["classification"] == "unexplained"
    ]


# ── reporting helpers (moved out of the 1,470-line engine) ───────────────────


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
