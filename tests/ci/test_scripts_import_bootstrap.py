"""scripts/ci standalone-import bootstrap guard — ops-maintenance auto-PR crash class.

বাংলা: `python3 scripts/ci/<x>.py` সরাসরি-রানে sys.path[0] হয় scripts/ci — repo-root
না-থাকলে `from scripts.ci...` ইমপোর্ট ModuleNotFoundError। Live প্রমাণ (2026-12-01):
"Apply admin rule proposals from Supabase (Auto-PR)" জব ক্র্যাশ।

চুক্তি (single-path, boundary-guard-নির্দেশিত):
  ১. bootstrap-এর একমাত্র SSOT = scripts/ci/_repo_bootstrap.py — import-সাইড-ইফেক্ট;
  ২. যে-কোনো scripts/ci মডিউলে top-level `scripts.*`-import থাকলে অবশ্যই
     `import _repo_bootstrap` আগে থাকতে হবে — ইনলাইন-ব্লক কপি নিষিদ্ধ
     (detect_new_duplicates-র‌্যাচেট ইনলাইন-কপিকে ব্লক করে, লাইভ-প্রমাণিত);
  ৩. কেবল _repo_bootstrap.py-ই repo-root গণনা (_REPO_ROOT) সংজ্ঞায়িত করতে পারে।
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CI_DIR = ROOT / "scripts" / "ci"

_IMPORT_RE = re.compile(r"^(?:from|import)\s+scripts\.", re.MULTILINE)
_BOOTSTRAP_MODULE = "_repo_bootstrap.py"


def test_every_scripts_importing_module_uses_shared_bootstrap() -> None:
    """scripts.*-import করলে শেয়ার্ড হেল্পার-ইমপোর্ট বাধ্যতামূলক — ইনলাইন-কপি নয়।"""
    offenders: list[str] = []
    for path in sorted(CI_DIR.glob("*.py")):
        src = path.read_text(encoding="utf-8")
        if not _IMPORT_RE.search(src):
            continue
        if "import _repo_bootstrap" not in src:
            offenders.append(path.name)
    assert not offenders, (
        "সরাসরি-রানে ব্যর্থ হবে — `import _repo_bootstrap` (single-path) যোগ করো: "
        + ", ".join(offenders)
        + " (class: ops-maintenance auto-PR crash, run 46741281182)"
    )


def test_bootstrap_helper_is_the_only_repo_root_definer_for_importers() -> None:
    """scripts.*-importকারী মডিউলে ইনলাইন _REPO_ROOT নিষিদ্ধ — শেয়ার্ড হেল্পার-ই পথ।

    (non-importer-গুলোর নিজস্ব root-ব্যবহার — যেমন check_hardcoded_deployment_config —
    স্বাধীন-উদ্দেশ্য, এই-শ্রেণির বাইরে।)
    """
    helper = CI_DIR / _BOOTSTRAP_MODULE
    assert helper.exists(), "scripts/ci/_repo_bootstrap.py অনুপস্থিত — bootstrap-SSOT"
    for path in sorted(CI_DIR.glob("*.py")):
        if path.name == _BOOTSTRAP_MODULE:
            continue
        src = path.read_text(encoding="utf-8")
        if not _IMPORT_RE.search(src):
            continue
        assert "_REPO_ROOT" not in src, (
            f"{path.name}: ইনলাইন _REPO_ROOT-ব্লক = ডুপ্লিকেশন-শ্রেণি — শেয়ার্ড হেল্পার ব্যবহার করো"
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
        assert "import _repo_bootstrap" in path.read_text(encoding="utf-8"), (
            f"{name}: shared bootstrap-import অনুপস্থিত"
        )


def test_guard_itself_is_wired_into_ci() -> None:
    """এই গার্ড পাইপলাইনের উভয় pytest-টিয়ারে ওয়্যার্ড-আছে কি না (#116-শ্রেণি)।"""
    raw = (ROOT / ".github" / "workflows" / "unified-pipeline.yml").read_text(encoding="utf-8")
    assert raw.count("tests/ci/test_scripts_import_bootstrap.py") >= 2, (
        "গার্ড-টেস্ট অবশ্যই unified-pipeline.yml-এর pytest-লিস্টে (উভয় টিয়ার) যুক্ত থাকবে"
    )
