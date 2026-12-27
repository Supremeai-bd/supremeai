"""tests/ci/test_manifest_parity_helpers.py — অডিট ২০২৬-১২-০৯ (P0-১) পার্সার-লজিক।

বাংলা: PR #1994-এর ফরম্যাটার-ধাপে `manifest_parity_guard.py`-এর পার্সার ও
অঘোষিত-আমদানি স্ক্যানার আলাদা মডিউলে (`ops/ci/manifest_parity_helpers.py`)
সরানো হয়, যাতে গার্ড-ফাইল নতুন-কোড-বাজেটে (`new_code_budget_guard`) ধরে।
সরানোর পর `test_parity_guard` ঠিকই ধরেছিল: নতুন লজিক-ফাইলের নিজস্ব টেস্ট-প্রমাণ
নেই। এই ফাইলটি সেই প্রমাণ — আর এর বিষয়বস্তুও সার্থক, কারণ এখানকার ফাংশনগুলোই
"ভুল-নীরব স্ক্যান" ঘটাতে পারে (একবার ঘটেছিল: `Depends(...)`-এর ভেতরের নাম না পড়ে
৩০টি রুট অদৃশ্য হয়ে গিয়েছিল)।

চুক্তি:
  * dash ↔ underscore নরমালাইজেশন (PyPI নাম বনাম import নাম);
  * poetry-রেঞ্জ (caret/tilde/range/exact) সঠিকভাবে যাচাই;
  * তিন ধরনের ম্যানিফেস্ট-ফরম্যাট (lock / requirements.txt / pyproject) পার্স;
  * `conftest.py` ও stdlib কখনো "অঘোষিত" নয়।
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ops" / "ci"))

helpers = pytest.importorskip("manifest_parity_helpers")


# ── নাম-নরমালাইজেশন ──────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("dist", "expected_head"),
    [
        ("sse-starlette", "sse_starlette"),
        ("prometheus-client", "prometheus_client"),
        ("sentry-sdk", "sentry_sdk"),
        ("pygithub", "github"),
        ("psycopg2-binary", "psycopg2"),
        ("google-cloud-storage", "google.cloud.storage"),
        ("python-dotenv", "dotenv"),
        ("pillow", "PIL"),
        ("beautifulsoup4", "bs4"),
        ("pyyaml", "yaml"),
    ],
)
def test_dist_to_import_maps_real_world_aliases(dist, expected_head):
    """লক-এ distribution নাম আর কোডে import নাম আলাদা — alias ম্যাপ ঠিক হতে হবে।

    এই ম্যাপিং ভুল হলেই "ঘোষিত প্যাকেজ অঘোষিত" দেখায় (আমাদের প্রথম রানে ঠিক
    এটাই হয়েছিল: `pygithub` poetry-তে আছে, তবু `github` অঘোষিত দেখাচ্ছিল)।
    """
    assert helpers.DIST_TO_IMPORT[dist] == expected_head


def test_import_names_for_strips_submodules_and_normalises_case():
    """`google.cloud.storage` → শীর্ষ-নাম `google`; হাইফেন → আন্ডারস্কোর।"""
    mapping = helpers.import_names_for({"google-cloud-storage", "sse-starlette"})
    assert mapping["google-cloud-storage"] == "google"
    assert mapping["sse-starlette"] == "sse_starlette"


# ── ভার্সন-রেঞ্জ ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("spec", "version", "expected"),
    [
        ("^1.2.3", "1.9.9", True),
        ("^1.2.3", "2.0.0", False),
        ("^0.120.0", "0.120.5", True),
        ("^0.120.0", "2.10.0", False),  # আসল ড্রিফট: anthropic
        ("~1.4.2", "1.4.9", True),
        ("~1.4.2", "1.5.0", False),
        (">=1.84.0,<2.0.0", "1.90.0", True),
        (">=1.84.0,<2.0.0", "2.1.0", False),
        ("==2.4.0", "2.4.0", True),
        ("==2.4.0", "2.4.1", False),
        ("*", "0.0.1", True),
    ],
)
def test_satisfies_handles_poetry_range_forms(spec, version, expected):
    assert helpers.satisfies(spec, version) is expected


# ── ম্যানিফেস্ট পার্সার ─────────────────────────────────────────────────────


def test_parse_lock_reads_pins_and_import_names(tmp_path):
    lock = tmp_path / "requirements.lock"
    lock.write_text(
        "# মন্তব্য\n"
        "fastapi==0.165.0\n"
        "sse-starlette==3.7.0\n"
        "psycopg2-binary==2.9.9  # inline comment\n",
        encoding="utf-8",
    )
    pins, _imports = helpers.parse_lock(lock)
    assert pins["fastapi"] == "0.165.0"
    assert pins["sse-starlette"] == "3.7.0"
    assert pins["psycopg2-binary"] == "2.9.9"


def test_parse_requirements_txt_ignores_comments_and_flags(tmp_path):
    req = tmp_path / "requirements.txt"
    req.write_text(
        "-r other.txt\n"
        "fastapi>=0.115.0\n"
        "# পুরো লাইন মন্তব্য\n"
        "httpx[http2]>=0.27  # ইনলাইন মন্তব্য\n",
        encoding="utf-8",
    )
    names = helpers.parse_requirements_txt(req)
    assert "fastapi" in names
    assert "httpx" in names
    assert not any(n.startswith("#") for n in names)


def test_parse_pyproject_reads_poetry_dependency_ranges(tmp_path):
    toml = tmp_path / "pyproject.toml"
    toml.write_text(
        '[tool.poetry.dependencies]\n'
        'python = "^3.11"\n'
        'fastapi = "^0.136"\n'
        'sentry-sdk = {extras = ["fastapi"], version = "^2.21.0"}\n',
        encoding="utf-8",
    )
    deps = helpers.parse_pyproject(toml)
    assert deps["fastapi"] == "^0.136"
    assert deps["sentry-sdk"] == "^2.21.0"
    assert "python" not in deps  # ইন্টারপ্রিটার-পিন, প্যাকেজ নয়


# ── অঘোষিত-আমদানি স্ক্যানার ────────────────────────────────────────────────


def test_scan_undeclared_skips_stdlib_and_conftest(tmp_path):
    pkg = tmp_path / "apps" / "core" / "mod"
    pkg.mkdir(parents=True)
    (pkg / "app.py").write_text(
        "import json\nimport fastapi\nimport security_policy\nimport mysterypkg\n",
        encoding="utf-8",
    )
    (pkg / "conftest.py").write_text("import pytest\n", encoding="utf-8")

    found = helpers.scan_undeclared(
        tmp_path, {"fastapi"}, set(sys.stdlib_module_names)
    )
    assert "mysterypkg" in found
    assert "json" not in found  # stdlib
    assert "pytest" not in found  # conftest-এ pytest স্বাভাবিক
    assert "fastapi" not in found  # ঘোষিত
    assert "security_policy" not in found  # isolated Brain image-এর local flat module


def test_scan_undeclared_reports_every_importing_file(tmp_path):
    """একই অঘোষিত প্যাকেজ ৩ ফাইলে → ৩টি ফাইলই রিপোর্টে আসবে (ডিবাগের জন্য)।"""
    pkg = tmp_path / "apps" / "core"
    pkg.mkdir(parents=True)
    for i in range(3):
        (pkg / f"m{i}.py").write_text("import ghostpkg\n", encoding="utf-8")
    found = helpers.scan_undeclared(tmp_path, set(), set(sys.stdlib_module_names))
    assert len(found["ghostpkg"]) == 3


# ── ইন্টারপ্রিটার-নিরপেক্ষতা ও ফিক্সচার (২০২৬-১২-১০) ────────────────────────


def test_removed_in_312_modules_never_count_as_stdlib(tmp_path):
    """বাংলা: 3.11 হোস্টে `imp` stdlib, 3.12-এ নয় — রায় দুটোতে এক হতে হবে।

    আগে গার্ড `sys.stdlib_module_names` দেখত, তাই 3.11 লোকালে `import imp` চুপচাপ
    pass করত আর CI-তে (3.12) লাল হতো। এখন `REMOVED_IN_312` আগে যাচাই হয়।
    """
    pkg = tmp_path / "apps" / "core"
    pkg.mkdir(parents=True)
    (pkg / "legacy.py").write_text("import imp\n", encoding="utf-8")
    for stdlib in (set(sys.stdlib_module_names), set(sys.stdlib_module_names) - helpers.REMOVED_IN_312):
        found = helpers.scan_undeclared(tmp_path, set(), stdlib)
        assert found.get("imp") == ["apps/core/legacy.py"], f"stdlib={len(stdlib)}"


def test_sample_buggy_fixture_is_excluded_but_can_be_re_included(tmp_path):
    """বাংলা: টিচিং ফিক্সচার বাদ (ডিফল্ট), কিন্তু `exclude` দিয়ে ফেরানো যায়।"""
    example = tmp_path / "apps" / "core" / "examples" / "sample_buggy.py"
    example.parent.mkdir(parents=True)
    example.write_text("import imp\nimport stillghost\n", encoding="utf-8")
    assert helpers.scan_undeclared(tmp_path, set(), set()) == {}
    opt_in = helpers.scan_undeclared(tmp_path, set(), set(), exclude=set())
    assert set(opt_in) == {"imp", "stillghost"}


# ── stdlib-only ভার্সন-তুলনা (২০২৬-১২-১০) ──────────────────────────────────


def test_downgrade_detection_is_numeric_not_lexicographic():
    """বাংলা: `0.9` vs `0.10` — স্ট্রিং-তুলনা ভুল করত; tuple-তুলনা ঠিক।"""
    assert helpers.is_downgrade("0.10", "0.9") is True
    assert helpers.is_downgrade("0.9", "0.10") is False
    assert helpers.is_downgrade("9.2.1", "9.1.4") is True   # আসল ঘটনা: tenacity
    assert helpers.is_downgrade("2.0.0", "1.9.9") is True
    assert helpers.is_downgrade("1.2", "1.2.0") is False     # সমান, ডাউনগ্রেড নয়
    assert helpers.is_downgrade("1.0.0", "1.0.1") is False


@pytest.mark.parametrize("old,new", [("1.0.0rc1", "0.9"), ("dev", "1.0"), ("1.0.0", "unknown")])
def test_unparseable_versions_never_claim_a_downgrade(old, new):
    """বাংলা: বোঝা না গেলে রায় দিই না — ভুল করে লাল নয়।"""
    assert helpers.is_downgrade(old, new) is False


def test_guard_imports_without_third_party_packages():
    """বাংলা: CI-তে এই গার্ড guard-dependency ইনস্টলের **আগে** চলে।

    `packaging` import থাকায় CI-তে `ModuleNotFoundError` হতো (লোকাল venv-এ সবুজ)।
    এখন `-S` (site-packages বাদ) দিয়ে চালালেও চলতে হবে — তাই প্রমাণটি এখানেই।
    """
    result = subprocess.run(
        [sys.executable, "-S", str(ROOT / "ops/ci/manifest_parity_guard.py"), "--check"],
        cwd=ROOT, text=True, capture_output=True, timeout=120,
        env={**os.environ, "PYTHONPATH": ""},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ModuleNotFoundError" not in result.stderr
