"""GitHub Actions cache pressure policy (roadmap Plan B) — বিশুদ্ধ সিদ্ধান্ত ইঞ্জিন।

একটাই cleaner: `scripts/ci/nightly_repo_hygiene.py --purge-gh-caches`। এই মডিউলে
কোনো API call/DELETE নেই — শুধু নীতি-সিদ্ধান্ত (টেস্টযোগ্য):

- usage ≤ `report_limit_bytes` (ডিফল্ট 8 GiB): শুধু রিপোর্ট, কোনো পরিষ্কার নয়।
- usage > সীমা: নিরাপদ প্রার্থীদের মধ্যে থেকে পরিষ্কার, লক্ষ্য `reclaim_target_bytes`
  (ডিফল্ট 7 GiB-তে নামানো) — লক্ষ্য পূর্ণ হলেই থামে (stop-at-target)।
- নিরাপদ প্রার্থী শেষ হলেও লক্ষ্য পূর্ণ না হলে থামে + অপর্যাপ্ত ক্ষমতা রিপোর্ট।

নিরাপদ প্রার্থী (eligible) কেবল:
  * `refs/pull/<n>/merge|head` cache — ওই PR **বন্ধ** (closed/merged) হয়ে
    `closed_pr_grace_hours` (ডিফল্ট ২৪ ঘণ্টা) অতিক্রান্ত হলে; PR পুনরায় খোলা
    হলে সুরক্ষিত।
  * branch cache — শাখা মুছে ফেলা হলে (API 404) grace অতিক্রান্ত হলে, অথবা
    শাখা টিকে থাকলেও অসক্রিয় (`branch_inactive_days`, ডিফল্ট ১৪ দিন) হলে।
  * শাখা protected (API `protected: true`) বা নাম `PROTECTED_BRANCH_PATTERNS`-এ
    মিললে কখনো নয়; main/active-PR cache কখনো নয়।
  * অস্পষ্ট/Ambiguous অবস্থা বা API ত্রুটি → skip + রিপোর্ট (fail-safe)।

অগ্রাধিকার (নির্দিষ্ট, সুনির্দিষ্ট): আকার অনুযায়ী descending, তারপর last_access
ascending, তারপর id — বড়+পুরনো আগে। Delete-এর ঠিক আগে re-check (কলার করে);
re-check-এ বদল পেলে সেই cache বাদ (বাস্তবিক race সীমাবদ্ধতা রিপোর্ট করা হয়)।
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from fnmatch import fnmatchcase
from typing import Any, Callable

GIB = 1024 ** 3

DEFAULT_REPORT_LIMIT_BYTES = 8 * GIB
DEFAULT_RECLAIM_TARGET_BYTES = 7 * GIB
DEFAULT_CLOSED_PR_GRACE_HOURS = 24
DEFAULT_BRANCH_INACTIVE_DAYS = 14

# কখনো মুছবে না — প্রতিরক্ষামূলক নাম-তালিকা (শাখা API-তে protected দেখালেও অতিরিক্ত সুরক্ষা)।
PROTECTED_BRANCH_PATTERNS = (
    "main",
    "master",
    "production",
    "staging",
    "release/*",
    "deploy/*",
)


@dataclass(frozen=True)
class CachePolicy:
    report_limit_bytes: int = DEFAULT_REPORT_LIMIT_BYTES
    reclaim_target_bytes: int = DEFAULT_RECLAIM_TARGET_BYTES
    closed_pr_grace_hours: int = DEFAULT_CLOSED_PR_GRACE_HOURS
    branch_inactive_days: int = DEFAULT_BRANCH_INACTIVE_DAYS


@dataclass
class CacheRecord:
    cache_id: int
    key: str
    ref: str
    size_bytes: int
    last_access: datetime
    created_at: datetime | None = None


@dataclass
class Decision:
    cache_id: int
    decision: str  # "eligible" | "protected" | "skip"
    reason: str
    category: str  # "pr" | "branch" | "other"
    record: CacheRecord = field(repr=False, default=None)  # type: ignore[assignment]


def parse_cache_record(raw: dict[str, Any]) -> CacheRecord | None:
    """API রেকর্ড → CacheRecord; অসম্পূর্ণ/অচল হলে None (fail-safe skip)।"""
    if not isinstance(raw, dict):
        return None
    cache_id = raw.get("id")
    key = raw.get("key")
    ref = raw.get("ref")
    size = raw.get("size_in_bytes")
    if not isinstance(cache_id, int) or not isinstance(key, str) or not isinstance(ref, str):
        return None
    try:
        last_access = datetime.fromisoformat(
            str(raw.get("last_accessed_at") or raw.get("created_at") or "").replace("Z", "+00:00")
        ).astimezone(timezone.utc)
    except ValueError:
        return None
    created_at = None
    if raw.get("created_at"):
        try:
            created_at = datetime.fromisoformat(str(raw["created_at"]).replace("Z", "+00:00")).astimezone(timezone.utc)
        except ValueError:
            created_at = None
    return CacheRecord(
        cache_id=cache_id,
        key=key,
        ref=ref,
        size_bytes=int(size or 0),
        last_access=last_access,
        created_at=created_at,
    )


def paginate_caches(fetch_page: Callable[[int], dict], *, max_pages: int = 50) -> list[dict]:
    """সব পেজ সংগ্রহ (B0: >100 cache-এর pagination); fetch_page(page_no) → API dict।"""
    records: list[dict] = []
    for page in range(1, max_pages + 1):
        data = fetch_page(page)
        batch = data.get("actions_caches") if isinstance(data, dict) else None
        if not batch:
            break
        records.extend(r for r in batch if isinstance(r, dict))
        if len(batch) < 100:
            break
    return records


def ref_category(ref: str) -> str:
    if ref.startswith("refs/pull/"):
        return "pr"
    if ref.startswith("refs/heads/"):
        return "branch"
    return "other"


def pr_number_from_ref(ref: str) -> int | None:
    """`refs/pull/<n>/merge|head` → n; অন্য কিছু → None।"""
    parts = ref.split("/")
    if len(parts) == 4 and parts[0] == "refs" and parts[1] == "pull" and parts[3] in ("merge", "head"):
        try:
            return int(parts[2])
        except ValueError:
            return None
    return None


def branch_name_from_ref(ref: str) -> str | None:
    return ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else None


def _protected_by_name(branch: str) -> bool:
    return any(fnmatchcase(branch, pattern) for pattern in PROTECTED_BRANCH_PATTERNS)


def classify(
    record: CacheRecord,
    *,
    pr_state: dict[int, dict] | None,
    branch_state: dict[str, dict] | None,
    now: datetime,
    policy: CachePolicy,
) -> Decision:
    """pr_state[n] = {"state": "open"|"closed", "closed_at": datetime|None}
    branch_state[name] = {"exists": bool, "protected": bool} (অনুপস্থিত = অজানা)।"""
    category = ref_category(record.ref)
    if category == "pr":
        number = pr_number_from_ref(record.ref)
        if number is None or not pr_state or number not in pr_state:
            return Decision(record.cache_id, "skip", "pr_state_unknown", category, record)
        state = pr_state[number]
        if state.get("state") == "open":
            return Decision(record.cache_id, "protected", "active_pr", category, record)
        closed_at = state.get("closed_at")
        if not isinstance(closed_at, datetime):
            return Decision(record.cache_id, "skip", "pr_closed_at_missing", category, record)
        if now - closed_at < timedelta(hours=policy.closed_pr_grace_hours):
            return Decision(record.cache_id, "protected", "pr_closed_within_grace", category, record)
        return Decision(record.cache_id, "eligible", "closed_pr_expired", category, record)

    if category == "branch":
        name = branch_name_from_ref(record.ref)
        if name is None or _protected_by_name(name):
            return Decision(record.cache_id, "protected", "protected_branch_name", category, record)
        if not branch_state or name not in branch_state:
            return Decision(record.cache_id, "skip", "branch_state_unknown", category, record)
        state = branch_state[name]
        if state.get("protected"):
            return Decision(record.cache_id, "protected", "protected_branch_api", category, record)
        if not state.get("exists"):
            if now - record.last_access >= timedelta(hours=policy.closed_pr_grace_hours):
                return Decision(record.cache_id, "eligible", "deleted_branch_expired", category, record)
            return Decision(record.cache_id, "protected", "deleted_branch_within_grace", category, record)
        if now - record.last_access >= timedelta(days=policy.branch_inactive_days):
            return Decision(record.cache_id, "eligible", "inactive_branch_cache", category, record)
        return Decision(record.cache_id, "skip", "branch_recently_active", category, record)

    return Decision(record.cache_id, "skip", "other_ref_type", category, record)


def select_plan(
    decisions: list[Decision],
    *,
    usage_bytes: int,
    policy: CachePolicy,
) -> dict:
    """usage ≤ সীমা → report-only। নাহলে নিরাপদ প্রার্থীদের অগ্রাধিকার-ক্রমে বাছাই
    করে stop-at-target; লক্ষ্য পূর্ণ না হলে `insufficient_safe_capacity`।"""
    eligible = [d for d in decisions if d.decision == "eligible"]
    # নির্দিষ্ট অগ্রাধিকার: বড় আগে → পুরনো আগে → আইডি (deterministic)।
    eligible.sort(key=lambda d: (-d.record.size_bytes, d.record.last_access.timestamp(), d.record.cache_id))

    if usage_bytes <= policy.report_limit_bytes:
        return {
            "mode": "report-only",
            "usage_bytes": usage_bytes,
            "report_limit_bytes": policy.report_limit_bytes,
            "candidates": [],
            "planned_reclaim_bytes": 0,
            "insufficient_safe_capacity": False,
        }

    need_bytes = max(0, usage_bytes - policy.reclaim_target_bytes)
    candidates: list[Decision] = []
    planned = 0
    for d in eligible:
        if planned >= need_bytes:
            break
        candidates.append(d)
        planned += d.record.size_bytes
    return {
        "mode": "cleanup",
        "usage_bytes": usage_bytes,
        "report_limit_bytes": policy.report_limit_bytes,
        "reclaim_target_bytes": policy.reclaim_target_bytes,
        "need_bytes": need_bytes,
        "candidates": candidates,
        "planned_reclaim_bytes": planned,
        "insufficient_safe_capacity": planned < need_bytes,
    }
