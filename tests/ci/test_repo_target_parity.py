"""tests/ci/test_repo_target_parity.py — runtime repo-target parity guard (#1485).

দুই স্তর:
1. Behavior regression: GH_REPO/GITHUB_REPOSITORY/PROD_REPO_SLUG/SUPREMEAI_GITHUB_REPO
   unset হলে প্রতিটি runtime fallback ক্যানোনিকাল ``Supremeai-bd/supremeai`` দেখাবে;
   সেট করলে override-ই জিতবে (explicit override চুক্তি অক্ষত)।
2. Static guard: প্রোডাকশন ডিরেক্টরিতে পুরনো owner-slug fallback/default/URL-target
   আর কখনো ফিরে আসতে পারবে না (নতুন stale default CI-তেই ধরা পড়বে — নতুন workflow নয়)।

ইতিহাস/ডক/ফিক্সচার/person-লিস্ট ইচ্ছাকৃতভাবে অক্ষত — শুধু *runtime target* ক্লাস গার্ড করা হয়।
Offline, deterministic: কোনো network, কোনো gh call নেই।
"""
from __future__ import annotations

import importlib.util
import inspect
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CANONICAL = "Supremeai-bd/supremeai"
STALE_OWNER = "SaifulHaqueNiloy"

# --- module loading (offline, spec-based; tests/conftest.py রুট sys.path দেয়) ---
_AGENTS = REPO_ROOT / "scripts" / "agents"
_CI = REPO_ROOT / "scripts" / "ci"
sys.path.insert(0, str(_AGENTS))
sys.path.insert(0, str(_CI))


def _load_module(relpath: str, name: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / relpath)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclass processing-এর জন্য বাধ্যতামূলক রেজিস্ট্রেশন
    spec.loader.exec_module(mod)
    return mod


def test_create_group_issue_default_repo_canonical(monkeypatch):
    """কনফার্মড residual #১: GH_REPO unset → DEFAULT_REPO ক্যানোনিকাল (আগে old owner)।"""
    mod = _load_module("scripts/ci/create_group_issue.py", "create_group_issue_parity")
    monkeypatch.delenv("GH_REPO", raising=False)
    assert mod.DEFAULT_REPO == CANONICAL
    # বাংলা (#1580): spec_from_file_location-এ লোড মডিউল `importlib.reload` নাম দিয়ে খুঁজে পায় না
    # ("spec not found") — তাই একই loader দিয়ে পুনরায় execute করা হয় (import-time env read যাচাই)।
    monkeypatch.setenv("GH_REPO", "someone/else-repo")
    mod = _load_module("scripts/ci/create_group_issue.py", "create_group_issue_parity")
    assert mod.DEFAULT_REPO == "someone/else-repo"
    monkeypatch.delenv("GH_REPO", raising=False)
    mod = _load_module("scripts/ci/create_group_issue.py", "create_group_issue_parity")
    assert mod.DEFAULT_REPO == CANONICAL


def test_create_issue_repo_slug_failure_path_canonical(monkeypatch, tmp_path):
    """কনফার্মড residual #২: remote-detection failure → ক্যানোনিকাল fallback।"""
    mod = _load_module("scripts/agents/create_issue.py", "create_issue_parity")

    def failing_run(cmd, **kwargs):
        class R:
            returncode = 1
            stdout = ""
            stderr = "fatal: not a git repository"

        return R()

    monkeypatch.setattr(mod.subprocess, "run", failing_run)
    assert mod._repo_slug(tmp_path) == CANONICAL


def test_create_issue_repo_slug_parses_https_and_scp(monkeypatch, tmp_path):
    mod = _load_module("scripts/agents/create_issue.py", "create_issue_parity2")

    def url_run(cmd, **kwargs):
        class R:
            returncode = 0
            stdout = "https://github.com/Supremeai-bd/supremeai.git\n"
            stderr = ""

        return R()

    monkeypatch.setattr(mod.subprocess, "run", url_run)
    assert mod._repo_slug(tmp_path) == "Supremeai-bd/supremeai"

    def scp_run(cmd, **kwargs):
        class R:
            returncode = 0
            stdout = "git@github.com:Supremeai-bd/supremeai.git\n"
            stderr = ""

        return R()

    monkeypatch.setattr(mod.subprocess, "run", scp_run)
    assert mod._repo_slug(tmp_path) == "Supremeai-bd/supremeai"


def test_create_issue_dry_run_returned_url_parity(tmp_path):
    """Returned/logged URL parity: dry-run ইস্যু-URL ক্যানোনিকাল owner দেখাবে।"""
    mod = _load_module("scripts/agents/create_issue.py", "create_issue_parity3")
    res = mod.create_blocker_issue(
        parent_issue=1, title="parity probe", body="b", dry_run=True, repo_dir=tmp_path
    )
    assert res.is_dry_run is True
    assert res.new_issue_url.startswith(f"https://github.com/{CANONICAL}/issues/")


def test_create_discovery_issue_dry_run_url_parity():
    mod = _load_module("scripts/agents/create_discovery_issue.py", "create_discovery_parity")
    res = mod.create_discovery_issue(
        parent_issue=1, title="parity probe", body="b", dry_run=True
    )
    assert res.is_dry_run is True
    assert res.new_issue_url.startswith(f"https://github.com/{CANONICAL}/issues/")


def test_pr_manager_env_fallback_canonical(monkeypatch):
    mod = _load_module(
        "core/external_agents/verification/pr_manager.py", "pr_manager_parity"
    )
    monkeypatch.delenv("SUPREMEAI_GITHUB_REPO", raising=False)
    client = mod.SubprocessGitHubClient()
    assert client.repo == CANONICAL
    client2 = mod.SubprocessGitHubClient(repo="explicit/repo")
    assert client2.repo == "explicit/repo"
    monkeypatch.setenv("SUPREMEAI_GITHUB_REPO", "env/repo")
    client3 = mod.SubprocessGitHubClient()
    assert client3.repo == "env/repo"


def test_multi_platform_orchestrator_default_param_canonical():
    sys.path.insert(0, str(REPO_ROOT / "core"))
    from core.multi_platform_orchestrator import MultiPlatformOrchestrator

    sig = inspect.signature(MultiPlatformOrchestrator.parse_ai_output)
    assert sig.parameters["repo_name"].default == CANONICAL


def test_web_ai_proxy_request_model_default_canonical():
    """API route request-model default (Pydantic) — runtime এন্ট্রিপয়েন্ট প্যারিটি।"""
    source = (REPO_ROOT / "core/api/routes/web_ai_proxy.py").read_text(encoding="utf-8")
    assert 'repo_name: str = "Supremeai-bd/supremeai"' in source
    assert 'repo_name: str = "SaifulHaqueNiloy/supremeai"' not in source


def test_mcp_github_cicd_settings_fallback_canonical():
    """getattr(settings, "github_repository", …) ডিফল্ট — ক্যানোনিকাল।"""
    source = (REPO_ROOT / "core/tools/mcp/mcp_github_cicd.py").read_text(encoding="utf-8")
    assert 'settings, "github_repository", "Supremeai-bd/supremeai"' in source


def test_gateway_pr_manager_mirror_parity():
    """gateway মিরর কপি core-এর সাথে সিঙ্কড (DRY — একই ফলব্যাক চুক্তি)।"""
    source = (
        REPO_ROOT / "gateway/agents/external_agents/verification/pr_manager.py"
    ).read_text(encoding="utf-8")
    assert 'os.getenv("SUPREMEAI_GITHUB_REPO", "Supremeai-bd/supremeai")' in source


# --- স্তর ২: static stale-default guard (বিদ্যমান pytest লেন, নতুন workflow নয়) ---

_FAMILIES = {
    "quoted-slug-default": re.compile(r"""["']SaifulHaqueNiloy/supremeai["']"""),
    "repo-url-target": re.compile(r"github\.com/SaifulHaqueNiloy/supremeai"),
    "shell-default": re.compile(r":-{1,2}\s*SaifulHaqueNiloy/supremeai"),
    "env-fallback-arg": re.compile(
        r"""(?:environ\.get|getenv|getattr)\s*\([^)]*SaifulHaqueNiloy"""
    ),
    # বাংলা (#1580 audit): দ্বিতীয় মৃত repo-slug (HTTP 404) — শুধু GitHub repo-target ধরা হয়;
    # `paykaribazaronline.workers.dev` (Cloudflare সাবডোমেইন), approver-অ্যাকাউন্ট নাম ও
    # GitLab `%2F` path এই প্যাটার্নে মেলে না।
    "legacy-mirror-slug": re.compile(r"""(?:["']|github\.com/)paykaribazaronline/supremeai\b"""),
}

_SCAN_ROOTS = ["scripts", ".github/scripts", ".github/ISSUE_TEMPLATE", "core", "gateway", "config", "browser"]
_SCAN_EXTS = {".py", ".sh", ".yml", ".yaml", ".json", ".ts", ".js"}
_EXCLUDE_PARTS = {
    ".git",
    "node_modules",
    "__pycache__",
    "tests",          # tests/, core/tests/, gateway/tests/, constitution/tests — সব শ্রেণি
    "examples",
    "docs",
    ".patches",
}

# সৎ allowlist — প্রতিটি এন্ট্রি প্রমাণ-ভিত্তিক ন্যায্যতা বহন করে (constitution: justified exception + comment)
_ALLOWLIST = [
    # Historical receipt: issue #480 পুরনো রিপোতেই বাস করে — link rewrite করলে 404 হবে
    ("scripts/audit/generate_route_consumer_inventory.py", "issues/480"),
    # Google API-key HTTP-referrer restriction এই exact URL-এ বাঁধা থাকতে পারে — এটা repo-target নয়,
    # probe-এর Referer হেডার; বদলালে Gemini key-probe 403 দিতে পারে (key console-এ আগে যোগ করতে হবে)।
    (".github/scripts/platform_agent_check.py", '"Referer": "https://github.com/SaifulHaqueNiloy/supremeai"'),
    (".github/scripts/platform_deep_audit.py", 'GOOGLE_PROBE_REFERER = "https://github.com/SaifulHaqueNiloy/supremeai"'),
]

# বাংলা: ব্রিজ-লেন fail-closed প্রোটেক্টেড পাথ (`.github/` ও `*credential*`) — এই ৮টি ফাইলের
# parity-fix Batch B owner-lane প্যাচ হিসেবে #1485 issue-তে জমা আছে (owner সরাসরি apply করবে)।
# Shrink-only ratchet (test_bridge_pushable.py কনভেনশন): একটি এন্ট্রির needle আর
# ফাইলে না পাওয়া গেলে (মানে fix ল্যান্ড হয়েছে) এন্ট্রি মুছতেই হবে, নাহলে ratchet-test FAIL।
_OWNER_LANE_PENDING: list[tuple[str, str]] = [
    # বাংলা (#1580 audit, 2026-12-04): Batch B-এর ৮টি owner-lane fix ল্যান্ড হয়েছে
    # (dev_mode_trigger.sh, platform_agent_check.py, platform_deep_audit.py,
    # service_preflight_check.py, ISSUE_TEMPLATE/config.yml + agent_task.yml,
    # credential_manager.py, dynamic_credential_broker.py) — তালিকা খালি, ratchet সম্পূর্ণ।
]


def _production_hits():
    hits = []
    for root in _SCAN_ROOTS:
        base = REPO_ROOT / root
        if not base.exists():
            continue
        for path in base.rglob("*"):
            if path.suffix not in _SCAN_EXTS:
                continue
            rel = path.relative_to(REPO_ROOT).as_posix()
            if any(part in path.parts for part in _EXCLUDE_PARTS):
                continue
            try:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for lineno, line in enumerate(lines, start=1):
                stripped = line.strip()
                if not stripped or stripped.startswith("#"):
                    continue  # comment/annotation line — historical record class
                for fam, rx in _FAMILIES.items():
                    if rx.search(line):
                        if any(rel == f and needle in line for f, needle in _ALLOWLIST):
                            continue
                        if any(rel == f for f, _ in _OWNER_LANE_PENDING):
                            continue  # পুরো ফাইল Batch B owner-lane-এ ডেফার করা
                        hits.append(f"{rel}:{lineno} [{fam}] {stripped[:120]}")
    return hits


def test_no_stale_org_target_in_production():
    """প্রোডাকশন রানটাইমে পুরনো org-target fallback/URL — শূন্য সহনশীলতা।"""
    hits = _production_hits()
    assert not hits, (
        "Stale old-owner repo-target(s) ফিরে এসেছে — #1485 guard:\n" + "\n".join(hits)
    )


def test_owner_lane_pending_ratchet():
    """Shrink-only ratchet: Batch B owner-lane fix ল্যান্ড হলে মিলন-নেই —
    তখন সংশ্লিষ্ট allowlist-এন্ট্রি মুছে ফেলা বাধ্যতামূলক (stale জমা নিষিদ্ধ)।"""
    stale_entries = []
    for rel, needle in _OWNER_LANE_PENDING:
        path = REPO_ROOT / rel
        if not path.exists():
            stale_entries.append(f"{rel} (ফাইল নেই)")
            continue
        if needle not in path.read_text(encoding="utf-8", errors="replace"):
            stale_entries.append(f"{rel} (needle আর নেই — fix ল্যান্ডেড, এন্ট্রি মুছো)")
    assert not stale_entries, (
        "#1485 অনুসারে এই owner-lane parity-fix গুলো .github/-তে ল্যান্ড হয়েছে —\n"
        "_OWNER_LANE_PENDING থেকে এন্ট্রি সরিয়ে ratchet শক্ত করো:\n" + "\n".join(stale_entries)
    )
