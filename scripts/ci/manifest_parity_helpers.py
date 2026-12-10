"""manifest_parity_helpers — ম্যানিফেস্ট পার্সার ও অঘোষিত-আমদানি স্ক্যানার (manifest_parity_guard-এর অংশ)।"""

from __future__ import annotations

import ast
import re
from pathlib import Path

#: যে ডিরেক্টরিগুলোর ভেতরের প্যাকেজ শর্ট-নামে (= প্রথম-পক্ষ) আমদানি হয়।
FIRST_PARTY_PACKAGES = {
    "core", "api", "admin", "agents", "adaptive_engine", "brain", "browser",
    "common", "config_core", "database", "errors", "external_agents", "governance",
    "integration_layer", "local_executors", "memory", "models", "monitoring",
    "pyerrorfix", "runs", "scout", "security", "services", "shared", "skills",
    "tools", "utils", "web_scraper", "adapters", "browser_agent", "card_builder",
    "checkpoint_manager", "main", "service_container", "url_policy", "injector",
    "knowledge_squeezer", "supremeai_intelligence",
}

#: distribution নাম → import নাম (PyPI মেটাডেটায় যেটা থাকে না)। একক-উৎস।
DIST_TO_IMPORT: dict[str, str] = {
    "pyjwt": "jwt", "pyyaml": "yaml", "beautifulsoup4": "bs4", "pillow": "PIL",
    "python-dotenv": "dotenv", "python-dateutil": "dateutil", "python-multipart": "multipart",
    "psycopg2-binary": "psycopg2", "scikit-learn": "sklearn", "opencv-python": "cv2",
    "sentence-transformers": "sentence_transformers", "qdrant-client": "qdrant_client",
    "firebase-admin": "firebase_admin", "edge-tts": "edge_tts", "pymupdf": "fitz",
    "starlette-context": "starlette_context", "pydantic-ai": "pydantic_ai",
    "python-docx": "docx", "gtts": "gtts", "duckduckgo-search": "duckduckgo_search",
    "launchdarkly-server-sdk": "ldclient", "google-cloud-storage": "google.cloud.storage",
    "google-cloud-firestore": "google.cloud.firestore", "google-cloud-pubsub": "google.cloud.pubsub_v1",
    "google-auth": "google.oauth2", "infisical-python": "infisical_client",
    "opentelemetry-api": "opentelemetry", "opentelemetry-sdk": "opentelemetry",
    "sentry-sdk": "sentry_sdk", "prometheus-client": "prometheus_client",
    # বাংলা (অডিট ২০২৬-১২-০৯): `sse-starlette` ছাড়া বাকি সব হাইফেন-নাম ম্যাপড ছিল।
    # ম্যাপ না থাকলে alias-পথ `sse-starlette` (হাইফেনসহ) ফেরত দিত — যা কোডে কখনো
    # আমদানি হয় না, ফলে ঘোষিত প্যাকেজও "অঘোষিত" দেখাত (baseline-এ ঢাকা পড়ত)।
    "sse-starlette": "sse_starlette",
    "pygithub": "github", "redis": "redis", "aioredis": "aioredis", "stripe": "stripe",
    "celery": "celery", "docker": "docker", "neo4j": "neo4j", "posthog": "posthog",
    "chromadb": "chromadb", "reportlab": "reportlab", "networkx": "networkx",
    "sympy": "sympy", "pandas": "pandas", "numpy": "numpy", "torch": "torch",
    "mcp": "mcp", "playwright": "playwright", "bcrypt": "bcrypt", "aiosqlite": "aiosqlite",
    "uuid6": "uuid6", "langfuse": "langfuse", "ddgs": "ddgs",
}

_NOT_A_PACKAGE = {"conftest", "setup", "main"}
_DIST_IMPORT_OVERRIDES: dict[str, str] = {}


def _dist_name(spec: str) -> str:
    """``package[extra]>=1.2 ; marker`` → ``package`` (lowercase, dash-normalised)।"""
    return re.split(r"[=<>!~\[;@\s]", spec.strip(), maxsplit=1)[0].strip().lower().replace("_", "-")


def import_names_for(dist_names) -> dict[str, str]:
    """distribution নাম → আমদানি করা top-level নাম।"""
    mapping: dict[str, str] = {}
    for dist in dist_names:
        target = _DIST_IMPORT_OVERRIDES.get(dist) or DIST_TO_IMPORT.get(dist) or dist
        mapping[dist] = target.split(".")[0]
    return mapping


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
    import tomllib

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
        return True

    caret = re.match(r"^\^\s*(\d+(?:\.\d+)*)$", spec)
    if caret:
        low = _parse_version(caret.group(1))
        assert low is not None  # nosec B101 - regex-validated numeric group; parse cannot return None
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
        assert low is not None  # nosec B101 - regex-validated numeric group; parse cannot return None
        if v[: len(low)] < low:
            return False
        return v[0] == low[0] and (len(low) < 2 or v[1] == low[1])

    ok = True
    for part in spec.split(","):
        m = re.match(r"^(>=|<=|==|>|<|!=)\s*(\S+)$", part.strip())
        if not m:
            continue
        op, raw = m.groups()
        bound = _parse_version(raw)
        if bound is None:
            continue
        left, right = v[: len(bound)], bound
        if (
            (op == ">=" and left < right)
            or (op == "<=" and left > right)
            or (op == ">" and left <= right)
            or (op == "<" and left >= right)
            or (op == "==" and left != right)
            or (op == "!=" and left == right)
        ):
            ok = False
    return ok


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


def scan_undeclared(root: Path, declared_import_heads: set[str], stdlib: set[str]) -> dict[str, list[str]]:
    """core/ নিচের প্রতিটি আমদানি → কোনটা ঘোষিত নয় (ফাইল-তালিকা সহ)।"""
    undeclared: dict[str, list[str]] = {}
    src = root / "core"
    if not src.is_dir():
        return undeclared
    for path in sorted(src.rglob("*.py")):
        if "tests" in path.parts or "__pycache__" in path.parts or path.name == "conftest.py":
            continue
        heads, _ = _imports_in_file(path)
        for head in sorted(heads):
            if head in stdlib or head in FIRST_PARTY_PACKAGES or head in _NOT_A_PACKAGE:
                continue
            if head.startswith("_") or head in declared_import_heads:
                continue
            undeclared.setdefault(head, []).append(str(path.relative_to(root)))
    return undeclared
