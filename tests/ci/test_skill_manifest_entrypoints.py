"""tests/ci/test_skill_manifest_entrypoints.py — স্কিল-রেজিস্ট্রি গার্ড (#2230 A2, ১C)।

বাংলা: A2-তে `skills.dynamic.web_scraper` (SSRF-অরক্ষিত `httpx.get`, ০ বাস্তব
importer) কাটার সময় তিনটি জিনিস প্রমাণিত হয়েছে:

১. manifest-এ `module:callable` entrypoint থেকে গেলে কোড না থাকলেও রেজিস্ট্রি
   dangling থেকে যায় — ক্যাটালগ এমন স্কিলকে "installed" দেখায় যার কোড নেই।
২. ডায়নামিক স্কিলে আউটবাউন্ড HTTP ক্লায়েন্ট থাকলে SSRF গেট ছাড়া ফেচ রাস্তা তৈরি
   হয়; executor যুক্ত হওয়া মাত্রই তা সক্রিয় SSRF।
৩. `core/skills/__init__.py`-এর alias-এর কারণে `skills.dynamic.X` import ক্রমভেদে
   `core/skills/dynamic/X.py` (shim) অথবা root `skills/dynamic/X.py`-এ যায়; shim-এ
   `from … import *` নিজেকেই import করে বলে `run` থাকে না — entrypoint ভাঙে।
৪. একই বাগ `core/skills/**`-এর আরও তিনটি anchor shim-এ ছিল (`marketplace`,
   `sandbox/executor`, `registry/package_manager`): `core.skills` আগে ইমপোর্ট হলে
   shim-এ কোনো public নাম থাকত না।

এই গার্ড চারটি শর্ত পিন করে: (ক) প্রতিটি `module:callable` entrypoint-এর মডিউল
ডিস্কে থাকতে হবে, (খ) `skills/dynamic/**`-এর যে মডিউল HTTP ক্লায়েন্ট আমদানি করে
তাকে `is_safe_url` / `is_safe_url_resolved` / `_is_safe_to_fetch` গেট উল্লেখ
করতে হবে, (গ) ডিস্কে থাকা প্রতিটি candidate মডিউলে callable-টি top-level-এ থাকতে
হবে, (ঘ) `core/skills/**`-এর কোনো ফাইল নিজের canonical ডটেড নামে absolute import
করতে পারবে না। ফাইল-নাম ধাঁচের entrypoint (`core_doc_summarizer.py`) এই গার্ডের বাইরে।
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANIFESTS = ROOT / "apps" / "core" / "skills" / "manifests"
DYNAMIC_SKILLS = ROOT / "skills" / "dynamic"
CORE_SKILLS = ROOT / "apps" / "core" / "skills"

# বাংলা: যেসব মডিউল নাম আউটবাউন্ড HTTP রিকোয়েস্ট করতে পারে।
_HTTP_CLIENTS = frozenset({"httpx", "requests", "aiohttp", "urllib", "urllib3", "pycurl"})
# বাংলা: প্ল্যাটফর্মের SSRF গেট (core.security / services.scraper.security / core.url_policy)।
_SSRF_GATE_NAMES = frozenset({"is_safe_url", "is_safe_url_resolved", "_is_safe_to_fetch"})


def _entrypoints() -> dict[str, tuple[str, str]]:
    """manifest-এর `module:callable` entrypoint → (callable, manifest ফাইলের নাম)।"""
    out: dict[str, tuple[str, str]] = {}
    for manifest in sorted(MANIFESTS.glob("*.json")):
        data = json.loads(manifest.read_text(encoding="utf-8"))
        entry = data.get("entrypoint")
        if isinstance(entry, str) and ":" in entry:
            module, _, callable_name = entry.partition(":")
            out[module.strip()] = (callable_name.strip(), manifest.name)
    return out


def _module_file_candidates(module: str) -> list[Path]:
    """মডিউল নাম → সম্ভাব্য ফাইল (repo root এবং `core/`-on-`sys.path` বিন্যাস)।

    বাংলা: import মেশিনারি ব্যবহার করি না — `core/skills/__init__.py`-এর alias-এর
    মতো পার্শ্ব-প্রতিক্রিয়া ছাড়াই ডিস্কে ফাইল আছে কি না দেখি।
    """
    rel = Path(*module.split("."))
    return [
        ROOT / f"{rel}.py",
        ROOT / rel / "__init__.py",
        ROOT / "apps" / "core" / f"{rel}.py",
        ROOT / "apps" / "core" / rel / "__init__.py",
    ]


def _top_level_names(path: Path) -> set[str]:
    """মডিউল ফাইলের top-level নামগুলো (import ছাড়া AST থেকে)।"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names.update(t.id for t in node.targets if isinstance(t, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                if alias.name != "*":  # `import *` কোনো নাম বাঁধে না
                    names.add(alias.asname or alias.name.split(".")[0])
    return names


def test_manifest_entrypoint_modules_exist() -> None:
    """প্রতিটি নিবন্ধিত `module:callable` entrypoint-এর মডিউল ডিস্কে থাকতে হবে।"""
    entries = _entrypoints()
    assert entries, "manifests/ থেকে কোনো module:callable entrypoint পড়া গেল না"
    missing = {
        module: manifest
        for module, (_callable, manifest) in entries.items()
        if not any(path.is_file() for path in _module_file_candidates(module))
    }
    assert not missing, f"dangling manifest entrypoint (কোড নেই): {missing}"


def test_manifest_entrypoint_callables_exist_in_every_candidate() -> None:
    """ডিস্কে থাকা প্রতিটি candidate মডিউলে entrypoint-এর callable থাকতে হবে।

    বাংলা: `core.skills` আগে ইমপোর্ট হলে `skills.dynamic.X` `core/skills/dynamic/X.py`-এ
    যায় (alias + `__path__`), রুট `skills` আগে হলে root ফাইলে যায় — তাই দুটি ফাইলই
    থাকলে দুটিতেই callable থাকতে হবে, নইলে import ক্রমভেদে entrypoint ভাঙে।
    """
    broken: dict[str, list[str]] = {}
    for module, (callable_name, _manifest) in _entrypoints().items():
        lacking = [
            path.relative_to(ROOT).as_posix()
            for path in _module_file_candidates(module)
            if path.is_file() and callable_name not in _top_level_names(path)
        ]
        if lacking:
            broken[f"{module}:{callable_name}"] = lacking
    assert not broken, f"entrypoint callable নেই (import ক্রমভেদে ভাঙে): {broken}"


def test_dynamic_skills_with_http_client_use_ssrf_gate() -> None:
    """`skills/dynamic/**`-এ HTTP ক্লায়েন্ট থাকলে SSRF গেট উল্লেখ থাকতে হবে।"""
    offenders: list[str] = []
    for path in sorted(DYNAMIC_SKILLS.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imported_roots: set[str] = set()
        referenced: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported_roots.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported_roots.add(node.module.split(".")[0])
            elif isinstance(node, ast.Name):
                referenced.add(node.id)
            elif isinstance(node, ast.Attribute):
                referenced.add(node.attr)
        if imported_roots & _HTTP_CLIENTS and not (referenced & _SSRF_GATE_NAMES):
            offenders.append(path.relative_to(ROOT).as_posix())
    assert not offenders, (
        "SSRF গেট ছাড়া আউটবাউন্ড HTTP ব্যবহারকারী ডায়নামিক স্কিল: "
        f"{offenders} — `is_safe_url` + resolved-IP যাচাই যোগ করুন"
    )


def test_no_self_import_under_core_skills() -> None:
    """`core/skills/**`-এর কোনো ফাইল নিজের canonical নামে absolute import করতে পারবে না।

    বাংলা: `skills` ও `core.skills` একই প্যাকেজ-অবজেক্ট, তাই `core/skills/a/b.py`-এ
    `from skills.a.b import *` (বা `import skills.a.b`) নিজেকেই import করে — `core.skills`
    আগে ইমপোর্ট হলে shim-এ কোনো public নাম থাকে না, root `skills` আগে হলে থাকে।
    canonical ফাইল পথ ধরে লোড করতে হবে (`_load_root_skill_module`)।
    """
    offenders: list[str] = []
    for path in sorted(CORE_SKILLS.rglob("*.py")):
        canonical = "skills." + "/".join(
            path.relative_to(CORE_SKILLS).with_suffix("").parts
        )
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            self_import = (
                isinstance(node, ast.ImportFrom)
                and node.level == 0
                and node.module == canonical
            ) or (
                isinstance(node, ast.Import)
                and any(alias.name == canonical for alias in node.names)
            )
            if self_import:
                offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert not offenders, (
        "নিজেকে import করা shim (import ক্রমভেদে ভাঙে): "
        f"{offenders} — `_load_root_skill_module` দিয়ে canonical ফাইল লোড করুন"
    )
