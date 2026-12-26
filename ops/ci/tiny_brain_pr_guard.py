#!/usr/bin/env python3
"""Read-only landing decision for the unified PR workflow; no model or approval API."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import time
from collections import Counter
from pathlib import Path
from typing import Any, Callable

try:
    from code_budget_landing import budget_reasons
    from gh_transport import queue_gh
except ImportError:
    from ops.ci.code_budget_landing import budget_reasons
    from ops.ci.gh_transport import queue_gh

REPO = "Supremeai-bd/supremeai"
AUTO_MERGE = "AUTO_MERGE"
BLOCKED = "BLOCKED"
OWNER_REVIEW = "OWNER_REVIEW"
# বাংলা: `hold:ci-failed` ইচ্ছাকৃতভাবে নেই — সেটা পুরোনো head-এর CI ব্যর্থতার পিছিয়ে-থাকা queue মেটাডেটা।
# CI অবস্থা এই রানের প্রমাণ থেকেই যাচাই হয় (`ci_block_reason`); লেবেলটাকে review-hold ধরলে নতুন commit-এর
# রান Guardian-এ আটকে যেত, অথচ শুধু সফল রানই লেবেলটা সরায় (#1960 recovery) — চিরস্থায়ী deadlock।
# বাংলা (#2049/#2063): hold-লেবেলের **সব** নামই hold — retired alias-ও।
# আগে এখানে `canonical_labels(...)` চালানো হতো, যেটা `queue:needs-fix`-কে তার
# উত্তরসূরি `hold:needs-fix`-এ বদলে দিত — ফলে লাইভে থাকা `queue:needs-fix`
# (অনেক পুরোনো PR-এ এখনো আছে) আর কোনো hold হিসেবে গোনা হতো না, PR চুপচাপ
# landing-eligible হয়ে যেত। alias মানে "একই অর্থ", "অর্থহীন" নয়: হয় দুটো নামই
# পড়ো, নয়তো কিছুই canonicalize কোরো না।
try:
    from label_github_io import canonical_labels as _canonical_labels, retired_labels as _retired_labels
    # বাংলা: নতুন + retired নাম **দুটোই** একই সেটে — ক্যানন রূপ যোগ, মূল নাম বাদ নয়।
    # `retired_labels("queue")` SSOT থেকে আসে, তাই ভবিষ্যতে আরও নাম অবসর হলে
    # সেটাও স্বয়ংক্রিয়ভাবে পড়া হবে (তালিকা এখানে হাতে লেখা নেই)।
    HOLD_LABELS = (
        {"hold:needs-fix", "queue:needs-fix", "queue:blocked"}
        | set(_canonical_labels("hold:needs-fix", "queue:needs-fix", "queue:blocked"))
        | set(_retired_labels("queue"))
    )
except ImportError:  # pragma: no cover - trusted-base-guard-এর পুরনো কপিতে এই মডিউল থাকবে না
    HOLD_LABELS = {"hold:needs-fix", "queue:needs-fix", "queue:blocked"}

RESOLVE = "resolve-execution-tier"
LOCAL = "render-heavy-gate"
RENDER = "render-heavy-gate-render-ci"
FALLBACK = "render-heavy-gate-fallback"
HEAVY_JOBS = {
    "local-self-hosted": LOCAL,
    "render-ci-runner": RENDER,
    "github-ubuntu-render-backend": FALLBACK,
    "github-ubuntu-emergency": "render-heavy-gate-emergency",
}

# বাংলা মন্তব্য (#1420): admin approval শুধু চারটি সত্যিকারের ঝুঁকিতে —
#   gate    : landing/approval-এর কর্তৃপক্ষ নিজেই (guard, approver তালিকা, merge gate)
#   secret  : credential / auth / tenant isolation
#   data    : production ডেটার schema migration
#   deploy  : production deploy / rollback / backup কনফিগ
# workflow ফাইল path দেখে নয়, diff-এর বিষয়বস্তু দেখে (workflow_signals)।
# বাকি সব — docs, tests, scripts/ci, provider core, mcp-control-plane —
# সব required CI সবুজ হলে স্বয়ংক্রিয়ভাবে merge হয়।
GATE_PATHS = {
    ".github/codeowners",
    ".github/workflows/pr-queue-controller.yml",
    ".github/workflows/pr-queue-events.yml",  # বাংলা: labeled-wake/base-retarget relay (controller থেকে আলাদা)।
    ".github/actions/sync-pr-queue/action.yml",  # বাংলা: privileged queue mutation-এর shared execution।
    "config/owner_approvers.json",
    # বাংলা: trusted CI-র package initializer/bootstrap বদলালেও import-কোড বদলায়।
    "ops/__init__.py",
    "ops/ci/_repo_bootstrap.py",
    "ops/ci/ai_auto_approver.py",
    # বাংলা (P4): landing-এর code budget রায় (admin hold) — নীতি/মাপার কোড বদলানোও gate authority।
    "ops/ci/code_budget_landing.py",
    "ops/ci/code_budget_policy.py",
    "ops/ci/code_diff_scope.py",
    "ops/ci/landing_decision_compose.py",
    "ops/ci/gh_transport.py",  # বাংলা: owner/landing ঘাঁটির transport-ও gate authority।
    "ops/ci/merge_gate.py",
    "ops/ci/owner_approval.py",
    "ops/ci/production_release_gate.py",
    "ops/ci/security_gate.py",
    "ops/ci/tiny_brain_pr_guard.py",
}
# বাংলা: নিয়ম-তালিকা ফাইল — নতুন নিয়ম/টেস্ট যোগ রুটিন; কিছু মুছলে (দুর্বল করলে) তবেই admin।
GATE_LIST_PATHS = {".github/constitution/rules.yml", "config/ci/pr-battery.args"}
SECRET_PATHS = {
    "apps/core/api/dependencies.py",
    "apps/core/api/routes/admin_auth.py",
    "apps/core/api/routes/api_keys.py",
    "apps/core/api/routes/auth.py",
    "apps/core/api/routes/keys.py",
    "apps/core/api/routes/tenant_admin.py",
    "apps/core/middleware/cors_policy.py",
    "apps/core/middleware/security.py",
    "apps/gateway/service/admin_auth.py",
    "apps/gateway/service/auth_identity.py",
    "apps/gateway/service/keygen.py",
    "apps/gateway/service/passkey_auth.py",
    "infrastructure/mcp-control-plane/src/guardian/policy.ts",
    # বাংলা মন্তব্য: Tower-এর session authentication সিদ্ধান্ত — fail-open হলে
    # anonymous caller admin পায়, তাই মানুষের রিভিউ বাধ্যতামূলক।
    "infrastructure/mcp-control-plane/src/http_server.ts",
    "infrastructure/mcp-control-plane/src/lib/session_principal.ts",
    "ops/ci/infisical_loader.py",
    "ops/runtime/infisical_bootstrap.py",
}
SECRET_PREFIXES = (
    "apps/core/security/",
    # বাংলা মন্তব্য: http_server.ts-এর route বডি (/clients, /tenants, /approve, /autonomy/kill …)
    # src/http/-এ সরেছে — সরানো code যেন SECRET_PATHS-এর মানুষের রিভিউ হারিয়ে না ফেলে।
    "infrastructure/mcp-control-plane/src/http/",
    "infrastructure/mcp-control-plane/src/policy/",
    "infrastructure/mcp-control-plane/src/tenancy/",
)
DATA_PREFIXES = (
    "apps/core/alembic_migrations/",
    "apps/core/database/migrations/",
    "apps/core/database/supabase/",
    "apps/core/scripts/migrations/",
    "infrastructure/supabase/",
    "migrations/",
    "liquibase/",
)
DEPLOY_PATHS = {
    ".github/workflows/db-backup.yml",
    ".github/workflows/deploy-rollback.yml",
    "config/service_registry.yaml",
    "apps/core/config/service_topology.yaml",
    "render.yaml",
    "ops/ci/plan_render_deploys.py",
    "ops/ci/render_canary.py",
    "ops/ci/render_deploy_attestation.py",
    "ops/ci/render_trigger_deploy.py",
    "ops/lib/render_client.py",
}
DEPLOY_PREFIXES = ("ops/deploy/", "scripts/ops/deploy/")

# বাংলা মন্তব্য (মালিকের নিয়ম, ২০২৬-১২-০৩ — "hack-এর কাজে লাগতে পারে এমন সব পরিবর্তনে admin 10000%"):
#   agent : (১) agent-এর নিয়ম/নির্দেশনা (AGENTS.md, .agents/, agent config ও prompt),
#           (২) pre-commit / pre-push hook ও hook যা যা চালায় — এগুলো প্রতিটি dev মেশিনে কোড চালায়,
#           (৩) Tower-এর tool, tool registry, tool access ও action executor,
#           (৪) agent-এর permission / tool allowlist / MCP server তালিকা।
# এগুলো দিয়েই gate/নিয়ম চুপচাপ দুর্বল করা যায়, তাই content নয় — path দেখেই সবসময় admin।
AGENT_PATHS = {
    ".github/copilot-instructions.md",
    ".gitleaks.toml",
    ".pre-commit-config.yaml",
    "apps/core/agent_tool_policy.py",
    "apps/core/mcp_runtime/mcp_allowlist.py",
    "apps/core/plugins/permission_manager.py",
    "apps/core/tools/headless_agent_registry.py",
    "apps/gateway/services/rbac.py",
    "infrastructure/mcp-control-plane/src/actions/executor.ts",
    "infrastructure/mcp-control-plane/src/dynamic/tool.registry.ts",
    "infrastructure/mcp-control-plane/src/lib/session_admission.ts",
    "infrastructure/mcp-control-plane/src/lib/webhook_signature.ts",
    "infrastructure/mcp-control-plane/src/registry/capability.registry.ts",
    "mcp.json",
    "ops/ci/generate_agents_md.py",  # বাংলা: AGENTS.md-এর generator — নিয়মের লেখা এটাই বানায়
    "ops/ci/run_all_guards.py",
    "ops/ops/activate_githooks.py",
}
AGENT_PREFIXES = (
    ".agents/", ".claude/", ".codex/", ".cursor/", ".gemini/", ".githooks/", ".kilo/", ".kiro/", ".windsurf/",
    ".github/agents/", ".github/instructions/", ".github/prompts/",
    # বাংলা: agent constitution — rules.yml (AGENTS.md-এর SSOT), exceptions.yml, ও নিয়ম-প্রয়োগের engine।
    ".github/constitution/", ".github/scripts/constitution/",
    "infrastructure/mcp-control-plane/src/tools/",
    "ops/git/",
)
# বাংলা: যেকোনো ফোল্ডারের agent-নির্দেশনা ফাইল (core/AGENTS.md, vscode/AGENTS.md …)।
AGENT_RULE_FILENAMES = {"agents.md", "claude.md", "gemini.md", ".cursorrules", ".windsurfrules", ".clinerules"}
# বাংলা: hook যে স্ক্রিপ্টগুলো চালায় — তালিকা trusted base-এর hook/roster ফাইল থেকেই পড়া হয় (PR নিজে বদলাতে পারে না)।
HOOK_SOURCE_FILES = (
    ".githooks/pre-push", "ops/git/pre-push", ".pre-commit-config.yaml",
    "ops/ci/run_all_guards.py",
)
_HOOK_SCRIPT = re.compile(r"(?<![\w./-])((?:\.github/)?(?:scripts|ops|core|apps/core|gateway|apps/gateway|tools)/[A-Za-z0-9_./-]+\.(?:py|sh|mjs|js|ts))\b")
_HOOK_SURFACE: frozenset[str] | None = None


def hook_surface(root: Path | None = None) -> frozenset[str]:
    """বাংলা: pre-commit/pre-push যা চালায় (guard roster সহ) — trusted checkout থেকে, cache করা।"""
    global _HOOK_SURFACE
    if _HOOK_SURFACE is not None and root is None:
        return _HOOK_SURFACE
    base = root or Path(__file__).resolve().parents[2]
    found: set[str] = set()
    for rel in HOOK_SOURCE_FILES:
        try:
            text = (base / rel).read_text(encoding="utf-8")
        except OSError:
            continue
        for line in text.splitlines():
            if not line.lstrip().startswith("#"):  # বাংলা: মন্তব্যে নাম থাকলে চলে না — গোনা নয়
                found.update(m.lower() for m in _HOOK_SCRIPT.findall(line))
    result = frozenset(found)
    if root is None:
        _HOOK_SURFACE = result
    return result


WORKFLOW_PREFIXES = (".github/workflows/", ".github/actions/")
ENV_TEMPLATES = {".env.example", ".env.sample", ".env.template"}

# বাংলা: পুরনো consumer-দের (sync_pr_queue_labels follower drain) জন্য একই SSOT।
PROTECTED_PREFIXES = SECRET_PREFIXES + DATA_PREFIXES + DEPLOY_PREFIXES + AGENT_PREFIXES
PROTECTED_PATHS = GATE_PATHS | GATE_LIST_PATHS | SECRET_PATHS | DEPLOY_PATHS | AGENT_PATHS

Api = Callable[[str], Any]


def read_api(endpoint: str) -> Any:
    # বাংলা (#2040): একক transient 5xx/timeout-এ পুরো landing `candidate_or_ci_evidence_unavailable` হয়ে
    # Rank 1 আটকে থাকত (rerun-এ OWNER_REVIEW এসেছিল)। shared read-only retry (৩ বার, backoff) — শুধু GET।
    return json.loads(queue_gh(["api", endpoint], attempts=3))


#: বাংলা (base-refresh reuse): শুধু এই দুটি job-এর প্রমাণ আগের পূর্ণ-সবুজ head থেকে বহন করা যায়।
REUSABLE_JOBS = frozenset({"codeql", FALLBACK})


def ci_block_reason(needs: dict | None, merge_sha: str,
                    reuse_proven: Callable[[], bool] | None = None) -> str | None:
    """Require named successes in this run, with only the configured Render alternative.

    বাংলা: resolve-execution-tier `reuse_mode=true` দাবি করলে hosted lane-এ skipped CodeQL/Heavy গ্রহণযোগ্য —
    কিন্তু শুধু `reuse_proven()` (trusted base_refresh_reuse.decide-এর স্বাধীন পুনর্যাচাই) সত্য হলে।"""
    if not isinstance(needs, dict):
        return "ci_evidence_invalid"
    reused: list[str] = []

    def raw_result(job: str) -> str | None:
        entry = needs.get(job)
        return entry.get("result") if isinstance(entry, dict) else None

    def result(job: str) -> str | None:
        value = raw_result(job)
        claimed = (needs.get(RESOLVE) or {}).get("outputs") if isinstance(needs.get(RESOLVE), dict) else None
        # বাংলা (CodeQL scope-skip): codeql_languages == [] মানে PR-এ Python/JS source বদলায়নি —
        # verify-pr-এর মতোই intentional scope-skip গ্রহণযোগ্য; unknown/missing fail-closed (reuse নয়)।
        if (value == "skipped" and job == "codeql" and isinstance(claimed, dict)
                and str(claimed.get("codeql_languages", "")).strip() == "[]"):
            return "success"
        if (value == "skipped" and job in REUSABLE_JOBS and isinstance(claimed, dict)
                and claimed.get("reuse_mode") == "true"
                and claimed.get("execution_tier") == "github-ubuntu-render-backend"):
            reused.append(job)
            return "success"
        return value

    def outputs(job: str) -> dict:
        """বাংলা: `toJSON(needs)`-এ output-শূন্য job-এর `outputs` **null** আসে, `{}` নয়।

        ২০২৬-১২-১০-এর বাগ: `.get("outputs", {})` তখন `None` ফেরাত → নিচে
        `None.get(...)`/`None.get("execution_tier")` → AttributeError → নিচের broad
        except → `candidate_or_ci_evidence_unavailable`। ফলে **নিরপরাধ PR** সব লাল,
        আর কারণটাও লুকিয়ে যেত। এখন null/অনুপস্থিত/ভুল-টাইপ সবই খালি dict।
        """
        entry = needs.get(job)
        value = entry.get("outputs") if isinstance(entry, dict) else None
        return value if isinstance(value, dict) else {}

    def not_successful(jobs: tuple[str, ...]) -> str | None:
        return next((f"ci_not_success:{job}" for job in jobs if result(job) != "success"), None)

    reason = not_successful((RESOLVE, "guardian-preflight", "fatal-gate", "codeql", "edge-gateway-gate", "syntax-and-governance-gate"))
    if reason:
        return reason
    tier = outputs(RESOLVE).get("execution_tier")
    heavy_job = HEAVY_JOBS.get(tier)
    if heavy_job is None:
        return "unknown_execution_tier"
    if heavy_job == LOCAL:
        return not_successful((LOCAL,))
    if heavy_job == RENDER:
        render_outputs = outputs(RENDER)
        if result(RENDER) == "failure" and render_outputs.get("fallback_allowed") == "true":
            heavy_job = FALLBACK
        elif result(RENDER) == "success" and render_outputs.get("verified_sha") != merge_sha:
            return "render_tested_sha_missing_or_mismatched"
    reason = not_successful(("fast-gate", "runtime-readiness", heavy_job))
    if reason is None and reused and not (reuse_proven and reuse_proven()):
        return "reuse_evidence_invalid"
    return reason


class BlockLanding(ValueError):
    """Known, actionable reason to do nothing, not to ask the owner."""


def review_block_reason(repo: str, pr_number: int, api: Api) -> str | None:
    """বাংলা: COMMENTED পুরনো CHANGES_REQUESTED মুছবে না; dismissed/approved-ই clearance।"""
    decisions: dict[str, str] = {}
    for page in range(1, 31):
        reviews = api(f"repos/{repo}/pulls/{pr_number}/reviews?per_page=100&page={page}")
        if not isinstance(reviews, list):
            return "review_evidence_unavailable"
        for review in reviews:
            if not isinstance(review, dict):
                return "review_evidence_unavailable"
            state = review.get("state")
            if state not in {"APPROVED", "CHANGES_REQUESTED", "DISMISSED", "COMMENTED", "PENDING"}:
                return "review_evidence_unavailable"
            if state in {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}:
                user = review.get("user")
                login = user.get("login") if isinstance(user, dict) else None
                if not isinstance(login, str) or not login:
                    return "review_evidence_unavailable"
                decisions[login.lower()] = state
        if len(reviews) < 100:
            return "changes_requested" if "CHANGES_REQUESTED" in decisions.values() else None
    return "review_evidence_incomplete"


def _current_pr(pr_number: int, *, repo: str, head_sha: str, base_sha: str, merge_sha: str, api: Api) -> dict:
    if not all(re.fullmatch(r"[0-9a-f]{40}", sha) for sha in (head_sha, base_sha, merge_sha)):
        raise BlockLanding("candidate_sha_missing_or_invalid")
    pr = api(f"repos/{repo}/pulls/{pr_number}")
    for _ in range(3):
        if pr.get("mergeable") is not None:
            break
        if api is read_api:
            time.sleep(2)
        pr = api(f"repos/{repo}/pulls/{pr_number}")
    if pr.get("number") != pr_number or pr.get("state") != "open" or pr.get("draft") is not False:
        raise BlockLanding("pr_not_open_and_ready")
    head, base = pr["head"], pr["base"]
    ref = head.get("ref")
    if not isinstance(ref, str) or not ref.strip() or len(ref) > 255 or any(ord(c) < 32 for c in ref):
        raise BlockLanding("pr_head_ref_missing_or_invalid")
    if head["repo"]["full_name"].lower() != repo.lower() or base["repo"]["full_name"].lower() != repo.lower():
        raise BlockLanding("pr_not_same_repository")
    if base["ref"] != "main":
        raise BlockLanding("pr_not_targeting_main")
    if head["sha"] != head_sha:
        raise BlockLanding("pr_head_changed")
    if base["sha"] != base_sha or api(f"repos/{repo}/git/ref/heads/main")["object"]["sha"] != base_sha:
        raise BlockLanding("pr_base_changed")
    if pr.get("mergeable") is not True or pr.get("merge_commit_sha") != merge_sha:
        raise BlockLanding("tested_merge_revision_not_current")
    labels = {item.get("name") for item in pr.get("labels", []) if isinstance(item, dict)}
    if labels & HOLD_LABELS:
        raise BlockLanding("active_review_hold")
    reason = review_block_reason(repo, pr_number, api)
    if reason:
        raise BlockLanding(reason)
    return pr


def _valid_changed_path(path: Any) -> bool:
    # বাংলা: অপরীক্ষিত/অস্পষ্ট path দেখে green সিদ্ধান্ত নয়।
    return (isinstance(path, str) and 0 < len(path) <= 4096
            and not path.startswith("/") and "\\" not in path
            and not any(ord(char) < 32 or ord(char) == 127 for char in path)
            and all(part not in ("", ".", "..") for part in path.split("/")))


def _changed_files(endpoint: str, count: int, api: Api) -> list[dict]:
    # GitHub's PR files endpoint caps the list at 3,000. Never classify a partial diff.
    # count == 0 is a complete empty diff (empty-commit / no-op PRs) — admin_reasons
    # documents the empty list as routine, so it must not fail closed as "incomplete".
    if type(count) is not int or not 0 <= count <= 3000:
        raise BlockLanding("changed_paths_incomplete")
    filenames: set[str] = set()
    collected: list[dict] = []
    for page in range(1, (count + 99) // 100 + 1):
        items = api(f"{endpoint}/files?per_page=100&page={page}")
        if not isinstance(items, list) or len(items) != min(100, count - 100 * (page - 1)):
            raise BlockLanding("changed_paths_incomplete")
        for item in items:
            filename = item["filename"]
            old_name = item.get("previous_filename")
            if not _valid_changed_path(filename) or filename in filenames:
                raise BlockLanding("changed_paths_incomplete")
            if (old_name is not None or item.get("status") == "renamed") and not _valid_changed_path(old_name):
                raise BlockLanding("changed_paths_incomplete")
            filenames.add(filename)
            collected.append(item)
    return collected


def _paths_of(files: list[dict]) -> set[str]:
    paths = {item["filename"] for item in files}
    return paths | {item["previous_filename"] for item in files if item.get("previous_filename")}


def _changed_paths(endpoint: str, count: int, api: Api) -> set[str]:
    return _paths_of(_changed_files(endpoint, count, api))


# বাংলা মন্তব্য: Tower bridge থেকে আসা PR (`bridge/<task-id>` ব্রাঞ্চ) কোনো
# anonymous caller-ও জমা দিতে পারে। Tower শুধুমাত্র ক্রেডেনশিয়াল-যাচাইকৃত
# (slot/Bearer) submitter-এর PR-এ এই লেবেল লাগায়; লেবেল না থাকলে fail-closed
# OWNER_REVIEW — অজ্ঞাত কোড মানুষের অনুমোদন ছাড়া main/প্রোডাকশনে যাবে না।
BRIDGE_BRANCH_PREFIX = "bridge/"
BRIDGE_VERIFIED_LABEL = "bridge:verified-submitter"


def is_unverified_bridge_pr(pr: dict) -> bool:
    """বাংলা মন্তব্য: bridge ব্রাঞ্চ কিন্তু verified-submitter লেবেল নেই → True।"""
    head_ref = str((pr.get("head") or {}).get("ref") or "")
    if not head_ref.startswith(BRIDGE_BRANCH_PREFIX):
        return False
    labels = pr.get("labels")
    names = {
        str(label.get("name", "")).lower()
        for label in labels if isinstance(label, dict)
    } if isinstance(labels, list) else set()
    return BRIDGE_VERIFIED_LABEL not in names


def admin_path_reason(path: str) -> str | None:
    """বাংলা: path নিজেই admin-critical হলে শ্রেণি (gate/secret/data/deploy/agent), নইলে None।"""
    low = path.lower()
    name = low.rsplit("/", 1)[-1]
    if low in GATE_PATHS:
        return "gate"
    if low in SECRET_PATHS or low.startswith(SECRET_PREFIXES) or (name.startswith(".env") and name not in ENV_TEMPLATES):
        return "secret"
    if low.startswith(DATA_PREFIXES):
        return "data"
    if low in DEPLOY_PATHS or low.startswith(DEPLOY_PREFIXES):
        return "deploy"
    if (low in AGENT_PATHS or low.startswith(AGENT_PREFIXES) or name in AGENT_RULE_FILENAMES
            or low in hook_surface()):
        return "agent"
    return None


def is_protected_path(path: str) -> bool:
    """Path-only admin surface (workflows are judged by content, see workflow_signals)."""
    return admin_path_reason(path) is not None or path.lower() in GATE_LIST_PATHS


def classify_tier(paths: set[str]) -> tuple[str, list[str]]:
    """বাংলা: path-only preview (guardian-preflight report)। চূড়ান্ত সিদ্ধান্ত admin_reasons।"""
    red = sorted(p for p in paths if admin_path_reason(p))
    return ("red", red) if red else ("green", [])


_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")
_SECRET_REF = re.compile(r"secrets\.([A-Za-z0-9_]+)|secrets\[")
_WRITE_PERM = re.compile(r"^\s*([a-z-]+):\s*write\b|\bwrite-all\b")
_USES = re.compile(r"^\s*-?\s*uses:\s*['\"]?([^\s#@'\"]+)")
_PRIV_TRIGGER = re.compile(r"\b(pull_request_target|workflow_run)\b")
_ENVIRONMENT = re.compile(r"^\s*environment:\s*(\S.*)$")
_JOB_KEY = re.compile(r"^  ([A-Za-z0-9_-]+):\s*(?:#.*)?$")
# বাংলা: merge সিদ্ধান্তের job — এদের ভেতরের যেকোনো পরিবর্তন landing নিয়ম বদলায়।
LANDING_JOBS = {"ai-evaluate-and-approve", "owner-review-hold", "rank-landing-gate", "merge-verified-pr"}
_LANDING_WORDS = re.compile(r"tiny_brain_pr_guard|owner_approval|owner_approvers|production-approval|"
                            r"ai-evaluate-and-approve|owner-review-hold|rank-landing-gate|merge-verified-pr")


def _job_map(text: str) -> list[str | None]:
    """বাংলা: head ফাইলের প্রতিটি লাইন (1-indexed) কোন top-level job-এর ভেতরে।"""
    owners: list[str | None] = [None]
    in_jobs, current = False, None
    for line in text.splitlines():
        if line and not line[0].isspace():
            in_jobs, current = line.split("#", 1)[0].strip() == "jobs:", None
        elif in_jobs and (match := _JOB_KEY.match(line)):
            current = match.group(1)
        owners.append(current)
    return owners


def _sensitive_jobs(text: str) -> set[str]:
    owners = _job_map(text)
    sensitive = set(LANDING_JOBS)
    for number, line in enumerate(text.splitlines(), start=1):
        if owners[number] and _ENVIRONMENT.match(line):
            sensitive.add(owners[number])
    return sensitive


def workflow_signals(patch: str | None, head_text: str | None) -> list[str]:
    """বাংলা: workflow diff-এ শুধু ক্ষমতা বাড়ানো পরিবর্তন admin চায় — নতুন secret,
    নতুন write permission, privileged trigger, নতুন environment, নতুন third-party
    action, অথবা landing/deploy job-এর ভেতরে পরিবর্তন। বাকি সব রুটিন।"""
    if patch is None:
        return ["workflow_diff_unavailable"]
    added: dict[str, set[str]] = {"secret": set(), "perm": set(), "uses": set(), "trigger": set(), "env": set()}
    removed: dict[str, set[str]] = {key: set() for key in added}
    touched_lines: list[int] = []
    landing_words = False
    new_line = 0
    for line in patch.splitlines():
        if match := _HUNK.match(line):
            new_line = int(match.group(1))
            continue
        if line.startswith(("+++", "---", "\\")):
            continue
        kind = line[:1]
        if kind not in {"+", "-"}:
            new_line += 1
            continue
        touched_lines.append(new_line)
        if kind == "+":
            new_line += 1
        body = line[1:]
        if body.strip().startswith("#"):
            continue
        bucket = added if kind == "+" else removed
        for match in _SECRET_REF.finditer(body):
            bucket["secret"].add(match.group(1) or "<dynamic>")
        if match := _WRITE_PERM.search(body):
            bucket["perm"].add(match.group(1) or "write-all")
        if (match := _USES.search(body)) and not match.group(1).startswith(("actions/", "github/", "./")):
            bucket["uses"].add(match.group(1))
        if match := _PRIV_TRIGGER.search(body):
            bucket["trigger"].add(match.group(1))
        if match := _ENVIRONMENT.match(body):
            bucket["env"].add(match.group(1).strip())
        landing_words |= bool(_LANDING_WORDS.search(body))
    signals = []
    new_secrets = added["secret"] - removed["secret"]
    if head_text is not None:
        # বাংলা: ফাইলে আগে থেকেই ব্যবহৃত secret নতুন job-এ যাওয়া নতুন ক্ষমতা নয়।
        added_text = "\n".join(l[1:] for l in patch.splitlines() if l.startswith("+") and not l.startswith("+++"))
        new_secrets = {name for name in new_secrets
                       if name == "<dynamic>" or head_text.count(f"secrets.{name}") <= added_text.count(f"secrets.{name}")}
    signals += [f"new_secret:{name}" for name in sorted(new_secrets)]
    signals += [f"new_write_permission:{name}" for name in sorted(added["perm"] - removed["perm"])]
    signals += [f"new_privileged_trigger:{name}" for name in sorted(added["trigger"] - removed["trigger"])]
    signals += [f"new_environment:{name}" for name in sorted(added["env"] - removed["env"])]
    signals += [f"new_third_party_action:{name}" for name in sorted(added["uses"] - removed["uses"])]
    if head_text is not None:
        owners = _job_map(head_text)
        sensitive = _sensitive_jobs(head_text)
        jobs = {owners[n] for n in touched_lines if 0 < n < len(owners) and owners[n] in sensitive}
        signals += [f"sensitive_job_changed:{job}" for job in sorted(jobs)]
    if landing_words and not any(s.startswith("sensitive_job_changed:") for s in signals):
        signals.append("landing_reference_changed")
    return signals


def _removes_rules(patch: str | None) -> bool:
    if patch is None:
        return True
    return any(line.startswith("-") and not line.startswith("---") and line[1:].strip()
               and not line[1:].strip().startswith("#") for line in patch.splitlines())


def _rule_change_reason(patch: str | None, *, yaml_keys: bool) -> str | None:
    if not _removes_rules(patch):
        return None
    if patch is None or not yaml_keys:
        return "gate_rules_removed"
    # বাংলা মন্তব্য (#1497): একই contiguous edit-এ একই indent/key বদল হলে
    # removal নয়; তবু owner review চাই। Context/hunk পেরিয়ে key জোড়া নয় —
    # অন্য parent-এর enabled/title যেন সত্যিকারের deletion-কে ঢাকতে না পারে।
    removed: Counter = Counter()
    added: Counter = Counter()
    for line in [*patch.splitlines(), ""]:
        if line.startswith(("---", "+++", "\\")):
            continue
        if line[:1] not in {"-", "+"}:
            if removed - added:
                return "gate_rules_removed"
            removed.clear()
            added.clear()
            continue
        body = line[1:]
        if not body.strip() or body.lstrip().startswith("#"):
            continue
        key = re.match(r"^( *)([A-Za-z_][\w.-]*):(?:\s|$)", body)
        if key is None:
            # বাংলা: scalar/list/quoted-key ambiguity-তে পুরনো conservative reason।
            if line.startswith("-"):
                return "gate_rules_removed"
            continue
        bucket = removed if line.startswith("-") else added
        bucket[key.groups()] += 1
    return "gate_rules_modified"


def _head_text(repo: str, path: str, head_sha: str, api: Api) -> str | None:
    import base64
    from urllib.parse import quote

    blob = api(f"repos/{repo}/contents/{quote(path)}?ref={head_sha}")
    if not isinstance(blob, dict) or blob.get("encoding") != "base64":
        raise BlockLanding("workflow_content_unavailable")
    return base64.b64decode(blob.get("content") or "").decode("utf-8", errors="replace")


def admin_reasons(files: list[dict], *, repo: str, head_sha: str, api: Api) -> list[str]:
    """বাংলা: ফাঁকা তালিকা = রুটিন (CI সবুজ হলে auto-merge); নইলে প্রতিটি কারণ `path: reason`।"""
    reasons: list[str] = []
    for item in files:
        for path in {item["filename"], item.get("previous_filename") or item["filename"]}:
            if category := admin_path_reason(path):
                reasons.append(f"{path}: {category}")
        name = item["filename"]
        low = name.lower()
        if low in GATE_LIST_PATHS or (item.get("previous_filename") or "").lower() in GATE_LIST_PATHS:
            if reason := _rule_change_reason(
                item.get("patch"),
                yaml_keys=".github/constitution/rules.yml" in {
                    low, (item.get("previous_filename") or "").lower(),
                },
            ):
                reasons.append(f"{name}: {reason}")
        elif low.startswith(WORKFLOW_PREFIXES) and not admin_path_reason(name):
            head = None if item.get("status") == "removed" else _head_text(repo, name, head_sha, api)
            reasons += [f"{name}: {signal}" for signal in workflow_signals(item.get("patch"), head)]
    return sorted(set(reasons))


def load_owner_approvers(path: Path | None = None) -> tuple[set[str], set[str]]:
    """বাংলা: trusted base-এর config/owner_approvers.json; না পেলে কেউ নয় (fail-closed)।"""
    path = path or Path(__file__).resolve().parents[2] / "config" / "owner_approvers.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set(), set()
    never = {str(x).lower() for x in data.get("never_approvers") or []}
    return {str(x).lower() for x in data.get("approvers") or []} - never, never


# বাংলা (ক, ২০২৬-১২-০৩): generator-এর তৈরি ফাইল — main merge-এ এগুলো নিজে থেকেই বদলায় (index regen),
# তাই approval-এর ছাপে গোনা হয় না; এগুলোর বদলে আবার Approve লাগবে না। admin-path বিচার অপরিবর্তিত।
GENERATED_PATHS = frozenset({"ops/ops/_INDEX.md"})
GENERATED_PREFIXES = ("docs/generated/",)


def is_generated_path(path: Any) -> bool:
    norm = str(path or "")
    return norm in GENERATED_PATHS or norm.startswith(GENERATED_PREFIXES)


def _fingerprint(files: list[dict]) -> frozenset | None:
    """বাংলা: PR-এর নিজস্ব পরিবর্তনের ছাপ — শুধু +/- লাইন, context/line number নয়।
    update-branch (main merge) ছাপ বদলায় না; PR-এর কোড বদলালে বদলায়। generated ফাইল বাদ (ক)।"""
    prints = set()
    for item in files:
        if is_generated_path(item.get("filename")):
            continue
        patch = item.get("patch")
        if patch is None and item.get("changes"):
            return None
        lines = tuple(line for line in (patch or "").splitlines()
                      if line[:1] in {"+", "-"} and not line.startswith(("+++", "---")))
        prints.add((item.get("filename"), item.get("previous_filename"), item.get("status"), lines))
    return frozenset(prints)


def _push_dismissed_review_ids(repo: str, number: int, api: Api) -> set[int]:
    """বাংলা (ক): GitHub-এর "dismiss stale approvals on push" যে APPROVED review বাতিল করেছে তার id।
    স্বয়ংক্রিয় dismissal-এ `dismissal_commit_id` থাকে আর বার্তা থাকে না; মানুষ dismiss করলে বার্তা
    বাধ্যতামূলক — সেটা কখনো গোনা হয় না। পড়তে ব্যর্থ হলে খালি সেট (fail-closed: বাড়তি approval নয়)।"""
    ids: set[int] = set()
    try:
        for page in range(1, 11):
            events = api(f"repos/{repo}/issues/{number}/timeline?per_page=100&page={page}")
            if not isinstance(events, list):
                return set()
            for event in events:
                dismissed = (event or {}).get("dismissed_review") or {}
                if (event.get("event") == "review_dismissed"
                        and str(dismissed.get("state") or "").lower() == "approved"
                        and re.fullmatch(r"[0-9a-f]{40}", str(dismissed.get("dismissal_commit_id") or ""))
                        and not dismissed.get("dismissal_message")):
                    ids.add(int(dismissed["review_id"]))
            if len(events) < 100:
                return ids
    except Exception:
        return set()
    return set()  # বাংলা: pagination cap-এ incomplete timeline দিয়ে approval restore নয়।


def _latest_reviews(repo: str, number: int, api: Api) -> dict[str, dict] | None:
    """বাংলা: প্রতি reviewer-এর সর্বশেষ সিদ্ধান্ত। push-এ স্বয়ংক্রিয়ভাবে dismissed approval
    `push_dismissed=True` সহ APPROVED হিসেবে ফেরে — কিন্তু তা শুধু ছাপ/বাইট মিললে গণ্য (head-এ নয়)।"""
    latest: dict[str, dict] = {}
    for page in range(1, 31):
        reviews = api(f"repos/{repo}/pulls/{number}/reviews?per_page=100&page={page}")
        if not isinstance(reviews, list):
            return None
        for review in reviews:
            login = str(((review or {}).get("user") or {}).get("login") or "").lower()
            if review.get("state") in {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"} and login:
                latest[login] = review
        if len(reviews) < 100:
            break
    else:
        return None  # বাংলা: শেষ decision অজানা থাকতে পারে; partial history গ্রহণ নয়।
    if any(r.get("state") == "DISMISSED" for r in latest.values()):
        auto = _push_dismissed_review_ids(repo, number, api)
        for login, review in list(latest.items()):
            if review.get("state") == "DISMISSED" and review.get("id") in auto:
                latest[login] = {**review, "state": "APPROVED", "push_dismissed": True}
    return latest


def _sensitive_approval_coverage(
    pr: dict, files: list[dict], *, repo: str, head_sha: str, base_sha: str, api: Api,
    latest: dict[str, dict], allowed: set[str], never: set[str],
) -> str | None:
    """বাংলা: বর্তমান sensitive ফাইলের exact delta+blob আগে অনুমোদিত ancestor-এ আছে কি না।

    Source PR discovery timeline cross-reference থেকে; reference/label নিজে approval প্রমাণ নয়।
    একই sensitive ফাইলে নতুন edit বা অসম্পূর্ণ evidence থাকলে আগের approval যথেষ্ট নয়।
    """
    if any(r.get("state") == "CHANGES_REQUESTED" for r in latest.values()):
        return None
    sensitive = [f for f in files if admin_reasons([f], repo=repo, head_sha=head_sha, api=api)]
    if not sensitive or is_unverified_bridge_pr(pr):
        return None  # বাংলা: unverified bridge-এর নিজস্ব approval কখনো file coverage দিয়ে নয়।
    wanted = {}
    for item in sensitive:
        stamp = _fingerprint([item])
        blob = str(item.get("sha") or "")
        if stamp is None or not re.fullmatch(r"[0-9a-f]{40}", blob) or not item.get("patch"):
            return None
        wanted[item["filename"]] = (stamp, blob)
    commits = api(f"repos/{repo}/pulls/{pr['number']}/commits?per_page=100")
    if not isinstance(commits, list) or not commits or len(commits) > 100:
        return None  # বাংলা: bounded discovery; truncated/বড় history অনুমান করে pass নয়।
    if any(not isinstance(c, dict) or not re.fullmatch(r"[0-9a-f]{40}", str(c.get("sha") or "")) for c in commits):
        return None
    ancestors = {c["sha"] for c in commits} | {head_sha}
    author = str((pr.get("user") or {}).get("login") or "").lower()
    evidence: list[str] = []

    def cover(source: dict, reviews: dict[str, dict]) -> None:
        source_author = str((source.get("user") or {}).get("login") or "").lower()
        if any(r.get("state") == "CHANGES_REQUESTED" for r in reviews.values()):
            return
        for login, review in sorted(reviews.items()):
            if (review.get("state") != "APPROVED" or login not in allowed or login in never
                    or login in {author, source_author}
                    or (login in latest and latest[login].get("state") != "APPROVED")):
                continue  # বাংলা: host/source-এর self-review বা latest revocation কখনো বহাল নয়।
            commit = str(review.get("commit_id") or "")
            same_pr = source.get("number") == pr.get("number")
            if not re.fullmatch(r"[0-9a-f]{40}", commit) or (not same_pr and commit not in ancestors):
                continue
            compared = api(f"repos/{repo}/compare/{base_sha}...{commit}")
            old_files = compared.get("files") if isinstance(compared, dict) else None
            if not isinstance(old_files, list) or len(old_files) >= 300:
                continue
            covered = [
                f["filename"] for f in old_files if f.get("filename") in wanted
                and (
                    _fingerprint([f]) == wanted[f["filename"]][0]
                    if same_pr
                    else (_fingerprint([f]), str(f.get("sha") or "")) == wanted[f["filename"]]
                )
            ]
            if covered:
                for name in covered:
                    del wanted[name]
                evidence.append(f"{login} via {repo}#{source['number']}")

    cover(pr, latest)
    if not wanted:
        return ", ".join(dict.fromkeys(evidence))
    events = api(f"repos/{repo}/issues/{pr['number']}/timeline?per_page=100&page=1")
    if not isinstance(events, list) or len(events) >= 100:
        return None
    seen = {pr["number"]}
    for event in events:
        issue = (event.get("source") or {}).get("issue") or {}
        if (event.get("event") != "cross-referenced" or "pull_request" not in issue
                or issue.get("repository_url") != f"https://api.github.com/repos/{repo}"):
            continue
        number = issue.get("number")
        if number in seen:
            continue
        if not isinstance(number, int) or len(seen) >= 10:
            return None
        seen.add(number)
        source = api(f"repos/{repo}/pulls/{number}")
        if (source.get("number") != number or (source.get("base") or {}).get("ref") != "main"
                or ((source.get("head") or {}).get("repo") or {}).get("full_name") != repo):
            continue
        reviews = _latest_reviews(repo, number, api)
        if reviews is None:
            return None
        cover(source, reviews)
        if not wanted:
            return ", ".join(dict.fromkeys(evidence))
    return None


def owner_approval(pr: dict, files: list[dict], *, repo: str, head_sha: str, base_sha: str, api: Api,
                   approvers: tuple[set[str], set[str]] | None = None) -> str | None:
    """বাংলা: allowlisted org owner-এর সর্বশেষ review APPROVED, এবং সেটি এই head-এ বা
    একই PR-পরিবর্তনের ছাপে — তাহলে owner login; নইলে None। PR author/agent কখনো নয়।
    push-এ GitHub নিজে dismiss করলেও ছাপ মিললে বহাল (ক)। auto-sync PR-এ public owner-এর
    Approve-ই যথেষ্ট, কঠোর provenance মিললে (খ)।"""
    allowed, never = approvers or load_owner_approvers()
    author = str((pr.get("user") or {}).get("login") or "").lower()
    latest = _latest_reviews(repo, pr["number"], api)
    if latest is None:
        return None
    current = None
    for login, review in sorted(latest.items()):
        if review.get("state") != "APPROVED" or login not in allowed or login in never or login == author:
            continue
        commit = str(review.get("commit_id") or "")
        if commit == head_sha and not review.get("push_dismissed"):
            return login
        if not re.fullmatch(r"[0-9a-f]{40}", commit):
            continue
        current = current if current is not None else _fingerprint(files)
        compared = api(f"repos/{repo}/compare/{base_sha}...{commit}")
        old_files = compared.get("files") if isinstance(compared, dict) else None
        if current is None or not isinstance(old_files, list) or len(old_files) >= 300:
            continue
        if _fingerprint(old_files) == current:
            return login
    coverage = _sensitive_approval_coverage(
        pr, files, repo=repo, head_sha=head_sha, base_sha=base_sha, api=api,
        latest=latest, allowed=allowed, never=never,
    )
    if coverage:
        return coverage
    # বাংলা (একবার approval নীতি): PR-এ কোনো sensitive file না থাকলে (শুধু PR-level hold
    # যেমন code-budget বা AI hold-এর জন্য admin Approve করেছিল) এবং কোনো CHANGES_REQUESTED
    # না থাকলে, পরের non-sensitive fix push-এ আগের owner Approve বহাল থাকবে।
    if (
        not is_unverified_bridge_pr(pr)
        and not any(r.get("state") == "CHANGES_REQUESTED" for r in latest.values())
        and not any(admin_reasons([f], repo=repo, head_sha=head_sha, api=api) for f in files)
    ):
        for login, review in sorted(latest.items()):
            if review.get("state") == "APPROVED" and login in allowed and login not in never and login != author:
                return login
    return sync_provenance_approval(pr, files, repo=repo, api=api, approvers=(allowed, never))


# ── খ: auto-sync PR-এর provenance pass-through ─────────────────────────────────────────────
# বাংলা: public-এ owner যে patch Approve করে merge করেছেন, ঠিক সেটাই private-এ auto-sync PR হয়ে
# এলে আবার Approve লাগবে না। সব শর্ত একসাথে লাগবে, একটিও না মিললে স্বাভাবিক owner hold:
#   ১. branch `sync/patch-*`, label `auto-sync`, sync bot-এর খোলা, body-তে source = public repo;
#   ২. প্রতিটি patch-এর শেষ পরিবর্তনকারী public PR merged এবং allowlisted, non-author owner-এর Approve;
#   ৩. সেই Approve-এর commit-এ patch আর public main-এর patch বাইট-বাই-বাইট এক (sha256);
#   ৪. private PR-এর diff (+/- লাইন, generated বাদ) patch-গুলোর সাথে হুবহু এক — বাড়তি commit থাকলে নয়।
PUBLIC_REPO = "Supremeai-bd/supremeai-public"
SYNC_BRANCH_PREFIX = "sync/patch-"
SYNC_LABEL = "auto-sync"
SYNC_BOT_LOGINS = frozenset({"paykaribazaronline", "github-actions[bot]"})
PUBLIC_PATCH_DIR = ".patches/private"
_SYNC_PATCH_RE = re.compile(r"^\s*-\s+`([A-Za-z0-9][A-Za-z0-9._-]*\.(?:patch|diff))`\s*$", re.MULTILINE)


def _public_file_bytes(api: Api, path: str, ref: str) -> bytes | None:
    import base64

    row = api(f"repos/{PUBLIC_REPO}/contents/{path}?ref={ref}")
    if not isinstance(row, dict) or row.get("encoding") != "base64" or not row.get("content"):
        return None
    return base64.b64decode(row["content"])


def patch_to_files(text: str) -> list[dict] | None:
    """বাংলা: unified git patch → GitHub PR-files আকৃতি (filename/status/patch), যাতে একই `_fingerprint`।
    binary বা অবোধ্য patch → None (fail-closed)।"""
    files: list[dict] = []
    current: dict | None = None
    hunk: list[str] = []
    for line in text.splitlines():
        if line.startswith("diff --git "):
            match = re.fullmatch(r"diff --git a/(\S+) b/(\S+)", line)
            if not match:
                return None
            if current is not None:
                current["patch"] = "\n".join(hunk)
            current = {"filename": match.group(2), "status": "modified"}
            files.append(current)
            hunk = []
            continue
        if current is None:
            continue
        if line == "-- ":  # বাংলা: format-patch signature — content নয়
            break
        if not hunk:
            if line.startswith("new file mode"):
                current["status"] = "added"
            elif line.startswith("deleted file mode"):
                current["status"] = "removed"
            elif line.startswith("rename from "):
                current["previous_filename"] = line[len("rename from "):]
                current["status"] = "renamed"
            elif line.startswith("rename to "):
                current["filename"] = line[len("rename to "):]
            elif line.startswith(("Binary files", "GIT binary patch", "copy from ")):
                return None
            elif line.startswith("@@"):
                hunk.append(line)
            continue
        hunk.append(line)
    if current is not None:
        current["patch"] = "\n".join(hunk)
    return files or None


def _multiset_print(files: list[dict]) -> frozenset | None:
    """বাংলা: provenance-তুলনার ছাপ — প্রতি ফাইলে +/- লাইনের হুবহু multiset (গণনাসহ, ক্রম বাদ)।
    কারণ: main merge-এর পর GitHub-এর diff একই লাইনগুলোকে অন্য hunk-ক্রমে দেখায় (পুনরাবৃত্ত context
    লাইনে git-এর alignment ভিন্ন) — #1539-এ ঠিক এটাই হয়েছিল। প্রতিটি লাইন বাইট-সমান হতেই হবে।"""
    ordered = _fingerprint(files)
    if ordered is None:
        return None
    return frozenset((name, prev, status, tuple(sorted(lines))) for name, prev, status, lines in ordered)


def sync_provenance_approval(pr: dict, files: list[dict], *, repo: str, api: Api,
                             approvers: tuple[set[str], set[str]]) -> str | None:
    """বাংলা (খ): সব শর্ত মিললে "owner via supremeai-public#N"; নইলে None (স্বাভাবিক hold)।"""
    import hashlib

    try:
        labels = {str(item.get("name")) for item in pr.get("labels") or [] if isinstance(item, dict)}
        head = pr.get("head") or {}
        body = str(pr.get("body") or "")
        if not (str(head.get("ref") or "").startswith(SYNC_BRANCH_PREFIX)
                and SYNC_LABEL in labels
                and str((pr.get("user") or {}).get("login") or "").lower() in SYNC_BOT_LOGINS
                and str((head.get("repo") or {}).get("full_name") or "").lower() == repo.lower()
                and f"`{PUBLIC_REPO}`" in body):
            return None
        names = list(dict.fromkeys(_SYNC_PATCH_RE.findall(body)))
        current = _multiset_print(files)
        if not names or current is None:
            return None
        allowed, never = approvers
        expected: list[dict] = []
        via: list[str] = []
        for name in names:
            path = f"{PUBLIC_PATCH_DIR}/{name}"
            main_bytes = _public_file_bytes(api, path, "main")
            commits = api(f"repos/{PUBLIC_REPO}/commits?path={path}&sha=main&per_page=1")
            if main_bytes is None or not isinstance(commits, list) or not commits:
                return None
            pulls = api(f"repos/{PUBLIC_REPO}/commits/{commits[0]['sha']}/pulls")
            public_pr = next((p for p in pulls or [] if p.get("merged_at")
                              and (p.get("base") or {}).get("ref") == "main"), None)
            if public_pr is None:
                return None
            pub_author = str((public_pr.get("user") or {}).get("login") or "").lower()
            reviews = _latest_reviews(PUBLIC_REPO, int(public_pr["number"]), api) or {}
            digest = hashlib.sha256(main_bytes).hexdigest()
            approver = None
            for login, review in sorted(reviews.items()):
                commit = str(review.get("commit_id") or "")
                if (review.get("state") != "APPROVED" or login not in allowed or login in never
                        or login == pub_author or not re.fullmatch(r"[0-9a-f]{40}", commit)):
                    continue
                approved_bytes = _public_file_bytes(api, path, commit)
                if approved_bytes is not None and hashlib.sha256(approved_bytes).hexdigest() == digest:
                    approver = login
                    break
            parsed = patch_to_files(main_bytes.decode("utf-8"))
            if approver is None or parsed is None:
                return None
            expected.extend(parsed)
            via.append(f"{approver} via supremeai-public#{public_pr['number']}")
        if _multiset_print(expected) != current:
            return None
        return ", ".join(dict.fromkeys(via))
    except Exception:
        return None


def evaluate(
    pr_number: int, *, needs: dict | None, head_sha: str, base_sha: str, merge_sha: str,
    repo: str = REPO, api: Api = read_api, recheck: bool = False,
) -> dict:
    candidate = dict(repo=repo, head_sha=head_sha, base_sha=base_sha, merge_sha=merge_sha, api=api)
    try:
        if recheck:
            _current_pr(pr_number, **candidate)
            return {"reason": "tested_candidate_current"}

        def reuse_proven() -> bool:
            # বাংলা: workflow-এর দাবি নয় — trusted কোডে একই প্রমাণ আবার সংগ্রহ।
            try:
                try:
                    from base_refresh_reuse import decide as reuse_decide
                except ImportError:
                    from ops.ci.base_refresh_reuse import decide as reuse_decide
                verdict = reuse_decide(repo, pr_number, head_sha, base_sha, api=api)
            except Exception as exc:  # noqa: BLE001 - fail closed: অপ্রমাণিত reuse = reuse_evidence_invalid
                verdict = {"reuse": False, "reason": f"recheck_failed:{type(exc).__name__}"}
            print(f"::notice::base-refresh reuse re-check: {verdict.get('reason')}")
            return verdict.get("reuse") is True

        reason = ci_block_reason(needs, merge_sha, reuse_proven)
        if reason:
            raise BlockLanding(reason)

        # বাংলা: CI সফল হওয়ার পর যদি দেখা যায় PR ইতিমধ্যে মার্জ হয়ে গেছে (বা বন্ধ হয়ে মার্জড),
        # তবে fail-closed এরর দেওয়ার পরিবর্তে ALREADY_MERGED সংকেত দাও।
        try:
            pr_check = api(f"repos/{repo}/pulls/{pr_number}")
            if pr_check.get("merged") is True or pr_check.get("merged_at"):
                return {"decision": "ALREADY_MERGED", "reason": "pr_already_merged"}
        except Exception as exc:
            import logging
            logging.getLogger(__name__).debug("Suppressed exception (%s)", type(exc).__name__)

        pr = _current_pr(pr_number, **candidate)
        merge = api(f"repos/{repo}/git/commits/{merge_sha}")
        if merge["sha"] != merge_sha or [p["sha"] for p in merge["parents"]] != [base_sha, head_sha]:
            raise BlockLanding("tested_merge_parents_mismatch")
        files = _changed_files(f"repos/{repo}/pulls/{pr_number}", pr["changed_files"], api)
        reasons = admin_reasons(files, repo=repo, head_sha=head_sha, api=api)
        # বাংলা (#2034, P4): code budget overage = admin hold (লাল নয়); admin AI review পড়ে Approve = override।
        reasons += budget_reasons(files, repo=repo, head_sha=head_sha, api=api)
        if is_unverified_bridge_pr(pr):
            reasons.append("bridge_submitter_unverified")
        # PR files are mutable API data. Re-read the PR after pagination.
        pr = _current_pr(pr_number, **candidate)
        if is_unverified_bridge_pr(pr) and "bridge_submitter_unverified" not in reasons:
            reasons.append("bridge_submitter_unverified")
        approver = owner_approval(pr, files, repo=repo, head_sha=head_sha, base_sha=base_sha, api=api)
        if approver:
            return {"decision": AUTO_MERGE, "reason": "owner_approved", "approved_by": approver, "admin_reasons": reasons}
        if reasons:
            return {"decision": OWNER_REVIEW, "reason": "owner_approval_required", "admin_reasons": reasons}
        return {"decision": AUTO_MERGE, "reason": "required_ci_passed_routine_scope"}
    except BlockLanding as exc:
        return {"decision": BLOCKED, "reason": str(exc)}
    except (AttributeError, KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError):
        return {"decision": BLOCKED, "reason": "candidate_or_ci_evidence_unavailable"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pr", type=int, required=True)
    parser.add_argument("--repo", default=os.getenv("GITHUB_REPOSITORY", REPO))
    parser.add_argument("--head-sha", required=True)
    parser.add_argument("--base-sha", required=True)
    parser.add_argument("--merge-sha", required=True)
    parser.add_argument("--recheck-candidate", action="store_true")
    args = parser.parse_args(argv)
    try:
        needs = {} if args.recheck_candidate else json.loads(os.getenv("PR_GATE_RESULTS", "{}"))
    except ValueError:
        needs = None
    result = evaluate(
        args.pr, needs=needs, repo=args.repo, head_sha=args.head_sha,
        base_sha=args.base_sha, merge_sha=args.merge_sha, recheck=args.recheck_candidate,
    )
    print(json.dumps(result))
    if not args.recheck_candidate and (output := os.getenv("GITHUB_OUTPUT")):
        with Path(output).open("a", encoding="utf-8") as stream:
            stream.write(f"decision={result['decision']}\nreason={result['reason']}\n")
            if "tier" in result:
                stream.write(f"tier={result['tier']}\n")
            # বাংলা: hold job-এর comment-এ কারণগুলো দেখানোর জন্য এক-লাইন JSON।
            stream.write(f"admin_reasons={json.dumps(result.get('admin_reasons', []))}\n")
    if result.get("decision") == "ALREADY_MERGED":
        print(f"::notice::PR already merged ({result.get('reason')}); landing decision skipped")
        return 0
    if result.get("decision") == BLOCKED:
        print(f"::error::PR landing blocked: {result['reason']}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
