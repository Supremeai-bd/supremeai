#!/usr/bin/env python3
"""manifest_parity_guard.py — তিন ম্যানিফেস্টের সমতা ও অঘোষিত-আমদানি র্যাচেট।

কেন (অডিট ২০২৬-১২-০৯, P0-১):
    প্রোডাকশন Docker ইমেজ শুধু ``core/requirements.lock`` ইনস্টল করে
    (``core/Dockerfile:20-21``), অথচ ডিপেন্ডেন্সি ঘোষিত হয় তিন জায়গায়:

        core/requirements.txt  (৩৭)  ← uv compile-এর সোর্স
        core/requirements.lock (১১১) ← ইমেজ যা ইনস্টল করে
        core/pyproject.toml    (৬০)  ← poetry + Dependabot যেটা পড়ে

    তিনটি আলাদা জগৎ। পরিণাম (প্রমাণিত): ``aiosqlite``, ``bcrypt``, ``mcp``,
    ``psycopg2-binary``, ``google-cloud-*``, ``sentence-transformers`` — এমন
    ৪৫টি poetry-ডিপ lock-এ ছিল না, তাই ইমেজে ছিল না; lock-ভিত্তিক ইমেজে
    সিমুলেট করলে ৩টি রাউটার (unified_memory_api, syncguard, living_engine)
    নীরবে ড্রপ করেছিল, বুট তবু "সফল"। CI ফাঁকটা ঢেকে রাখত হাতে-হাতে
    ``pip install aiosqlite fakeredis mcp`` দিয়ে।

এই গার্ড কী পাহারা দেয়:
    (ক) poetry-তে ঘোষিত প্রতিটি ডিপ ``requirements.lock``-এ থাকতে হবে
        — নইলে ইমেজে সেটি নেই, কোড ভাঙবে।
    (খ) ``requirements.lock``-এ কোনো পিন থাকবে না যা poetry-র ভার্সন-রেঞ্জ
        লঙ্ঘন করে (যেমন ``anthropic ^0.120`` বনাম lock ``==2.10.0``)।
    (গ) কোডে (módulo-লেভেলে বা lazy) আমদানি করা প্রথম-পক্ষ নয় এমন প্রতিটি
        প্যাকেজ হয় lock-এ ঘোষিত, নয়তো ``config/ci/undeclared-deps-baseline.json``
        -এ স্বীকৃত ঋণ হিসেবে থাকতে হবে। নতুন অঘোষিত আমদানি → FAIL (র্যাচেট)।

আচরণ (fail-closed):
    ``--check``     লঙ্ঘন পেলে exit 1।
    ``--self-test`` নিজের ভেতরের যুক্তি যাচাই করে (ফিক্সচার-ভিত্তিক), নেটওয়ার্ক ছোঁয় না।
    ``--write-baseline`` বর্তমান অঘোষিত-আমদানি সেট baseline-এ লেখে (সচেতন ঋণ)।

নকশা-নোট: গার্ডটি PyPI/নেটওয়ার্ক ছোঁয় না — শুধু রেপোর ফাইল পড়ে, তাই CI-তে
সেকেন্ডের মধ্যে চলে আর অফলাইনেও একই ফল দেয়।
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

REQUIREMENTS_LOCK = Path("core/requirements.lock")
REQUIREMENTS_TXT = Path("core/requirements.txt")
PYPROJECT = Path("core/pyproject.toml")
BASELINE = Path("config/ci/undeclared-deps-baseline.json")

#: যে ডিরেক্টরিগুলোর ভেতরের প্যাকেজ শর্ট-নামে (= প্রথম-পক্ষ) আমদানি হয়।
FIRST_PARTY_PACKAGES = {
    "core",
    "api",
    "admin",
    "agents",
    "adaptive_engine",
    "brain",
    "browser",
    "common",
    "config_core",
    "database",
    "errors",
    "external_agents",
    "governance",
    "integration_layer",
    "local_executors",
    "memory",
    "models",
    "monitoring",
    "pyerrorfix",
    "runs",
    "scout",
    "security",
    "services",
    "shared",
    "skills",
    "tools",
    "utils",
    "web_scraper",
    "adapters",
    "browser_agent",
    "card_builder",
    "checkpoint_manager",
    "main",
    "service_container",
    "url_policy",
    "injector",
    "knowledge_squeezer",
    "supremeai_intelligence",
}

#: distribution নাম → import নাম (PyPI মেটাডেটায় যেটা থাকে না)। একক-উৎস।
DIST_TO_IMPORT: dict[str, str] = {
    "pyjwt": "jwt",
    "pyyaml": "yaml",
    "beautifulsoup4": "bs4",
    "pillow": "PIL",
    "python-dotenv": "dotenv",
    "python-dateutil": "dateutil",
    "python-multipart": "multipart",
    "psycopg2-binary": "psycopg2",
    "scikit-learn": "sklearn",
    "opencv-python": "cv2",
    "sentence-transformers": "sentence_transformers",
    "qdrant-client": "qdrant_client",
    "firebase-admin": "firebase_admin",
    "edge-tts": "edge_tts",
    "pymupdf": "fitz",
    "starlette-context": "starlette_context",
    "pydantic-ai": "pydantic_ai",
    "python-docx": "docx",
    "gtts": "gtts",
    "duckduckgo-search": "duckduckgo_search",
    "launchdarkly-server-sdk": "ldclient",
    "google-cloud-storage": "google.cloud.storage",
    "google-cloud-firestore": "google.cloud.firestore",
    "google-cloud-pubsub": "google.cloud.pubsub_v1",
    "google-auth": "google.oauth2",
    "infisical-python": "infisical_client",
    "opentelemetry-api": "opentelemetry",
    "opentelemetry-sdk": "opentelemetry",
    "sentry-sdk": "sentry_sdk",
    "prometheus-client": "prometheus_client",
    "pygithub": "github",
    "redis": "redis",
    "aioredis": "aioredis",
    "stripe": "stripe",
    "celery": "celery",
    "docker": "docker",
    "neo4j": "neo4j",
    "posthog": "posthog",
    "chromadb": "chromadb",
    "reportlab": "reportlab",
    "networkx": "networkx",
    "sympy": "sympy",
    "pandas": "pandas",
    "numpy": "numpy",
    "torch": "torch",
    "mcp": "mcp",
    "playwright": "playwright",
    "bcrypt": "bcrypt",
    "aiosqlite": "aiosqlite",
    "uuid6": "uuid6",
    "langfuse": "langfuse",
    "ddgs": "ddgs",
}

#: রেপোর ভেতরে থাকা ফাইল, কিন্তু প্যাকেজ নয় — আমদানি-স্ক্যানে বাদ।
_NOT_A_PACKAGE = {"conftest", "setup", "main"}


@dataclass
class Violations:
    missing_from_lock: list[str] = field(default_factory=list)
    version_conflicts: list[str] = field(default_factory=list)
    undeclared_imports: dict[str, list[str]] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return (
            len(self.missing_from_lock)
            + len(self.version_conflicts)
            + len(self.undeclared_imports)
        )


# ── পার্সার ────────────────────────────────────────────────────────────────────


def _dist_name(spec: str) -> str:
    """``package[extra]>=1.2 ; marker`` → ``package`` (lowercase, dash-normalised)।"""
    return re.split(r"[=<>!~\[;@\s]", spec.strip(), maxsplit=1)[0].strip().lower().replace(
        "_", "-"
    )


def parse_lock(path: Path) -> tuple[dict[str, str], dict[str, str]]:
    """lock ফাইল থেকে (নাম→ভার্সন, নাম→আমদানি-নাম) ফেরত দেয়।"""
    pins: dict[str, str] = {}
    if not path.is_file():
        return pins, {}
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.split("#")[0].strip()
        if not line or line.startswith("-"):
            continue
        m = re.match(r"^([A-Za-z0-9_.\-]+)==([^\s;]+)", line)
        if m:
            pins[m.group(1).lower().replace("_", "-")] = m.group(2)
    return pins, import_names_for(pins)


def parse_requirements_txt(path: Path) -> set[str]:
    names: set[str] = set()
    if not path.is_file():
        return names
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.split("#")[0].strip()
        if not line or line.startswith("-") or "://" in line:
            continue
        names.add(_dist_name(line))
    return names


def parse_pyproject(path: Path) -> dict[str, str]:
    """poetry-র dependencies + dev-dependencies → {নাম: রেঞ্জ-স্পেক}।"""
    if not path.is_file():
        return {}
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    poetry = data.get("tool", {}).get("poetry", {})
    out: dict[str, str] = {}
    for section in ("dependencies", "dev-dependencies"):
        for name, spec in (poetry.get(section) or {}).items():
            if name.lower() == "python":
                continue
            if isinstance(spec, dict):
                spec = spec.get("version", "*")
            out[name.lower().replace("_", "-")] = str(spec)
    return out


def _parse_version(text: str) -> tuple[int, ...] | None:
    m = re.match(r"^(\d+)(?:\.(\d+))?(?:\.(\d+))?", text)
    if not m:
        return None
    return tuple(int(g) for g in m.groups() if g is not None)


def satisfies(spec: str, version: str) -> bool:
    """poetry-স্টাইল রেঞ্জ (``^``, ``>=x,<y``, ``~=``, ``*``) মেনে চলে কি না।"""
    spec = (spec or "").strip()
    if spec in ("", "*"):
        return True
    v = _parse_version(version)
    if v is None:
        return True  # লোকাল/ভার্সনহীন পিন — রায় দেওয়ার মতো তথ্য নেই

    caret = re.match(r"^\^\s*(\d+(?:\.\d+)*)$", spec)
    if caret:
        low = _parse_version(caret.group(1))
        assert low is not None
        if v[: len(low)] < low:
            return False
        if low[0] > 0:
            return v[0] < low[0] + 1
        if len(low) > 1 and low[1] > 0:
            return v[0] == 0 and v[1] < low[1] + 1
        patch = low[2] if len(low) > 2 else 0
        return v[0] == 0 and v[1] == 0 and (len(v) < 3 or v[2] < patch + 1)

    tilde = re.match(r"^~\s*=?\s*(\d+(?:\.\d+)*)$", spec)
    if tilde:
        low = _parse_version(tilde.group(1))
        assert low is not None
        if v[: len(low)] < low:
            return False
        return v[0] == low[0] and (len(low) < 2 or v[1] == low[1])

    ok = True
    for part in spec.split(","):
        part = part.strip()
        m = re.match(r"^(>=|<=|==|>|<|!=)\s*(\S+)$", part)
        if not m:
            continue
        op, raw = m.groups()
        bound = _parse_version(raw)
        if bound is None:
            continue
        left, right = v[: len(bound)], bound
        if op == ">=" and left < right:
            ok = False
        elif op == "<=" and left > right:
            ok = False
        elif op == ">" and left <= right:
            ok = False
        elif op == "<" and left >= right:
            ok = False
        elif op == "==" and left != right:
            ok = False
        elif op == "!=" and left == right:
            ok = False
    return ok


def import_names_for(dist_names) -> dict[str, str]:
    """distribution নাম → আমদানি করা top-level নাম।

    ``_DIST_IMPORT_OVERRIDES`` সবার আগে (``psycopg2-binary`` → ``psycopg2``,
    ``sse-starlette`` → ``sse_starlette`` ইত্যাদি); তারপর ``DIST_TO_IMPORT``-এর
    ম্যানুয়াল ম্যাপ; নাহলে ডিফল্ট = নাম নিজেই (dash → underscore)।
    """
    mapping: dict[str, str] = {}
    for dist in dist_names:
        target = _DIST_IMPORT_OVERRIDES.get(dist) or DIST_TO_IMPORT.get(dist) or dist
        mapping[dist] = target.split(".")[0]
    return mapping


#: স্পষ্ট ওভাররাইড (সাধারণত খালি) — `DIST_TO_IMPORT`-এর উপরে প্রাধান্য পায়।
_DIST_IMPORT_OVERRIDES: dict[str, str] = {}


# ── আমদানি-স্ক্যান ───────────────────────────────────────────────────────────


def _imports_in_file(path: Path) -> tuple[set[str], set[str]]:
    """(সব আমদানির top-level নাম, মডিউল-লেভেলের top-level নাম)।"""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
    except SyntaxError:
        return set(), set()

    all_heads: set[str] = set()
    module_level: set[str] = set()

    def collect(node: ast.AST, *, module_scope: bool) -> None:
        for child in ast.iter_child_nodes(node):
            nested = module_scope and not isinstance(
                child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
            )
            if isinstance(child, ast.Import):
                for alias in child.names:
                    head = alias.name.split(".")[0]
                    all_heads.add(head)
                    if module_scope:
                        module_level.add(head)
            elif isinstance(child, ast.ImportFrom) and child.level == 0 and child.module:
                head = child.module.split(".")[0]
                all_heads.add(head)
                if module_scope:
                    module_level.add(head)
            collect(child, module_scope=nested)

    collect(tree, module_scope=True)
    return all_heads, module_level


def scan_undeclared(root: Path, declared_import_heads: set[str], stdlib: set[str]):
    """core/ নিচের প্রতিটি আমদানি → কোনটা ঘোষিত নয় (ফাইল-তালিকা সহ)।"""
    undeclared: dict[str, list[str]] = {}
    src = root / "core"
    if not src.is_dir():
        return undeclared
    for path in sorted(src.rglob("*.py")):
        if "tests" in path.parts or "__pycache__" in path.parts:
            continue
        # conftest.py টেস্ট-ইনফ্রা, রানটাইম কোড নয় — pytest/dev-টুলিং ওখানে
        # আমদানি হওয়াটা স্বাভাবিক (আর ইমেজে pytest থাকা উচিতও নয়)।
        if path.name == "conftest.py":
            continue
        heads, _ = _imports_in_file(path)
        for head in sorted(heads):
            if head in stdlib or head in FIRST_PARTY_PACKAGES or head in _NOT_A_PACKAGE:
                continue
            if head.startswith("_"):
                continue
            if head in declared_import_heads:
                continue
            undeclared.setdefault(head, []).append(str(path.relative_to(root)))
    return undeclared


# ── মূল যাচাই ─────────────────────────────────────────────────────────────────


def evaluate(root: Path = REPO_ROOT, baseline_path: Path | None = None) -> Violations:
    violations = Violations()

    lock_pins, _ = parse_lock(root / REQUIREMENTS_LOCK)
    poetry = parse_pyproject(root / PYPROJECT)

    declared_dists = set(lock_pins) | set(poetry)
    declared_import_heads = set(import_names_for(declared_dists).values())
    # requirements.txt-ও ঘোষণা হিসেবে গণ্য (uv compile-এর সোর্স)।
    txt_names = parse_requirements_txt(root / REQUIREMENTS_TXT)
    declared_import_heads |= set(import_names_for(txt_names).values())

    # স্বীকৃত ঋণ আগে পড়ি — নাহলে প্রতিটি রান পুরো তালিকা আবার রিপোর্ট করবে।
    baseline_file = baseline_path or (root / BASELINE)
    acknowledged: set[str] = set()
    accepted_missing: set[str] = set()
    accepted_conflicts: set[str] = set()
    if baseline_file.is_file():
        data = json.loads(baseline_file.read_text(encoding="utf-8"))
        acknowledged = {str(x) for x in data.get("undeclared_imports", [])}
        accepted_missing = {str(x) for x in data.get("missing_from_lock", [])}
        accepted_conflicts = {str(x) for x in data.get("accepted_version_conflicts", [])}

    for dist, spec in sorted(poetry.items()):
        if dist not in lock_pins:
            if dist not in accepted_missing:
                violations.missing_from_lock.append(dist)
        elif not satisfies(spec, lock_pins[dist]):
            conflict = f"{dist}: poetry {spec} vs lock =={lock_pins[dist]}"
            if conflict not in accepted_conflicts:
                violations.version_conflicts.append(conflict)

    undeclared = scan_undeclared(root, declared_import_heads, set(sys.stdlib_module_names))
    violations.undeclared_imports = {
        name: files for name, files in undeclared.items() if name not in acknowledged
    }
    return violations


def _print_report(v: Violations, limit: int = 25) -> None:
    if v.missing_from_lock:
        print(f"\n❌ poetry-তে আছে কিন্তু requirements.lock-এ নেই ({len(v.missing_from_lock)}):")
        print("   এগুলো প্রোডাকশন ইমেজে থাকবে না — কোড ভাঙবে, আর রাউটার নীরবে ড্রপ করবে।")
        for name in v.missing_from_lock[:limit]:
            print(f"   - {name}")
        if len(v.missing_from_lock) > limit:
            print(f"   … আরও {len(v.missing_from_lock) - limit}টি")

    if v.version_conflicts:
        print(f"\n❌ lock-পিন poetry-র রেঞ্জ লঙ্ঘন করছে ({len(v.version_conflicts)}):")
        for item in v.version_conflicts[:limit]:
            print(f"   - {item}")

    if v.undeclared_imports:
        print(f"\n❌ আমদানি করা কিন্তু ঘোষিত নয় এমন প্যাকেজ ({len(v.undeclared_imports)}):")
        print("   হয় lock-এ যোগ করুন, নয়তো baseline-এ স্বীকৃত ঋণ হিসেবে রাখুন।")
        for name, files in sorted(v.undeclared_imports.items(), key=lambda x: -len(x[1]))[:limit]:
            print(f"   - {name:26s} ({len(files)} ফাইল) e.g. {files[0]}")


def write_baseline(root: Path, path: Path) -> int:
    lock_pins, _ = parse_lock(root / REQUIREMENTS_LOCK)
    poetry = parse_pyproject(root / PYPROJECT)
    txt_names = parse_requirements_txt(root / REQUIREMENTS_TXT)
    declared = set(lock_pins) | set(poetry) | txt_names
    heads = set(import_names_for(declared).values())
    undeclared = scan_undeclared(root, heads, set(sys.stdlib_module_names))
    missing_from_lock = [d for d in sorted(poetry) if d not in lock_pins]
    version_conflicts = [
        f"{d}: poetry {spec} vs lock =={lock_pins[d]}"
        for d, spec in sorted(poetry.items())
        if d in lock_pins and not satisfies(spec, lock_pins[d])
    ]
    payload = {
        "_meta": {
            "purpose": "উদ্দেশ্যপ্রণোদিত ঋণ — এই এন্ট্রিগুলো কোডে আমদানি হয়, অথবা "
            "poetry-তে ঘোষিত, কিন্তু প্রোডাকশন ইমেজ যে lock ইনস্টল করে তাতে নেই "
            "(র্যাচেট ২০২৬-১২-০৯, অডিট P0-১)। প্রতিটি এন্ট্রি সরানোর আগে লেজিটিমেসি "
            "যাচাই করুন; নতুন নাম যোগ হলে গার্ড FAIL করবে — তাই ঋণ কেবল কমতে পারে।",
            "regenerate": "python scripts/ci/manifest_parity_guard.py --write-baseline",
        },
        "undeclared_imports": sorted(undeclared),
        "missing_from_lock": sorted(missing_from_lock),
        "accepted_version_conflicts": sorted(version_conflicts),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"📝 baseline লেখা হলো: {path} ({len(undeclared)} এন্ট্রি)")
    return 0


# ── self-test ────────────────────────────────────────────────────────────────


def self_test() -> int:
    """গার্ডের যুক্তি ফিক্সচার দিয়ে যাচাই — রেপোর বর্তমান অবস্থার উপর নির্ভর করে না।"""
    failures: list[str] = []

    def check(label: str, condition: bool) -> None:
        if not condition:
            failures.append(label)

    check("caret allows patch", satisfies("^1.2.3", "1.2.9"))
    check("caret blocks major", not satisfies("^0.120.0", "2.10.0"))
    check("caret minor-zero allows patch", satisfies("^0.7.3", "0.7.9"))
    check("caret minor-zero blocks minor", not satisfies("^0.7.3", "0.8.0"))
    check("range allows inside", satisfies(">=1.84.0,<2.0.0", "1.90.0"))
    check("range blocks outside", not satisfies(">=1.84.0,<2.0.0", "2.1.0"))
    check("wildcard allows all", satisfies("*", "9.9.9"))
    check("exact allows equal", satisfies("==2.0.0", "2.0.0"))
    check("exact blocks other", not satisfies("==2.0.0", "2.0.1"))
    check("tilde keeps minor", not satisfies("~=1.2.0", "1.3.0"))
    check("dist name normalises extras", _dist_name("pillow[cffi]>=10") == "pillow")
    check("dist name keeps hyphen", _dist_name("google-cloud-storage>=2") == "google-cloud-storage")

    # সত্যিকারের ফিক্সচার দিয়ে স্ক্যান যাচাই
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "core" / "pkg").mkdir(parents=True)
        (root / "core" / "requirements.lock").write_text("fastapi==0.100.0\n", encoding="utf-8")
        (root / "core" / "requirements.txt").write_text("fastapi>=0.100\n", encoding="utf-8")
        (root / "core" / "pyproject.toml").write_text(
            '[tool.poetry.dependencies]\npython = "^3.11"\nfastapi = "^0.100"\nmissing = "^1.0"\n',
            encoding="utf-8",
        )
        (root / "core" / "pkg" / "mod.py").write_text(
            "import json\nimport fastapi\nimport mysterypkg\n"
            "def lazy():\n    import anothermystery\n",
            encoding="utf-8",
        )
        (root / "core" / "pkg" / "conftest.py").write_text("import pytest\n", encoding="utf-8")
        v = evaluate(root, baseline_path=root / "no-baseline.json")
        check("detects poetry dep missing from lock", v.missing_from_lock == ["missing"])
        check("declared import is not flagged", "fastapi" not in v.undeclared_imports)
        check("lazy undeclared import is flagged", "anothermystery" in v.undeclared_imports)
        check("eager undeclared import is flagged", "mysterypkg" in v.undeclared_imports)
        check("conftest imports are ignored", "pytest" not in v.undeclared_imports)
        check("stdlib is never flagged", "json" not in v.undeclared_imports)

    if failures:
        print("SELF-TEST FAIL:")
        for label in failures:
            print(f"   - {label}")
        return 1
    print("manifest_parity_guard self-test: OK (15 checks)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="সমতা ও অঘোষিত-আমদানি যাচাই (ডিফল্ট)")
    parser.add_argument("--self-test", action="store_true", help="গার্ডের নিজের যুক্তি যাচাই")
    parser.add_argument(
        "--write-baseline",
        action="store_true",
        help="বর্তমান অঘোষিত-আমদানি সেট baseline-এ লেখো (সচেতন ঋণ)",
    )
    parser.add_argument(
        "--baseline",
        default=None,
        help=f"বিকল্প baseline ফাইল (ডিফল্ট: {BASELINE})",
    )
    args = parser.parse_args(argv)

    if args.self_test:
        return self_test()

    if args.write_baseline:
        target = Path(args.baseline) if args.baseline else REPO_ROOT / BASELINE
        return write_baseline(REPO_ROOT, target)

    baseline = Path(args.baseline) if args.baseline else None
    violations = evaluate(REPO_ROOT, baseline_path=baseline)
    if violations.total == 0:
        print("✅ manifest parity: lock ↔ pyproject ↔ আমদানি — সব মিলে আছে।")
        return 0

    _print_report(violations)
    print(
        f"\n❌ manifest parity guard: {violations.total} লঙ্ঘন "
        f"(lock-এ অনুপস্থিত {len(violations.missing_from_lock)}, "
        f"ভার্সন-সাংঘর্ষিক {len(violations.version_conflicts)}, "
        f"অঘোষিত আমদানি {len(violations.undeclared_imports)})।"
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
