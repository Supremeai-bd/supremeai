#!/usr/bin/env python3
"""tests/ci/test_pytest_filter_parity.py — একই filter-নীতি, দুই config (#2148)।

pipelines-এ পাঁচটি কনফিগ আসলে গোনা যেতে পারে:
    repo-root `pytest.ini`            → mixed-path রান (tests/ + gateway/tests + core/tests)
    `core/pyproject.toml`             → core-only রান (rootdir=core, `--strict-markers`)
    `gateway/pytest.ini`              → gateway-only রান
    `core/`-এর নিচের conftest-গুলো     → সর্বশেষ প্রযোজ্য filter

কেন দুটো আলাদা করতে হয় (মাপা, nightly ratchet #2148):
    `pytest`-এর `locate_config` **আর্গুমেন্ট থেকে উপরে** হাঁটে — তাই
    `core/tests/...` দিয়ে চালানো যেকোনো রান `core/pyproject.toml`-এ থামে, আর
    repo-root `pytest.ini` কখনোই সেই রানে প্রযোজ্য হয় না (`--co` দেখায়
    `configfile: pyproject.toml`)। ফলে ঠিক যেখানে filterwarnings-এ `error` চালু,
    সেখানেই তৃতীয়-পক্ষের সতর্কতা (mcp 1.29 + pydantic-settings 2.16-এর
    `IncompleteFieldDefinitionWarning`) পুরো ফাইল লাল করে দিয়েছিল — ১১৬টি টেস্ট।

চুক্তি (এই ফাইল লক করে):
  ১. দুই config-এই `error` আছে — নিজের deprecation লুকাবে না;
  ২. তৃতীয়-পক্ষের JestKnown-শ্রেণি (mcp/pydantic-settings) **দুই** জায়গায় ignore;
  ৩. module/regex-ফিল্টার যেগুলো আমাদের নিজের স্যুটের জন্যই চাপা (ResourceWarning,
     sqlalchemy SAWarning, pytest-নিজস্ব) দুই জায়গায় দেখা যায় — নাহলে "লোকালে
     সবুজ, CI-তে লাল" (অথবা উল্টো) শ্রেণি ফিরে আসবে;
  ৪. কোনো filter-চিহ্ন **আনইমপোর্টেবল/ভুল ফরম্যাটে** নয় — pytest নীরবে উপেক্ষা
     করে যেত, আর আমরা ভাবতাম সুরক্ষা আছে (এখানেই #2148-এর প্রথম চেষ্টা ব্যর্থ হয়েছিল:
     মেসেজ-ভিত্তিক ignore কাজ করেনি, শ্রেণি-ভিত্তিক করেছিল)।
"""

from __future__ import annotations

import configparser
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ROOT_INI = ROOT / "pytest.ini"
CORE_TOML = ROOT / "apps" / "core" / "pyproject.toml"
GATEWAY_INI = ROOT / "apps" / "gateway" / "pytest.ini"

#: `action:message:category:module:lineno` — action ছাড়া বাকিটা পাইপ-সীমাংক।
_FILTER = re.compile(r"^(?P<action>[a-zA-Z]+)(?::(?P<message>[^:]*))?(?::(?P<category>[^:]*))?")


def _root_filters() -> list[str]:
    cp = configparser.ConfigParser(interpolation=None)
    cp.read(ROOT_INI, encoding="utf-8")
    raw = cp.get("pytest", "filterwarnings", fallback="")
    return [line.strip() for line in raw.splitlines() if line.strip()]


def _core_filters() -> list[str]:
    data = tomllib.loads(CORE_TOML.read_text(encoding="utf-8"))
    return list(data["tool"]["pytest"]["ini_options"].get("filterwarnings", []))


def _gateway_filters() -> list[str]:
    if not GATEWAY_INI.is_file():
        return []
    cp = configparser.ConfigParser(interpolation=None)
    cp.read(GATEWAY_INI, encoding="utf-8")
    raw = cp.get("pytest", "filterwarnings", fallback="")
    return [line.strip() for line in raw.splitlines() if line.strip()]


def _is_non_fatal(filters: list[str], category: str) -> bool:
    """`ignore`/`default` = `error` নয়; `error`-এ শ্রেণিটা ব্যর্থতায় বদলাবে।"""
    return any(
        entry.split(":", 1)[0] in {"ignore", "default"} and category in entry
        for entry in filters
    )

_is_ignored = _is_non_fatal  # backward-compatible alias for the checks below


def test_error_is_on_everywhere():
    """`error` ছাড়া filterwarnings-শৃঙ্খলা অর্থহীন — নিজের deprecation লুকাবে।"""
    for name, filters in {
        "pytest.ini": _root_filters(),
        "apps/core/pyproject.toml": _core_filters(),
    }.items():
        assert filters, f"{name}: filterwarnings নেই"
        assert filters[0] == "error", f"{name}: প্রথম filter 'error' নয়"


def test_third_party_mcp_warning_is_ignored_in_both_configs():
    """মাপা ক্ষতি: FastMCP() ⇒ 116 failed; ignore-এ 117 passed (#2148)।"""
    category = "pydantic_settings.exceptions.IncompleteFieldDefinitionWarning"
    assert _is_non_fatal(_root_filters(), category), "root pytest.ini-তে ignore নেই"
    assert _is_non_fatal(_core_filters(), category), "core/pyproject.toml-এ ignore নেই"


def test_shared_hygiene_filters_do_not_contradict():
    """যে শ্রেণি দুই জায়গায় চাপা, দুই জায়গাতেই চাপা থাকুক (অর্ধেক-সুরক্ষা নয়)।"""
    shared = (
        "ResourceWarning",
        "sqlalchemy.exc.SAWarning",
        "pytest.PytestUnraisableExceptionWarning",
    )
    root, core = _root_filters(), _core_filters()
    for category in shared:
        assert _is_non_fatal(root, category), f"root pytest.ini: {category} ignore/default নেই"
        assert _is_non_fatal(core, category), f"core/pyproject.toml: {category} ignore/default নেই"


def test_every_filter_entry_is_well_formed():
    """pytest খারাপ filter **নীরবে** উপেক্ষা করে — তাই আকার আগেই যাচাই করি।"""
    for name, filters in {
        "pytest.ini": _root_filters(),
        "apps/core/pyproject.toml": _core_filters(),
        "apps/gateway/pytest.ini": _gateway_filters(),
    }.items():
        for entry in filters:
            match = _FILTER.match(entry)
            assert match, f"{name}: filter আকারহীন: {entry!r}"
            action = match.group("action")
            assert action in {
                "default", "error", "ignore", "always", "all", "module", "once",
            }, f"{name}: অজানা action: {entry!r}"
            # বাংলা: category অংশ থাকলে সেটা importable হতে হবে — অন্যথায় pytest
            # সেটিকে অজানা শ্রেণি ভেবে ফিল্টারটা প্রয়োগই করবে না (নীরব ফাঁক)।
            category = match.group("category") or ""
            module_part = entry.split(category, 1)[-1].lstrip(":") if category else ""
            if category and "Warning" in category and module_part and module_part != "*":
                module = module_part.split(":")[0]
                head = module.split(".")[0]
                # বাংলা: `cv2`/`google`-এর মতো অপশনাল প্যাকেজ এই checkout-এ না-ও
                # থাকতে পারে — সেটা filter-এর দোষ নয়। শুধু **টাইপো-সদৃশ** অজানা
                # শ্রেণি ধরব: `pydantic_settings...`, `pytest.*`, `sqlalchemy.*` যেগুলো
                # ঘোষণা করা মানেই সেখানে থাকা উচিত।
                must_resolve = if_must = module.startswith(("pytest.", "pydantic", "sqlalchemy.", "pydantic_settings"))
                if must_resolve:
                    import importlib.util

                    assert importlib.util.find_spec(module if not module.endswith(".*")
                                                    else module[:-2]) is not None, (
                        f"{name}: filter-শ্রেণি import করা যায় না ({module!r}) — "
                        f"pytest নীরবে অগ্রাহ্য করবে: {entry!r}"
                    )


def test_the_two_configs_agree_on_the_shared_policy():
    """দুই config-এর filter-তালিকা **হুবহু** এক থাকুক — যেকোনো একপাক্ষিক বদল drift।

    বাংলা: রান কোথা থেকে শুরু হচ্ছে তার ওপর নির্ভর করে কে জেতে (আর্গুমেন্ট থেকে
    উপরে হাঁটা `locate_config`), তাই দুটো তালিকা আলাদা হলে `core/`-র রান আর
    repo-র রান ভিন্ন নিয়মে চলে — ঠিক সেই ফাঁকেই #2148-এর ১১৬টি লাল জন্মেছিল।
    নতুন filter যোগ করলে **দুই** জায়গায় যোগ করতে হবে; এই টেস্ট সেটাই মনে করায়।
    """
    root, core = set(_root_filters()), set(_core_filters())
    assert root == core, (
        "pytest.ini আর core/pyproject.toml-এর filterwarnings আলাদা হয়ে গেছে — "
        f"শুধু root-এ: {sorted(root - core)}; শুধু core-তে: {sorted(core - root)}"
    )


def test_missing_filter_module_is_not_config_fatal(tmp_path):
    """শ্রেণি-ভিত্তিক filter-এর module না থাকলেও **কনফিগ** যেন না ফাটে (#2148 ফাঁদ-২)।

    কেন দরকার (CI-তে মাপা, ২০২৬-১২-১১): Tier-1 Fast Safety Gate-এর semgrep step
    একটা আলাদা minimal venv বানিয়ে pytest চালায় — সেখানে `sqlalchemy` নেই।
    pytest তখন `PytestConfigWarning` তোলে ("Failed to import filter module"), আর
    `filterwarnings`-এর প্রথম `error` সেটাকে config-স্তরেই INTERNALERROR বানাত:
    কোনো টেস্টই চলত না, শুধু লাল। এখানে `sqlalchemy` import-কে **জোর করে** ব্যর্থ
    করা হয় (একটা সাবপ্রসেসে, যাতে এই স্যুট নিজে দূষিত না হয়) এবং আশা করা হয়:
    কনফিগ লোড হয়, টেস্ট রান হয়।
    """
    import subprocess
    import sys
    import textwrap

    proj = tmp_path / "proj"
    (proj / "stub" / "sqlalchemy").mkdir(parents=True)
    # বাংলা: ``sqlalchemy`` থাকা সত্ত্বেও import ব্যর্থ — CI-র minimal venv-এর নকল।
    (proj / "stub" / "sqlalchemy" / "__init__.py").write_text(
        'raise ImportError("simulated: filter module absent in the minimal CI venv")\n',
        encoding="utf-8",
    )
    (proj / "test_trivial.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    (proj / "pytest.ini").write_text(ROOT_INI.read_text(encoding="utf-8"), encoding="utf-8")

    completed = subprocess.run(  # nosec B603 - same interpreter, fixed argv, temp dir
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=proj,
        env={
            "PATH": "/usr/bin:/bin",
            "PYTHONPATH": str(proj / "stub"),
            "PYTHONHOME": "",
            "PYTHONDONTWRITEBYTECODE": "1",
        },
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert completed.returncode == 0, textwrap.dedent(
        f"""
        filter-শ্রেণির module না থাকলে config-ই ফেটে যাচ্ছে (CI-র minimal venv-এ
        ঠিক এটাই ঘটে — Tier-1 Fast Safety Gate লাল, কোনো টেস্ট চালানোর আগেই)।
        stdout:
        {completed.stdout[-3000:]}
        stderr:
        {completed.stderr[-3000:]}
        """
    )
    assert "1 passed" in completed.stdout, completed.stdout[-2000:]
