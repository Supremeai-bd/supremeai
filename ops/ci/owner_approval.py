#!/usr/bin/env python3
"""Owner-approval lane: out-of-queue hold, single bundle PR, release on owner Approve (#1420).

বাংলা মন্তব্য — পুরো প্রবাহ:
  0. `precheck` (PR আসামাত্র, মালিকের নিয়ম ২০২৬-১২-১২ / #2220): একই admin SSOT — admin লাগলে আর
     Approve না থাকলে শুরুতেই hold (শুধু সস্তা যাচাই: admin? merge conflict?), তারপর 🤖 AI review;
     heavy CI নয়। Approve-এর পর queue-তে ফিরে Rank-1 হলে একবারই full CI। নতুন commit = নতুন hold-মন্তব্য।
  1. trusted-base guard OWNER_REVIEW দিলে `hold`: PR-এ `hold:owner-review`
     লেবেল (queue:needs-fix-এর মতো queue-এর বাইরে, rank নেই — বাকি queue চলে),
     কেন admin লাগবে তার তালিকা একটি মন্তব্যে, তারপর `bundle`।
  2. `bundle`: একাধিক অপেক্ষমাণ admin PR থাকলে সবচেয়ে পুরনোটায় বাকিগুলো fold
     (pr_queue_consolidation.fold_branch) → একটিই PR, একবার Approve।
  3. org owner PR-এর "Approve" বাটন চাপলে pr-queue-controller.yml → `approved`:
     approver allowlist-এ আছে কি না দেখে লেবেল সরায়; rerun নিজে নয় — Rank-1 waker: PR আসল Rank-1
     হলেই update (base পুরোনো) বা শুধু landing (base বর্তমান), নইলে Rank 1-এর অপেক্ষা।
     merge-এর চূড়ান্ত কর্তৃপক্ষ তবুও trusted-base guard (owner_approval যাচাই)।
এই স্ক্রিপ্ট কখনো merge করে না।
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import sys
from pathlib import Path

# বাংলা (#2049): retired `queue:needs-fix` আর ক্যানন `hold:needs-fix` — SSOT থেকে একই অক্ষ।
sys.path.insert(0, str(Path(__file__).resolve().parent))
from label_github_io import canonical_labels as _canonical_labels, name_variants as _name_variants  # noqa: E402
from typing import Any, Callable
from urllib.parse import quote

import tiny_brain_pr_guard as guard

try:  # বাংলা (fix(ci) #3166): AI low-value hold-এর মালিকানা-মার্কার যাচাই precheck-এই করে।
    from . import ai_value_hold as value_hold
except ImportError:
    import ai_value_hold as value_hold  # type: ignore[no-redef]

if __package__:
    from .gh_transport import GitHubAPIError, owner_api as gh
else:
    # বাংলা: standalone execution-এ অন্য PYTHONPATH নয়, নিজের checkout-এর sibling।
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        from gh_transport import GitHubAPIError, owner_api as gh
    finally:
        sys.path.pop(0)

NEEDS_OWNER_REVIEW = "hold:owner-review"
CONSOLIDATED = "queue:consolidated"
HOLD_MARKER = "<!-- owner-approval-hold -->"
HOLD_HEAD_PREFIX = "<!-- owner-approval-hold-head:"
CONFLICT_MARKER = "<!-- owner-bundle-conflict -->"
PROVENANCE_MARKER = "<!-- owner-approval-provenance -->"
# বাংলা: এগুলো থাকলে bundle-এ নেওয়া হয় না (নিজস্ব সমস্যা আগে মিটুক)।
SKIP_LABELS = set(_canonical_labels(
    "queue:needs-fix", "hold:ci-failed", "hold:needs-fix", "queue:blocked",
    "hold:fold-conflict", "queue:no-consolidate",
))
LANDING_JOB = "PR Landing Decision"
OWNER_HOLD_JOB = "Owner Review Hold (out of queue)"
CI_FAILED = "hold:ci-failed"
MAX_FOLDS = 5

Gh = Callable[..., Any]


def _labels(pr: dict) -> set[str]:
    """PR-এর লেবেল — ফিল্ডে থাকা প্রতিটি নাম হুবহু।

    বাংলা: এখানে canonicalize করি **না**, ইচ্ছাকৃত। যে প্রশ্নগুলো এই সেট দিয়ে
    জিজ্ঞেস করা হয় ("hold আছে কি?"), তার উত্তর দিতে হবে ফিল্ডের সত্য দিয়ে —
    নাম বদলে দিলে "না" বলে বসত, যদিও লেবেলটা PR-এ আছে।
    """
    return {str(item.get("name")) for item in pr.get("labels") or [] if isinstance(item, dict)}


def _has(pr: dict, label: str) -> bool:
    """বাংলা: **যেকোনো** নামে থাকলেই সত্য — ক্যানন হোক বা retired ভাইব্রেট।"""
    return bool(_labels(pr) & set(_name_variants(label)))


def _upsert_comment(repo: str, number: int, marker: str, body: str, api: Gh) -> None:
    comments = api(f"repos/{repo}/issues/{number}/comments?per_page=100") or []
    mine = [c for c in comments if marker in str(c.get("body") or "")]
    if mine:
        api("-X", "PATCH", f"repos/{repo}/issues/comments/{mine[-1]['id']}", payload={"body": body})
    else:
        api("-X", "POST", f"repos/{repo}/issues/{number}/comments", payload={"body": body})


def hold_comment(reasons: list[str], approvers: set[str], *, early: bool = False, head_sha: str = "",
                 conflict: bool = False) -> str:
    lines = "\n".join(f"- `{reason}`" for reason in reasons) or "- (advisor hold — বিস্তারিত run summary-তে)"
    names = ", ".join(f"@{name}" for name in sorted(approvers)) or "(config/owner_approvers.json খালি)"
    # বাংলা: early = PR আসামাত্র (full CI-র আগে) hold; Approve-এর পর queue-তে ফিরে Rank-1 হলে একবার full CI।
    status = ("Full CI এখনো চালানো হয়নি — 🤖 **AI PR Review** কমেন্টটি পড়ে Approve অথবা Close; Approve-এর পর "
              "Rank-1 হলে একবারই full CI চলবে, সবুজ হলে merge।"
              + ("\n\n⚠️ main-এর সাথে **merge conflict** আছে — author মেটালে তবেই merge হবে।" if conflict else "")
              if early else "CI সবুজ। 🤖 **AI PR Review** কমেন্টটি (এই PR-এ) পড়ে সিদ্ধান্ত নিন — Approve অথবা Close।")
    head = f"{HOLD_HEAD_PREFIX}{head_sha} -->\n" if head_sha else ""
    return (f"{HOLD_MARKER}\n{head}### 🔐 Admin approval দরকার — PR queue-এর বাইরে রাখা হলো\n\n"
            f"{status} এই পরিবর্তনগুলো admin-critical (#1420 নীতি):\n{lines}\n\n"
            f"**করণীয়:** নিচের যেকোনো org owner PR-এর **Files changed → Review changes → Approve** চাপুন: {names}\n"
            "Approve-এর পর PR নিজে থেকেই queue-তে ফিরে merge হবে। অনুমোদিত admin-sensitive পরিবর্তন একই থাকলে আবার Approve লাগবে না; নতুন sensitive পরিবর্তনে লাগবে।\n"
            "এর মধ্যে বাকি queue থেমে থাকে না।")


def _delete_label(api: Gh, repo: str, number: int, label: str) -> None:
    """PR থেকে লেবেল মোছা — **তার সব নামসহ**, 404 উপেক্ষা করে, আসল এরর আবার তোলে।

    বাংলা: শুধু ক্যানন নাম মোছা যথেষ্ট নয়। ফিল্ডে যদি পুরনো নাম
    (`queue:needs-owner-review`) বসে থাকে, তবে নতুন commit-এ hold সরানোর পরও সেটা
    থেকে যায় — আর landing guard তখনো "hold আছে" দেখে, বা আরও খারাপ: লেবেল-তালিকা
    থেকে পরের বার কেউ আবার পুরনো নামটাই বেছে নেয় (#2049)। তাই একই অর্থের প্রতিটি
    নাম একসাথে সাফ করি।
    """
    for variant in _name_variants(label):
        try:
            api("-X", "DELETE", f"repos/{repo}/issues/{number}/labels/{quote(variant, safe='')}")
        except GitHubAPIError as exc:
            if "status=404" not in str(exc):
                raise


def hold(repo: str, number: int, reasons: list[str], *, api: Gh = gh, folder: Callable[..., str] | None = None,
         early: bool = False, do_bundle: bool = True, conflict: bool = False) -> dict:
    pr = api(f"repos/{repo}/pulls/{number}")
    if pr.get("state") != "open":
        return {"held": False, "reason": "pr_not_open"}
    approver = _current_approver(repo, number, pr, api)
    if approver:
        # বাংলা (মালিকের নিয়ম, ২০২৬-১২-১০): landing-এর পরে কিন্তু hold-এর আগে Approve এসে গেলে আবার hold নয় —
        # একই/অনুমোদিত admin-sensitive পরিবর্তনে approval বহাল। run শেষে completion-wake শুধু landing আবার
        # চালায় (approval এবার পড়ে AUTO_MERGE); নতুন sensitive পরিবর্তন থাকলে guard approver দেয় না → hold।
        print(f"::notice::#{number} already approved by {approver} — no owner hold; landing re-runs at Rank 1.")
        return {"held": False, "reason": "already_approved", "approved_by": approver}
    # বাংলা (#996): owner-hold আগে লিখি; publication failure কখনো অদৃশ্য held-success নয়।
    # API writes required; rank cleanup ব্যর্থ হলেও hold-label থাকায় queue fail-closed থাকে।
    if not _has(pr, NEEDS_OWNER_REVIEW):
        api("-X", "POST", f"repos/{repo}/issues/{number}/labels", payload={"labels": [NEEDS_OWNER_REVIEW]})
    for label in _labels(pr):
        if label.startswith("queue:rank-"):
            _delete_label(api, repo, number, label)
    allowed, _ = guard.load_owner_approvers()
    # বাংলা: PR author নিজের PR Approve করতে পারে না — তাকে "করণীয়" তালিকায় রাখা বিভ্রান্তিকর।
    author = str((pr.get("user") or {}).get("login") or "").lower()
    head_sha = str((pr.get("head") or {}).get("sha") or "")
    _upsert_comment(repo, number, HOLD_MARKER,
                    hold_comment(reasons, allowed - {author}, early=early, head_sha=head_sha, conflict=conflict), api)
    return {"held": True, "bundle": bundle(repo, api=api, folder=folder) if do_bundle else None}


def _current_approver(repo: str, number: int, pr: dict, api: Gh) -> str | None:
    """বাংলা: বর্তমান head-এ trusted guard-এর verified owner approval (provenance-সহ) — না পেলে/প্রমাণ
    অনুপলব্ধ হলে None (fail-closed: তখন hold-ই হয়)।"""
    try:
        head_sha, base_sha = pr["head"]["sha"], pr["base"]["sha"]
        files = guard._changed_files(f"repos/{repo}/pulls/{number}", pr.get("changed_files"), api)
        return guard.owner_approval(pr, files, repo=repo, head_sha=head_sha, base_sha=base_sha, api=api) or None
    except Exception as exc:  # noqa: BLE001 - any evidence failure means "not approved", never a bypass
        print(f"::notice::approval evidence unavailable for #{number} ({type(exc).__name__}); holding.")
        return None


def held_for_head(repo: str, number: int, head_sha: str, api: Gh) -> bool:
    """বাংলা: সর্বশেষ hold-মন্তব্য কি ঠিক এই head-এর জন্য? হ্যাঁ = owner-এর অপেক্ষা, আবার লেখা নয়
    (একই head-এ rerun-এ মন্তব্য/লেবেল churn নয়)। পুরনো/marker-হীন মন্তব্য = না।"""
    comments = api(f"repos/{repo}/issues/{number}/comments?per_page=100") or []
    holds = [str(c.get("body") or "") for c in comments if HOLD_MARKER in str(c.get("body") or "")]
    return bool(head_sha) and bool(holds) and f"{HOLD_HEAD_PREFIX}{head_sha} -->" in holds[-1]


def precheck(repo: str, number: int, *, api: Gh = gh) -> dict:
    """বাংলা: PR আসামাত্র (full CI-র আগে) admin লাগবে কি না — শুধু GitHub API-র diff, PR code চলে না।

    landing guard-এর একই SSOT (`guard.admin_reasons` + unverified bridge)। admin লাগলে আর Approve না থাকলে
    → early hold (queue-এর বাইরে, heavy CI নয়; workflow শুধু 🤖 AI review চালায়)। admin না লাগলে পুরনো hold
    সরে। চূড়ান্ত কর্তৃপক্ষ landing-এর trusted guard; evidence/write failure fail-closed।
    """
    pr = api(f"repos/{repo}/pulls/{number}")
    if pr.get("state") != "open":
        return {"admin": False, "held": False, "reason": "pr_not_open"}
    head_sha, base_sha = pr["head"]["sha"], pr["base"]["sha"]
    files = guard._changed_files(f"repos/{repo}/pulls/{number}", pr.get("changed_files"), api)
    reasons = guard.admin_reasons(files, repo=repo, head_sha=head_sha, api=api)
    # বাংলা (#2487): PR checkout শুধু warning দিতে পারে; trusted precheck-ই বাজেট overage-কে hold করবে।
    reasons += guard.budget_reasons(files, repo=repo, head_sha=head_sha, api=api)
    if guard.is_unverified_bridge_pr(pr):
        reasons.append("bridge_submitter_unverified")
    # বাংলা (fix(ci) #3166, future-work #4): AI low-value hold = **Admin-Approval Hold** — precheck-ই
    # এটাকে held হিসেবে ধরে ভারী lane আটকায় (owner-hold-এর মতোই, runtime-সাশ্রয়); verified
    # owner Approve থাকলে লেবেল ছেড়ে দেয় (ci-pr-এর approval-release ধাপ approve-এ আগেই ছাড়ে)।
    if value_hold.MARKER_LABEL in _labels(pr):
        try:
            ai_approver = guard.owner_approval(pr, files, repo=repo, head_sha=head_sha,
                                               base_sha=base_sha, api=api) or None
        except Exception:  # noqa: BLE001 - evidence ব্যর্থ = not approved (fail-closed hold)
            ai_approver = None
        if ai_approver:
            _drop_ai_value_hold(repo, number, pr, api)
        else:
            return {"admin": True, "held": True, "reason": "ai_low_value_hold",
                    "reasons": ["AI low-value hold (ai:low-value) — org owner Approve/Close-এর অপেক্ষায়"]}
    if not reasons:
        if _has(pr, NEEDS_OWNER_REVIEW):
            _delete_label(api, repo, number, NEEDS_OWNER_REVIEW)
        return {"admin": False, "held": False}
    approver = guard.owner_approval(pr, files, repo=repo, head_sha=head_sha, base_sha=base_sha, api=api)
    if approver:
        current = api(f"repos/{repo}/pulls/{number}")
        if ((current.get("head") or {}).get("sha") != head_sha
                or (current.get("base") or {}).get("sha") != base_sha or current.get("state") != "open"):
            raise RuntimeError("approval_candidate_changed")
        # বাংলা: একই-PR পুরোনো verified approval হলেও stale owner label সরাতে হবে।
        if _has(pr, NEEDS_OWNER_REVIEW):
            _delete_label(api, repo, number, NEEDS_OWNER_REVIEW)
        if " via " in approver:
            # বাংলা: public বা bundle-source verified approval-এর provenance স্পষ্ট রাখি।
            _upsert_comment(repo, number, PROVENANCE_MARKER, (
                f"{PROVENANCE_MARKER}\n✅ approved by {approver}\n\n"
                "বর্তমান admin-sensitive পরিবর্তন আগের owner-অনুমোদিত source-এর সাথে মিলেছে "
                "(প্রযোজ্য diff/blob provenance যাচাই হয়েছে) — আবার Approve নয়; নতুন commit-এ পুনর্যাচাই হবে।"), api)
        return {"admin": True, "held": False, "approved_by": approver}
    has_hold_label = _has(pr, NEEDS_OWNER_REVIEW)
    auto_hold = has_hold_label and held_for_head(repo, number, head_sha, api)
    # বাংলা (owner 2026-12-21): tiny AI + LLM panel মিলে regression/security ঝুঁকি ঠিক করে —
    # safe (final MERGE, একই head) হলে admin hold ছাড়া সবুজ CI-র সাধারণ পথে যায়; risky/unavailable
    # হলেই admin manually approve করার option থাকে (নিশ্চিত fail-closed)। bridge = identity risk —
    # AIরায় দিলেও ধরে রাখা হয়। পুরনো head-এর auto-hold (stale comment) আগে নতুন head-এ refresh হয়,
    # তারপর এই একই রায় প্রযোজ্য; verdict অনুপস্থিত/পুরনো = আগের মতোই fail-closed hold।
    if (not has_hold_label or auto_hold) and not guard.is_unverified_bridge_pr(pr):
        try:
            from . import ai_merge_risk_verdict as risk_verdict
        except ImportError:
            import ai_merge_risk_verdict as risk_verdict  # type: ignore[no-redef]
        verdict = risk_verdict.pr_verdict(repo, number, head_sha=head_sha, api=api)
        if verdict.get("verdict") == "safe":
            if has_hold_label:
                _delete_label(api, repo, number, NEEDS_OWNER_REVIEW)
            return {"admin": False, "held": False, "reason": "ai_collective_safe", "ai": verdict}
    if auto_hold:
        return {"admin": True, "held": True, "reasons": reasons, "reason": "awaiting_owner_review_same_head"}
    # বাংলা (মালিকের নিয়ম ২০২৬-১২-১২, #2220 — ১২-০৭-এর নিয়ম উল্টানো): শুরুতেই hold; full CI শুধু Approve-এর পরে।
    # নতুন commit-এ লেবেল থাকে, মন্তব্য নতুন head-এ হালনাগাদ। bundle এখানে নয় (PR context-এ push PAT নেই)।
    done = hold(repo, number, reasons, api=api, early=True, do_bundle=False, conflict=pr.get("mergeable") is False)
    if not done.get("held"):  # বাংলা: hold-এর মুহূর্তে PR বন্ধ/Approve — তখন queue-র স্বাভাবিক পথ
        return {"admin": True, "held": False, "reasons": reasons, "reason": done.get("reason")}
    return {"admin": True, "held": True, "reasons": reasons, "reason": "early_hold"}


def bundle_candidates(repo: str, api: Gh) -> list[dict]:
    issues = api(f"repos/{repo}/issues?state=open&labels={NEEDS_OWNER_REVIEW}&per_page=100", check=False) or []
    candidates = []
    for issue in issues:
        if "pull_request" not in issue:
            continue
        pr = api(f"repos/{repo}/pulls/{issue['number']}", check=False)
        if not pr or pr.get("state") != "open" or pr.get("draft"):
            continue
        if str(((pr.get("head") or {}).get("repo") or {}).get("full_name") or "").lower() != repo.lower():
            continue
        if _labels(pr) & SKIP_LABELS:
            continue
        candidates.append(pr)
    return sorted(candidates, key=lambda item: int(item["number"]))


def bundle(repo: str, *, api: Gh = gh, folder: Callable[..., str] | None = None,
           checker: Callable[..., dict] | None = None, waker: Callable[[str], bool] | None = None) -> dict:
    """বাংলা: সবচেয়ে পুরনো admin PR = host; বাকিগুলো তাতে fold করে বন্ধ। conflict হলে আলাদা থাকে।"""
    report: dict[str, list[int]] = {"folded": [], "conflict": [], "error": []}
    candidates = bundle_candidates(repo, api)
    # বাংলা: policy rollout বা routine push-এর পরে আগের verified approval-ও hold মুক্ত করে।
    # বিদ্যমান main-push bundle trigger-এই bounded recovery; নতুন workflow নয়।
    waiting = []
    for pr in candidates[:MAX_FOLDS + 1]:
        number = int(pr["number"])
        try:
            verdict = (checker or precheck)(repo, number, api=api)
        except (RuntimeError, ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
            report["error"].append(number)
            continue  # বাংলা: unknown approval-এ fold/release কোনোটিই নয়।
        if verdict.get("held") is True:
            waiting.append(pr)
        elif verdict.get("held") is False:
            report.setdefault("released", []).append(number)
        else:
            report["error"].append(number)
    if report.get("released"):
        (waker or _wake_rank1)(repo)  # বাংলা: শুধু আসল Rank-1 update/rerun পাবে।
    candidates = waiting
    if len(candidates) < 2:
        return report
    if folder is None:
        from pr_queue_consolidation import fold_branch as folder  # type: ignore[no-redef]
    host, followers = candidates[0], candidates[1:MAX_FOLDS + 1]
    host_ref = host["head"]["ref"]
    short_repo = repo.split("/", 1)[-1]
    for pr in followers:
        number = int(pr["number"])
        result = folder(short_repo, host_ref, number, os.environ.get("GH_TOKEN", ""))
        if result in {"merged", "noop"}:
            labels = sorted((_labels(pr) - {NEEDS_OWNER_REVIEW}) | {CONSOLIDATED})
            labels = [label for label in labels if not label.startswith("queue:rank-")]
            # বাংলা (#2110): আগে `check=False` — লেবেল সেট করতে না পারলে (403) PR
            # বন্ধ হয়ে যেত অথচ `hold:owner-review`/rank লেবেল থেকে যেত, আর কেউ
            # জানত না। এখন ব্যর্থতা তুলি; fold-লুপের অন্য follower-রা চলবে
            # (`report["error"]`-এ ওই PR-এর নাম থাকবে), নীরব অর্ধেক-অবস্থা নয়।
            try:
                api("-X", "PUT", f"repos/{repo}/issues/{number}/labels",
                    payload={"labels": labels})
            except GitHubAPIError as exc:
                print(f"::warning::#{number} folded into #{host['number']} but its labels "
                      f"could not be set ({exc}) — owner-review hold may linger.",
                      file=sys.stderr)
                report["error"].append(number)
                continue
            api("-X", "POST", f"repos/{repo}/issues/{number}/comments", check=False, payload={
                "body": f"🔀 Admin-approval bundle: এই PR #{host['number']}-এ fold হলো — সেখানে একবার Approve-ই যথেষ্ট।"})
            api("-X", "PATCH", f"repos/{repo}/pulls/{number}", payload={"state": "closed"}, check=False)
            report["folded"].append(number)
        elif result == "conflict":
            _upsert_comment(repo, number, CONFLICT_MARKER, (
                f"{CONFLICT_MARKER}\n⚠️ Admin bundle #{host['number']}-এ fold করতে গিয়ে merge conflict — "
                "এই PR আলাদাভাবেই Approve লাগবে (বা conflict মিটিয়ে push করুন)।"), api)
            report["conflict"].append(number)
        else:
            report["error"].append(number)
    if report["folded"]:
        folded = ", ".join(f"#{n}" for n in report["folded"])
        api("-X", "POST", f"repos/{repo}/issues/{host['number']}/comments", check=False, payload={
            "body": f"🔀 Admin-approval bundle: {folded} এই PR-এ fold হয়েছে। CI আবার চলবে; আগের sensitive approval মিললে আবার Approve নয়।"})
    print(f"::notice::owner bundle host=#{host['number']} {json.dumps(report)}")
    return report


def _wake_rank1(repo: str) -> bool:
    """বাংলা: trusted main-এর Rank-1 waker — approved PR যদি এখন Rank-1 হয় তবেই update/rerun হয়;
    নইলে কিছু নয় (নিজের পালায় queue-advance / main-push auto-update জাগাবে)।"""
    script = Path(__file__).with_name("sync_pr_queue_labels.py")
    try:
        done = subprocess.run([sys.executable, str(script), "--live-queue", "--wake-waiting", "--repo", repo],  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation
                              timeout=180, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def _only_hold_publication_failed(repo: str, pr: dict, api: Gh) -> bool:
    """বাংলা: বর্তমান head-এ একমাত্র লাল check `Owner Review Hold` আর landing সবুজ — অর্থাৎ CI pass, শুধু hold
    লেখা ব্যর্থ। প্রমাণ না পেলে False (fail-closed)।"""
    sha = str((pr.get("head") or {}).get("sha") or "")
    data = api(f"repos/{repo}/commits/{sha}/check-runs?per_page=100", check=False) if sha else None
    runs = [r for r in (data or {}).get("check_runs") or [] if isinstance(r, dict)]
    failed = {r.get("name") for r in runs if r.get("conclusion") in {"failure", "timed_out", "cancelled", "action_required"}}
    landed = any(r.get("name") == LANDING_JOB and r.get("conclusion") == "success" for r in runs)
    return bool(runs) and landed and failed == {OWNER_HOLD_JOB}


def _no_wake(_repo: str) -> bool:
    """বাংলা: wake এই job-এ নয় — পরের queue-sync job (lock-এর ভেতরে) করে।"""
    return False


def approved(repo: str, number: int, reviewer: str, *, api: Gh = gh,
             waker: Callable[[str], bool] = _wake_rank1, wake: bool = True) -> dict:
    # বাংলা (approval-loss fix): `wake=False` — release job শুধু hold সরায় (per-PR group, global lock-এর বাইরে);
    # Rank-1 wake + rank-label ফেরানো আলাদা `queue-sync-after-approval` job-এ, `pr-queue-refresh` lock-এর ভেতরে।
    if not wake:
        waker = _no_wake
    allowed, never = guard.load_owner_approvers()
    pr = api(f"repos/{repo}/pulls/{number}")
    login = reviewer.lower()
    author = str((pr.get("user") or {}).get("login") or "").lower()
    if login not in allowed or login in never or login == author:
        print(f"::notice::{reviewer} is not an allowlisted org owner for this PR; approval ignored.")
        return {"released": False, "reason": "not_an_owner_approver"}
    if pr.get("state") != "open":
        return {"released": False, "reason": "no_owner_hold"}
    if not _has(pr, NEEDS_OWNER_REVIEW):
        if CI_FAILED in _labels(pr) and _only_hold_publication_failed(repo, pr, api):
            # বাংলা (#2057): hold job নিজেই ব্যর্থ (label/comment লেখা হয়নি) → sync `hold:ci-failed` দিল, আর
            # Approve কিছুই ছাড়াতে পারত না। CI-র বাকি সব সবুজ, তাই owner-এর Approve এই ব্যর্থতাকেও ছাড়ায়।
            _delete_label(api, repo, number, CI_FAILED)
            action = "queue_sync" if not wake else ("wake_rank1" if waker(repo) else "await_queue")
            api("-X", "POST", f"repos/{repo}/issues/{number}/comments", check=False, payload={
                "body": f"✅ @{reviewer} (org owner) Approve করেছেন — owner-hold publication ব্যর্থ হয়েছিল (CI বাকি সব সবুজ); "
                        f"hold:ci-failed উঠল, PR queue-তে ফিরল (`{action}`)।"})
            return {"released": True, "action": action, "reason": "hold_publication_failed"}
        if not _drop_ai_value_hold(repo, number, pr, api):
            return {"released": False, "reason": "no_owner_hold"}
        action = "queue_sync" if not wake else ("wake_rank1" if waker(repo) else "await_queue")
        api("-X", "POST", f"repos/{repo}/issues/{number}/comments", check=False, payload={
            "body": f"✅ @{reviewer} (org owner) Approve করেছেন — AI low-value hold উঠল, PR queue-তে ফিরল (`{action}`)।"})
        return {"released": True, "action": action, "reason": "ai_low_value_override"}
    _delete_label(api, repo, number, NEEDS_OWNER_REVIEW)
    _drop_ai_value_hold(repo, number, pr, api)  # বাংলা: একই Approve দুই hold-ই ছাড়ে
    # বাংলা (মালিকের নিয়ম, ২০২৬-১২-১০): CI pass করা PR approval বা rank-এর অপেক্ষায় থাকলে Rank 1 না হওয়া পর্যন্ত
    # কোনো rerun নয়। তাই এখানে সরাসরি rerun/update নয় — শুধু Rank-1 waker: এই PR এখন আসল Rank-1 হলে
    # base পুরোনো → update-branch (full CI), base বর্তমান → শুধু landing job; Rank-1 না হলে কিছুই নয়, পরে
    # `queue:rank-1` label পেলে labeled-wake (queue_landing_hold) শুধু landing চালায়।
    action = "queue_sync" if not wake else ("wake_rank1" if waker(repo) else "await_queue")
    api("-X", "POST", f"repos/{repo}/issues/{number}/comments", check=False, payload={
        "body": f"✅ @{reviewer} (org owner) Approve করেছেন — admin hold উঠল, PR queue-তে ফিরল (`{action}`)।"})
    return {"released": True, "action": action}


def _drop_ai_value_hold(repo: str, number: int, pr: dict, api: Gh) -> bool:
    """বাংলা (owner, ১২-১১): AI উপকার <৪০-এর hold — owner Approve = override (একই diff-এ AI আর দেয় না)।

    শুধু মার্কার `ai:low-value` থাকলে (= AI-র দেওয়া) `hold:needs-fix` সরে; মানুষের দেওয়া hold অক্ষত।
    """
    try:
        from . import ai_value_hold as value_hold
    except ImportError:
        import ai_value_hold as value_hold  # type: ignore[no-redef]
    if value_hold.MARKER_LABEL not in _labels(pr):
        return False
    _delete_label(api, repo, number, value_hold.MARKER_LABEL)
    _delete_label(api, repo, number, value_hold.LABEL)
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["hold", "bundle", "approved", "precheck", "reconcile"])
    parser.add_argument("--repo", default=os.getenv("GITHUB_REPOSITORY", guard.REPO))
    parser.add_argument("--pr", type=int)
    parser.add_argument("--reviewer", default=os.getenv("REVIEWER", ""))
    parser.add_argument("--no-bundle", action="store_true", help="hold only (fallback-token retry: no bundle push)")
    parser.add_argument("--no-wake", action="store_true",
                        help="approved: release only; the locked queue-sync job wakes Rank-1")
    parser.add_argument("--wake", action="store_true", help="reconcile: always run the Rank-1 waker")
    args = parser.parse_args(argv)
    if args.command == "bundle":
        print(json.dumps(bundle(args.repo)))
        return 0
    if args.command == "reconcile":
        try:  # বাংলা: আলাদা module (source-size budget); lazy import — চক্র নয়
            from .owner_approval_reconcile import reconcile
        except ImportError:
            from owner_approval_reconcile import reconcile  # type: ignore[no-redef]
        print(json.dumps(reconcile(args.repo, wake=args.wake)))
        return 0
    if not args.pr:
        parser.error("--pr is required")
    if args.command == "precheck":
        # বাংলা (#996): evidence/publication ব্যর্থ হলে held=true/exit1 — approval bypass নয়।
        code = 0
        try:
            result = precheck(args.repo, args.pr)
        except Exception as exc:
            detail = f"; {exc}" if isinstance(exc, GitHubAPIError) else ""
            print(f"::error::Admin precheck unavailable ({type(exc).__name__}){detail}; approval state not verified.")
            result = {"admin": None, "held": True, "reason": "precheck_unavailable"}
            code = 1
        out = os.getenv("GITHUB_OUTPUT")
        if out:
            with open(out, "a", encoding="utf-8") as stream:
                stream.write(f"held={'true' if result.get('held') else 'false'}\n")
        print(json.dumps(result))
        return code
    if args.command == "hold":
        try:
            reasons = json.loads(os.getenv("ADMIN_REASONS") or "[]")
        except ValueError:
            reasons = []
        if not reasons and os.getenv("HOLD_REASON") and os.getenv("HOLD_REASON") != "owner_approval_required":
            reasons = [os.environ["HOLD_REASON"]]
        try:
            result = hold(args.repo, args.pr, [str(r) for r in reasons], do_bundle=not args.no_bundle)
        except Exception as exc:  # noqa: BLE001 - surfaced as an annotation, still fail-closed (exit 1)
            # বাংলা (#2057/#2055): আগে traceback শুধু job log-এ — annotation-এ শুধু "exit code 1", কারণ অদৃশ্য।
            # এখন operation+HTTP status annotation-এ (token/response নয়); workflow fallback token-এ একবার চেষ্টা করে।
            print(f"::error::Owner hold publication failed ({type(exc).__name__}: {exc}); PR not labelled.")
            return 1
        print(json.dumps(result))
        return 0
    print(json.dumps(approved(args.repo, args.pr, args.reviewer, wake=not args.no_wake)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
