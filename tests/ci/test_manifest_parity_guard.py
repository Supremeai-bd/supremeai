"""tests/ci/test_manifest_parity_guard.py — অডিট ২০২৬-১২-০৯ (P0-১) র্যাচেট গার্ড।

বাংলা: প্রোডাকশন ইমেজ শুধু `apps/core/requirements.lock` ইনস্টল করে, অথচ ডিপেন্ডেন্সি
ঘোষিত হয় তিন ফাইলে (requirements.txt / requirements.lock / pyproject.toml)। তিনটে
আলাদা জগৎ হয়ে যাওয়ায় ৪৫টি poetry-ডিপ ইমেজে অনুপস্থিত ছিল এবং ৩টি রাউটার নীরবে
ড্রপ করেছিল। এই টেস্ট গার্ডের চুক্তি পিন করে:

1. poetry-তে থাকা অথচ lock-এ নেই → ব্যর্থ (ইমেজে থাকবে না)।
2. lock-পিন poetry-র রেঞ্জ ভাঙলে → ব্যর্থ।
3. কোডে আমদানি করা কিন্তু কোথাও ঘোষিত নয় → ব্যর্থ, যদি baseline-এ স্বীকৃত না থাকে।
4. baseline কেবল ঋণ কমাতে দেয় — নতুন নাম যোগ হলে গার্ড লাল।
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "ops" / "ci" / "manifest_parity_guard.py"
BASELINE = ROOT / "config" / "ci" / "undeclared-deps-baseline.json"


def _load():
    spec = importlib.util.spec_from_file_location("manifest_parity_guard_audit", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    # dataclass ডেকোরেটর নিজের মডিউল sys.modules-এ খোঁজে — আগে রেজিস্টার করি।
    sys.modules.setdefault("manifest_parity_guard_audit", module)
    spec.loader.exec_module(module)
    return module


guard = _load()


def _repo_tree(
    tmp_path: Path, *, lock: str, txt: str, pyproject: str, code: str
) -> Path:
    core = tmp_path / "apps" / "core"
    core.mkdir(parents=True)
    (core / "requirements.lock").write_text(lock, encoding="utf-8")
    (core / "requirements.txt").write_text(txt, encoding="utf-8")
    (core / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    pkg = core / "pkg"
    pkg.mkdir()
    (pkg / "mod.py").write_text(code, encoding="utf-8")
    return tmp_path


# ── চুক্তি ১: lock ↔ poetry সমতা ────────────────────────────────────────────


def test_dependency_missing_from_lock_is_reported(tmp_path):
    """Given poetry-তে `unlisted` আছে কিন্তু lock-এ নেই
    When গার্ড চলে
    Then `unlisted` lock-ফাঁক হিসেবে ধরা পড়ে — কারণ ইমেজে সেটি থাকবে না।"""
    root = _repo_tree(
        tmp_path,
        lock="fastapi==1.0.0\n",
        txt="fastapi>=1.0\n",
        pyproject='[tool.poetry.dependencies]\nfastapi = "^1.0"\nunlisted = "^2.0"\n',
        code="import fastapi\n",
    )
    v = guard.evaluate(root, baseline_path=root / "absent.json")
    assert v.missing_from_lock == ["unlisted"]


def test_version_outside_poetry_range_is_reported(tmp_path):
    """Given poetry `^0.120` কিন্তু lock `==2.10.0` (মেজর ড্রিফট)
    When গার্ড চলে
    Then ভার্সন-সাংঘর্ষিক হিসেবে ধরা পড়ে — poetry-র চুক্তি ভাঙা পিন।"""
    root = _repo_tree(
        tmp_path,
        lock="anthropic==2.10.0\n",
        txt="anthropic>=0.120\n",
        pyproject='[tool.poetry.dependencies]\nanthropic = "^0.120.0"\n',
        code="import anthropic\n",
    )
    v = guard.evaluate(root, baseline_path=root / "absent.json")
    assert len(v.version_conflicts) == 1
    assert v.version_conflicts[0].startswith("anthropic:")


def test_consistent_manifests_pass(tmp_path):
    """Given তিন ম্যানিফেস্ট ও আমদানি সব মিলে আছে
    When গার্ড চলে
    Then কোনো লঙ্ঘন নেই।"""
    root = _repo_tree(
        tmp_path,
        lock="fastapi==1.2.3\n",
        txt="fastapi>=1.2\n",
        pyproject='[tool.poetry.dependencies]\nfastapi = "^1.2.0"\n',
        code="import fastapi\n",
    )
    v = guard.evaluate(root, baseline_path=root / "absent.json")
    assert v.total == 0


# ── চুক্তি ২: অঘোষিত আমদানি র্যাচেট ─────────────────────────────────────────


def test_undeclared_import_fails_without_baseline_entry(tmp_path):
    """Given কোড `mysterypkg` আমদানি করে যা কোনো ম্যানিফেস্টে নেই
    When baseline-এ সেটি স্বীকৃত নয়
    Then গার্ড ব্যর্থ হয়।"""
    root = _repo_tree(
        tmp_path,
        lock="fastapi==1.0.0\n",
        txt="fastapi>=1.0\n",
        pyproject='[tool.poetry.dependencies]\nfastapi = "^1.0"\n',
        code="import fastapi\nimport mysterypkg\n",
    )
    v = guard.evaluate(root, baseline_path=root / "absent.json")
    assert "mysterypkg" in v.undeclared_imports


def test_baseline_acknowledgement_silences_known_debt(tmp_path):
    """Given একই অঘোষিত আমদানি কিন্তু baseline-এ স্বীকৃত
    When গার্ড চলে
    Then পাস করে (ঋণ স্বীকৃত, নতুন কিছু নয়)।"""
    root = _repo_tree(
        tmp_path,
        lock="fastapi==1.0.0\n",
        txt="fastapi>=1.0\n",
        pyproject='[tool.poetry.dependencies]\nfastapi = "^1.0"\n',
        code="import mysterypkg\n",
    )
    baseline = root / "baseline.json"
    baseline.write_text(
        json.dumps({"undeclared_imports": ["mysterypkg"]}), encoding="utf-8"
    )
    v = guard.evaluate(root, baseline_path=baseline)
    assert v.undeclared_imports == {}


def test_baseline_cannot_hide_a_poetry_lock_gap(tmp_path):
    """Given baseline-এ `unlisted` স্বীকৃত নয়
    When poetry-তে সেটি আছে কিন্তু lock-এ নেই
    Then গার্ড এখনো ব্যর্থ — ঋণ-তালিকা lock-ফাঁক ঢাকতে পারবে না।"""
    root = _repo_tree(
        tmp_path,
        lock="fastapi==1.0.0\n",
        txt="fastapi>=1.0\n",
        pyproject='[tool.poetry.dependencies]\nfastapi = "^1.0"\nunlisted = "^2.0"\n',
        code="import fastapi\n",
    )
    baseline = root / "baseline.json"
    baseline.write_text(
        json.dumps({"undeclared_imports": ["unlisted"]}), encoding="utf-8"
    )
    v = guard.evaluate(root, baseline_path=baseline)
    assert v.missing_from_lock == ["unlisted"]


def test_stdlib_and_conftest_never_flagged(tmp_path):
    """Given কোডে stdlib (`json`) আর conftest-এ `pytest`
    When গার্ড চলে
    Then কোনোটাই অঘোষিত হিসেবে চিহ্নিত হয় না।"""
    root = _repo_tree(
        tmp_path,
        lock="fastapi==1.0.0\n",
        txt="fastapi>=1.0\n",
        pyproject='[tool.poetry.dependencies]\nfastapi = "^1.0"\n',
        code="import json\n",
    )
    (root / "apps" / "core" / "pkg" / "conftest.py").write_text(
        "import pytest\n", encoding="utf-8"
    )
    v = guard.evaluate(root, baseline_path=root / "absent.json")
    assert "json" not in v.undeclared_imports
    assert "pytest" not in v.undeclared_imports


# ── চুক্তি ৩: কমিট করা baseline ও রেপোর সত্যতা ──────────────────────────────


def test_self_test_passes():
    """গার্ডের নিজের যুক্তি (রেঞ্জ-পার্সিং, স্ক্যান) ফিক্সচারে সবুজ।"""
    assert guard.self_test() == 0


def test_committed_baseline_is_valid_json_and_declares_its_limits():
    """কমিট করা baseline বৈধ JSON, আর `_meta`-তে উদ্দেশ্য ও পুনর্গঠনের কমান্ড আছে —
    নইলে ভবিষ্যতের কেউ এটাকে "অনুমোদিত" ভেবে ভুল করবে।"""
    data = json.loads(BASELINE.read_text(encoding="utf-8"))
    assert isinstance(data.get("undeclared_imports"), list)
    assert "--write-baseline" in data["_meta"]["regenerate"]
    assert data["undeclared_imports"] == sorted(data["undeclared_imports"])


def test_repo_manifests_are_currently_consistent():
    """রেপোর বর্তমান অবস্থা গার্ড-নিয়ম মেনে চলে (নাহলে এই PR-ই লাল হতো)।"""
    v = guard.evaluate(ROOT)
    assert v.total == 0, (
        f"manifest parity লঙ্ঘন: missing={v.missing_from_lock}, "
        f"conflicts={v.version_conflicts}, undeclared={sorted(v.undeclared_imports)}"
    )


@pytest.mark.parametrize(
    ("spec", "version", "expected"),
    [
        ("^1.2.3", "1.2.9", True),
        ("^1.2.3", "2.0.0", False),
        ("^0.120.0", "2.10.0", False),
        ("^0.7.3", "0.8.0", False),
        (">=1.84.0,<2.0.0", "1.90.0", True),
        (">=1.84.0,<2.0.0", "2.1.0", False),
        ("*", "0.0.1", True),
        ("==2.0.0", "2.0.1", False),
    ],
)
def test_satisfies_matrix(spec, version, expected):
    """poetry-রেঞ্জ ম্যাট্রিক্স — ড্রিফট শনাক্তকরণের মূল ভিত্তি।"""
    assert guard.satisfies(spec, version) is expected


# ── P0-১ সমাপ্তি: lock-gap বন্ধ ও ডাউনগ্রেড-নিষেধ ────────────────────────────
def test_repo_lock_has_no_missing_gaps_left():
    """২০টি ফাঁক বন্ধ হওয়ার প্রমাণ — baseline-এ আর কোনো missing এন্ট্রি নেই।"""
    data = json.loads(BASELINE.read_text(encoding="utf-8"))
    assert data.get("missing_from_lock") == [], (
        "poetry-তে আছে কিন্তু lock-এ নেই এমন ডিপ আবার যোগ হলে এখানেই ধরা পড়বে"
    )


def test_downgrade_is_never_accepted_through_the_baseline(monkeypatch, tmp_path: Path):
    """রিজেনারেশনের সাইড-এফেক্টে ভার্সন নিচে নামা — baseline মানলেও লাল।

    বাংলা: প্রমাণ ছিল tenacity 9.2.1 → 9.1.4 (pydantic-ai-এর transitive দাবি)।
    কোড `tenacity>=9.2` চায়, তাই এটি নিঃশব্দে এমন ইন্টারপ্রেটার-অবস্থা তৈরি করত
    যেখানে ডিপ্লয় লকে কোডের দাবি অমান্য হয়।
    """
    prev = tmp_path / "previous.lock"
    prev.write_text("tenacity==9.9.9\nfastapi==0.165.0\n", encoding="utf-8")
    monkeypatch.setenv("MANIFEST_PARITY_PREVIOUS_LOCK", str(prev))
    v = guard.evaluate(ROOT)
    assert v.downgrades, "ডাউনগ্রেড ধরা পড়েনি"
    assert any("tenacity" in item for item in v.downgrades)
    assert v.total >= 1


def test_downgrades_are_not_a_baseline_bucket():
    """baseline-এ downgrade লেখার পথ থাকলে গার্ডটি সাজানো হত — কাঠামোতেই নেই।"""
    data = json.loads(BASELINE.read_text(encoding="utf-8"))
    assert "accepted_downgrades" not in data
    assert "downgrades" not in data


def test_no_downgrade_when_nothing_changed(monkeypatch, tmp_path: Path):
    prev = tmp_path / "previous.lock"
    prev.write_text(
        (ROOT / "apps" / "core" / "requirements.lock").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    monkeypatch.setenv("MANIFEST_PARITY_PREVIOUS_LOCK", str(prev))
    v = guard.evaluate(ROOT)
    assert v.downgrades == []


def test_pydantic_ai_is_declared_absent_on_purpose():
    """শূন্য-importer প্যাকেজ ঘোষণা করে রাখলে tenacity-সংঘাত ফিরে আসে।"""
    pyproject = (ROOT / "apps" / "core" / "pyproject.toml").read_text(encoding="utf-8")
    active = [
        line
        for line in pyproject.splitlines()
        if line.strip().startswith("pydantic-ai") and not line.strip().startswith("#")
    ]
    assert active == [], f"pydantic-ai আবার সক্রিয় ঘোষণা: {active}"
