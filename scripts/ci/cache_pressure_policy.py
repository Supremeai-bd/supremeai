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

import json
import urllib.error
import urllib.parse
import urllib.request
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


def _fetch_state(
    http_json: Any,
    repo: str,
    policy: CachePolicy,
) -> dict[str, Any]:
    """usage + সব cache পেজ + PR/branch অবস্থা সংগ্রহ (বাস্তবিক উৎস)।

    অনুপস্থিত/অস্পষ্ট অবস্থা সংগ্রহে বাদ থাকবে — classify পরে সেগুলো skip করবে।
    """
    usage_status, usage = http_json("/actions/cache/usage")
    usage_bytes = int(usage.get("total_active_size_in_bytes") or 0) if usage_status == 200 else -1
    raw_caches = paginate_caches(lambda page: http_json(f"/actions/caches?per_page=100&page={page}")[1])
    records = [r for r in (parse_cache_record(c) for c in raw_caches) if r is not None]

    pr_state: dict[int, dict] = {}
    for state_query in ("open", "closed"):
        st, data = http_json(f"/pulls?state={state_query}&per_page=100")
        if st != 200 or not isinstance(data, list):
            pr_state = {}
            break
        for pr in data:
            if not isinstance(pr, dict) or not isinstance(pr.get("number"), int):
                continue
            closed_at = None
            if pr.get("closed_at"):
                try:
                    closed_at = datetime.fromisoformat(str(pr["closed_at"]).replace("Z", "+00:00")).astimezone(timezone.utc)
                except ValueError:
                    closed_at = None
            pr_state[pr["number"]] = {"state": pr.get("state") or state_query, "closed_at": closed_at}

    needed_branches = {b for r in records if (b := branch_name_from_ref(r.ref)) is not None}
    branch_state: dict[str, dict] = {}
    for name in sorted(needed_branches):
        st, data = http_json(f"/branches/{urllib.parse.quote(name, safe='')}")
        if st == 200 and isinstance(data, dict):
            branch_state[name] = {"exists": True, "protected": bool(data.get("protected"))}
        elif st == 404:
            branch_state[name] = {"exists": False, "protected": False}
        # অন্য কোনো status = অজানা — branch_state-এ রাখব না → classify skip করবে
    return {
        "usage_bytes": usage_bytes,
        "records": records,
        "pr_state": pr_state,
        "branch_state": branch_state,
    }


def _finalize_cleanup(
    plan: dict[str, Any],
    decisions: list,
    usage_bytes: int,
    policy: CachePolicy,
    dry_run: bool,
    http_json: Any,
) -> dict[str, Any]:
    """রিপোর্ট গঠন + (apply হলে) re-check সহ DELETE লুপ; ড্রাই-রানে কিছুই মুছে না।

    (B2: "Reclaimed bytes কেবল সফল DELETE-এর পরে গণনা" — ড্রাই-রানে
    deleted/reclaimed = 0, planned_* আলাদা ক্ষেত্রে থাকে।)
    """
    report: dict[str, Any] = {
        "status": "ok",
        "mode": plan["mode"],
        "total_caches_inspected": len({d.record.cache_id for d in decisions}),
        "usage_bytes": usage_bytes,
        "report_limit_bytes": policy.report_limit_bytes,
        "dry_run": dry_run,
        "candidates": [
            {
                "id": d.record.cache_id,
                "key": d.record.key,
                "ref": d.record.ref,
                "category": d.category,
                "reason": d.reason,
                "size_bytes": d.record.size_bytes,
                "last_accessed_at": d.record.last_access.isoformat(),
            }
            for d in plan["candidates"]
        ],
        "skipped": [
            {"id": d.record.cache_id, "reason": d.reason}
            for d in decisions
            if d.decision != "eligible"
        ],
        "deleted_count": 0,
        "reclaimed_bytes": 0,
        "insufficient_safe_capacity": plan["insufficient_safe_capacity"],
        "race_note": "delete-এর আগে re-check হয়; তবু API-তে atomic conditional delete নেই — সংকীর্ণ race সীমাবদ্ধতা স্বীকৃত",
    }
    if plan["mode"] == "report-only":
        report["reason"] = "usage ≤ report limit — শুধু রিপোর্ট"
        return report

    report["planned_delete_count"] = len(plan["candidates"])
    report["planned_reclaim_bytes"] = sum(d.record.size_bytes for d in plan["candidates"])
    if dry_run:
        return report

    fresh = [r for r in (parse_cache_record(c) for c in paginate_caches(
        lambda page: http_json(f"/actions/caches?per_page=100&page={page}")[1])) if r is not None]
    rechecked = {r.cache_id: (r.ref, r.last_access.isoformat()) for r in fresh}

    need_bytes = plan.get("need_bytes", 0)
    for d in plan["candidates"]:
        if need_bytes > 0 and report["reclaimed_bytes"] >= need_bytes:
            break  # stop-at-target
        prior = rechecked.get(d.record.cache_id)
        if prior != (d.record.ref, d.record.last_access.isoformat()):
            report["skipped"].append({"id": d.record.cache_id, "reason": "recheck_failed"})
            continue
        st, _ = http_json(f"/actions/caches/{d.record.cache_id}", method="DELETE")
        if st in (200, 204):
            report["deleted_count"] += 1
            report["reclaimed_bytes"] += d.record.size_bytes
        else:
            report["skipped"].append({"id": d.record.cache_id, "reason": f"delete_http_{st}"})
    return report


def cleanup_caches(
    repo: str,
    token: str,
    max_age_days: int = 7,
    dry_run: bool = True,
    policy: CachePolicy | None = None,
    http_json: Any = None,
) -> dict[str, Any]:
    """Storage-aware cache pressure cleanup (roadmap Plan B) — একমাত্র cleaner।

    পুরনো আচরণ (এক পেজ + বয়স-ভিত্তিক) বাদ: এখন pagination + usage-threshold
    (≤৮ GiB রিপোর্ট, >৮ GiB নিরাপদ প্রার্থী থেকে ~৭ GiB লক্ষ্য), closed-PR/
    deleted/inactive-branch নীতি, protected/main/active-PR সুরক্ষা, প্রার্থী-ক্রম
    নির্দিষ্ট (বড়+পুরনো আগে), delete-এর আগে re-check, এবং **ড্রাই-রান ডিফল্ট**
    (মুছতে হলে `--apply-cache-cleanup`)। নীতি-সিদ্ধান্ত একই মডিউলের উপরের
    pure helper থেকে; এখানে API orchestration। ত্রুটি/অস্পষ্ট অবস্থা = skip+report।
    """
    if not token or not repo:
        return {
            "status": "skipped",
            "reason": "GH_TOKEN or GH_REPO not provided",
            "deleted_count": 0,
            "reclaimed_bytes": 0,
        }

    policy = policy or CachePolicy(branch_inactive_days=max(1, max_age_days))
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "SupremeAI-Nightly-Hygiene",
    }

    def _api(path: str, method: str = "GET") -> tuple[int, Any]:
        url = f"https://api.github.com/repos/{repo}{path}"
        req = urllib.request.Request(url, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:  # nosec B310 - urlopen with env/config-owned https URL from repo SSOT (fixed scheme)
                body = resp.read().decode("utf-8") or "{}"
                return resp.status, (json.loads(body) if body.strip() else {})
        except urllib.error.HTTPError as exc:
            return exc.code, {}
        except Exception:  # noqa: BLE001 — fail-safe: অজানা অবস্থায় কিছুই মুছবে না
            return -1, {}

    http_json = http_json or _api
    state = _fetch_state(http_json, repo, policy)
    now = datetime.now(timezone.utc)
    decisions = [
        classify(r, pr_state=state["pr_state"], branch_state=state["branch_state"], now=now, policy=policy)
        for r in state["records"]
    ]
    plan = select_plan(decisions, usage_bytes=state["usage_bytes"], policy=policy)
    return _finalize_cleanup(plan, decisions, state["usage_bytes"], policy, dry_run, http_json)
