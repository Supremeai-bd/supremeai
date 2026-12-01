"""scripts/ci standalone-import bootstrap guard — ops-maintenance auto-PR crash class.

বাংলা: `python3 scripts/ci/<x>.py` সরাসরি-রানে sys.path[0] হয় scripts/ci — repo-root
না-থাকলে `from scripts.ci...` ইমপোর্ট ModuleNotFoundError-সহ ব্যর্থ। Live প্রমাণ
(2026-12-01): "Apply admin rule proposals from Supabase (Auto-PR)" জব — সুপাবেসে
admin-proposal থাকলেই ক্র্যাশ (latent); verify_decision_records/ingest_pr_knowledge/
collect_public_knowledge-ও একই-শ্রেণি। গার্ড: যে-কোনো scripts/ci মডিউলে top-level
`scripts.*`-import থাকলে অবশ্যই repo-root bootstrap থাকতে হবে।
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CI_DIR = ROOT / "scripts" / "ci"

_IMPORT_RE = re.compile(r"^(?:from|import)\s+scripts\.", re.MULTILINE)


def test_every_scripts_ci_module_with_scripts_imports_has_repo_root_bootstrap() -> None:
    offenders: list[str] = []
    for path in sorted(CI_DIR.glob("*.py")):
        src = path.read_text(encoding="utf-8")
        if not _IMPORT_RE.search(src):
            continue
        if "_REPO_ROOT" not in src or "sys.path.insert" not in src:
            offenders.append(path.name)
    assert not offenders, (
        "সরাসরি-রানে ব্যর্থ হবে (repo-root bootstrap নেই): "
        + ", ".join(offenders)
        + " — `_REPO_ROOT` sys.path-বুটস্ট্র্যাপ যোগ করো (class: ops-maintenance auto-PR crash)"
    )


def test_known_standalone_entrypoints_have_bootstrap() -> None:
    """ওয়ার্কফ্লো-ইনভোকেড এন্ট্রিপয়েন্টগুলোর সুনির্দিষ্ট-চেক (নাম-পরিবর্তন-রোধ)।"""
    for name in (
        "apply_agent_rule_proposals.py",
        "collect_public_knowledge.py",
        "ingest_pr_knowledge.py",
        "verify_decision_records.py",
        "promote_decision_record.py",
        "supabase_rest.py",
    ):
        path = CI_DIR / name
        if not path.exists():
            continue
        src = path.read_text(encoding="utf-8")
        assert "_REPO_ROOT" in src, f"{name}: repo-root bootstrap অনুপস্থিত"
        assert "sys.path.insert" in src, f"{name}: sys.path.insert অনুপস্থিত"


def test_guard_itself_is_wired_into_ci() -> None:
    """এই গার্ড পাইপলাইনের উভয় pytest-টিয়ারে ওয়্যার্ড-আছে কি না (#116-শ্রেণি)।"""
    raw = (ROOT / ".github" / "workflows" / "unified-pipeline.yml").read_text(encoding="utf-8")
    assert raw.count("tests/ci/test_scripts_import_bootstrap.py") >= 2, (
        "গার্ড-টেস্ট অবশ্যই unified-pipeline.yml-এর pytest-লিস্টে (উভয় টিয়ার) যুক্ত থাকবে"
    )
