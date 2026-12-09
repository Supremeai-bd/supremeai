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
import subprocess
import sys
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


def test_ci_modules_do_not_shadow_the_python_standard_library() -> None:
    """বাংলা মন্তব্য: সরাসরি CLI ও pytest import-order-এ stdlib shadow নিষিদ্ধ।"""
    names = {path.stem for path in CI_DIR.glob("*.py")}
    names.update(path.name for path in CI_DIR.iterdir()
                 if path.is_dir() and (path / "__init__.py").is_file())
    assert not (collisions := names & sys.stdlib_module_names), (
        f"scripts/ci stdlib shadow: {sorted(collisions)} — প্যাকেজ/মডিউলের নাম বদলাও"
    )


def test_fresh_process_resolves_stdlib_secrets_from_ci_directory() -> None:
    """বাংলা মন্তব্য: pytest-এর আগেই cache হওয়া secrets যেন বাগ ঢাকতে না পারে।"""
    result = subprocess.run(
        [sys.executable, "-c",
         "from secrets import token_hex, token_urlsafe; "
         "assert len(token_hex(8)) == 16; assert token_urlsafe(8)"],
        cwd=CI_DIR, capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_gateway_key_cli_help_works_outside_repository(tmp_path) -> None:
    """বাংলা মন্তব্য: --help কোনো key লেখে না; বাস্তব direct-run import যাচাই করে।"""
    result = subprocess.run(
        [sys.executable, str(CI_DIR / "generate_gateway_keys.py"), "--help"],
        cwd=tmp_path, capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Generate SupremeAI gateway client keys" in result.stdout
    assert list(tmp_path.iterdir()) == []


def test_bootstrap_promotes_checkout_root_ahead_of_existing_pythonpath(tmp_path) -> None:
    """বাংলা: root তালিকায় থাকলেও hostile package-কে অগ্রাধিকার দেওয়া যাবে না।"""
    import os

    hostile = tmp_path / "hostile"
    package = hostile / "scripts" / "ci"
    package.mkdir(parents=True)
    (package.parent / "__init__.py").touch()
    (package / "__init__.py").touch()
    (package / "gemini_embedding.py").write_text('raise RuntimeError("UNTRUSTED_PACKAGE")\n')
    core = hostile / "core"
    core.mkdir()
    (core / "__init__.py").write_text('raise RuntimeError("UNTRUSTED_PACKAGE")\n')
    env = {**os.environ, "PYTHONPATH": f"{hostile}{os.pathsep}{ROOT}"}
    for script in ("ingest_pr_knowledge.py", "kaggle_learning_bridge.py"):
        result = subprocess.run([sys.executable, str(CI_DIR / script), "--help"], cwd=tmp_path,
                                env=env, capture_output=True, text=True, timeout=30, check=False)
        assert result.returncode == 0, result.stdout + result.stderr
        assert "UNTRUSTED_PACKAGE" not in result.stderr


def test_kaggle_standalone_imports_without_pythonpath(tmp_path) -> None:
    """বাংলা: self-contained CLI root-কে নিজেই যুক্ত করবে; environment-এর অনুমান নয়।"""
    import os

    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    result = subprocess.run([sys.executable, str(CI_DIR / "kaggle_learning_bridge.py"), "--help"],
                            cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
