"""tests/ci/test_skill_manifest_entrypoints.py — স্কিল-রেজিস্ট্রি গার্ড (#2230 A2)।

বাংলা: A2-তে `skills.dynamic.web_scraper` (SSRF-অরক্ষিত `httpx.get`, ০ বাস্তব
importer) কাটার সময় দুটি জিনিস প্রমাণিত হয়েছে:

১. manifest-এ `module:callable` entrypoint থেকে গেলে কোড না থাকলেও রেজিস্ট্রি
   dangling থেকে যায় — ক্যাটালগ এমন স্কিলকে "installed" দেখায় যার কোড নেই।
২. ডায়নামিক স্কিলে আউটবাউন্ড HTTP ক্লায়েন্ট থাকলে SSRF গেট ছাড়া ফেচ রাস্তা তৈরি
   হয়; executor যুক্ত হওয়া মাত্রই তা সক্রিয় SSRF।

এই গার্ড দুটি শর্ত পিন করে: (ক) প্রতিটি `module:callable` entrypoint-এর মডিউল
ডিস্কে থাকতে হবে, (খ) `skills/dynamic/**`-এর যে মডিউল HTTP ক্লায়েন্ট আমদানি করে
তাকে `is_safe_url` / `is_safe_url_resolved` / `_is_safe_to_fetch` গেট উল্লেখ
করতে হবে। ফাইল-নাম ধাঁচের entrypoint (`core_doc_summarizer.py`) এই গার্ডের বাইরে।
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANIFESTS = ROOT / "core" / "skills" / "manifests"
DYNAMIC_SKILLS = ROOT / "skills" / "dynamic"

# বাংলা: যেসব মডিউল নাম আউটবাউন্ড HTTP রিকোয়েস্ট করতে পারে।
_HTTP_CLIENTS = frozenset({"httpx", "requests", "aiohttp", "urllib", "urllib3", "pycurl"})
# বাংলা: প্ল্যাটফর্মের SSRF গেট (core.security / services.scraper.security / core.url_policy)।
_SSRF_GATE_NAMES = frozenset({"is_safe_url", "is_safe_url_resolved", "_is_safe_to_fetch"})


def _module_entrypoints() -> dict[str, str]:
    """manifest-এর `module:callable` entrypoint → manifest ফাইলের নাম।"""
    out: dict[str, str] = {}
    for manifest in sorted(MANIFESTS.glob("*.json")):
        data = json.loads(manifest.read_text(encoding="utf-8"))
        entry = data.get("entrypoint")
        if isinstance(entry, str) and ":" in entry:
            module, _, _callable = entry.partition(":")
            out[module.strip()] = manifest.name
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
        ROOT / "core" / f"{rel}.py",
        ROOT / "core" / rel / "__init__.py",
    ]


def test_manifest_entrypoint_modules_exist() -> None:
    """প্রতিটি নিবন্ধিত `module:callable` entrypoint-এর মডিউল ডিস্কে থাকতে হবে।"""
    entries = _module_entrypoints()
    assert entries, "manifests/ থেকে কোনো module:callable entrypoint পড়া গেল না"
    missing = {
        module: manifest
        for module, manifest in entries.items()
        if not any(path.is_file() for path in _module_file_candidates(module))
    }
    assert not missing, f"dangling manifest entrypoint (কোড নেই): {missing}"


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
            offenders.append(str(path.relative_to(ROOT)))
    assert not offenders, (
        "SSRF গেট ছাড়া আউটবাউন্ড HTTP ব্যবহারকারী ডায়নামিক স্কিল: "
        f"{offenders} — `is_safe_url` + resolved-IP যাচাই যোগ করুন"
    )
