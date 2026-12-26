"""manifest_parity_helpers — ম্যানিফেস্ট পার্সার ও অঘোষিত-আমদানি স্ক্যানার (manifest_parity_guard-এর অংশ)।"""

from __future__ import annotations

import ast
import re
from pathlib import Path

#: যে ডিরেক্টরিগুলোর ভেতরের প্যাকেজ শর্ট-নামে (= প্রথম-পক্ষ) আমদানি হয়।
FIRST_PARTY_PACKAGES = {
    # Post-migration root/namespace packages — `apps` is the top-level namespace
    # package (root_packages in .importlinter) and `ops` is the ops/ tree; both are
    # first-party and must never be treated as third-party imports (#2567 migration).
    "apps", "ops",
    "core", "api", "admin", "agents", "adaptive_engine", "brain", "browser",
    "common", "config_core", "database", "errors", "external_agents", "governance",
    "integration_layer", "local_executors", "memory", "models", "monitoring",
    "pyerrorfix", "runs", "scout", "security", "security_policy", "services", "shared", "skills",
    "tools", "utils", "web_scraper", "adapters", "browser_agent", "card_builder",
    "checkpoint_manager", "main", "service_container", "url_policy", "injector",
    "knowledge_squeezer", "supremeai_intelligence",
    # বাংলা (#2049): `browser/` নিজে flat-import করা হয় (browser/Dockerfile `COPY *.py ./`),
    # তাই deployed layout-এ এই দুটো top-level নাম — কোনো PyPI প্যাকেজ নয়। #1998-এ
    # `browser/hitl_pause.py` ও `browser/persistent_profile.py` যোগ হওয়ার পর
    # `core/services/scraper/browser_agent.py` একই সিম দুটো ফ্ল্যাট নামেই আমদানি করে
    # (standalone কপির সাথে হুবহু মিল রাখতে), আর guard সেগুলোকে অঘোষিত third-party
    # ভেবে ফেল করছিল।
    "hitl_pause", "persistent_profile",
    # বাংলা (#2449): Tiny Brain Docker image copies these service-local modules flat
    # beside `main.py`; top-level imports are first-party files, not PyPI packages.
    # (#2598: visual_advisory = code→image advisory, same flat-image contract.)
    "brain_capability_contract", "brain_dynamic_planner", "brain_semantic_planner", "experience_store", "router",
    "visual_advisory",
    # বাংলা (#4 golden eval): `golden_eval.py` script-মোডে (`python core/services/brain/
    # golden_eval.py`) sys.path[0]=service dir হয়ে `golden_outcomes` ও
    # `golden_goal_contract` flat import করে — repo-local source, PyPI dependency নয়
    # (Docker COPY-তে নেই)।
    "golden_outcomes", "golden_goal_contract",
    # বাংলা (#2080 Phase 3): `ops/ci/openapi_servers.py` — OpenAPI স্পেকের `servers`
    # উৎপন্ন করে (`config/service_registry.yaml` থেকে)। দুটো জেনারেটর এটা flat নামেই
    # আমদানি করে (`sys.path`-এ `ops/ci` বসিয়ে), কারণ core স্ক্রিপ্ট থেকে
    # `gateway.*` প্যাকেজ রিজলভ হয় না — আর দুটো আলাদা কপি রাখলে দুই স্পেকে দুই ঠিকানা
    # লেখা হতে পারত, যেটা ঠিক যে বিভ্রান্তি এই ফাইলটা দূর করতে বানানো।
    "openapi_servers",
}
# বাংলা (#2443): Brain Docker image `main.py` ও `security_policy.py` flat module হিসেবে কপি করে;
# সেখানে `security_policy` top-level import হলেও এটি local source, কোনো PyPI dependency নয়।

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

#: বাংলা (২০২৬-১২-১০, P1-৯): 3.12-এ stdlib থেকে **সরে যাওয়া** মডিউল। গার্ডটি CI-তে 3.12-এ
#: চলে কিন্তু লোকাল venv 3.11 হতে পারে — তখন `sys.stdlib_module_names`-এ এগুলো এখনো থাকে,
#: ফলে 3.12-এ যেটা ImportError (এবং তাই সত্যিকার third-party-আমদানি) তা 3.11-এ "stdlib" হয়ে
#: চুপচাপ pass করত। অর্থাৎ গার্ডের রায় ইন্টারপ্রিটারের উপর নির্ভরশীল ছিল — ঠিক যে ধরনের
#: আন্তঃ-ইন্টারপ্রিটার ফাঁক P0-2 ঠিক করেছে। এখন স্থির তালিকা দুটো দিকেই এক: 3.12-এ সরলেও
#: বাদ যায় না, 3.11-এও third-party হিসেবে ধরা পড়ে।
#: `imp`→`importlib`, `distutils`→`packaging`, `cgi/cgitb`→`email`, `pipes`→`subprocess`,
#: `telnetlib`→`telnetlib3`, `aifc`/`sunau`/… (PEP 594)।
EXAMPLES_ROOT = "apps/core/examples/sample_buggy.py"
REMOVED_IN_312 = {
    "aifc", "asynchat", "asyncore", "audioop", "cgi", "cgitb", "chunk", "crypt", "distutils",
    "imghdr", "imp", "lib2to3", "mailcap", "msilib", "nis", "nntplib", "ossaudiodev", "pipes",
    "smtpd", "sndhdr", "spwd", "sunau", "telnetlib", "uu", "xdrlib",
}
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


def version_key(text: str) -> tuple[int, ...] | None:
    """তুলনাযোগ্য ভার্সন-কী; ব্যাখ্যাহীন হলে ``None`` (ডাউনগ্রেড-রায় বাদ)।

    বাংলা (২০২৬-১২-১০): আগে এই তুলনা `packaging.version.Version` দিয়ে হতো। কিন্তু
    `manifest_parity_guard` CI-তে **guard-dependency ইনস্টলের আগেই** চলে, তাই ওই
    import ছিল নীরব বোমা — CI-তে `ModuleNotFoundError`, আর লোকাল venv-এ সবুজ।
    `packaging` এখানে দরকারই ছিল না: lock-এর সব পিনই সরল `X.Y.Z`। এখন stdlib-only:
    `1.2` ও `1.2.0` সমান, `0.9` < `0.10` (স্ট্রিং-তুলনার ফাঁদ এড়ানো), আর
    pre/post/dev ট্যাগ থাকলে `None` — ভুল রায়ের বদলে "রায় দিই না"।
    """
    raw = (text or "").strip()
    if not raw or not re.match(r"^\d+(?:\.\d+)*$", raw):
        return None
    parts = [int(part) for part in raw.split(".")]
    while len(parts) > 1 and parts[-1] == 0:  # 1.2 == 1.2.0
        parts.pop()
    return tuple(parts)


def is_downgrade(old: str, new: str) -> bool:
    """বাংলা: `new` সত্যিই `old`-এর চেয়ে নিচে কি না (যাচাই করা যায় না বললে False)।"""
    old_key, new_key = version_key(old), version_key(new)
    if old_key is None or new_key is None:
        return False
    return new_key < old_key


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


def scan_undeclared(root: Path, declared_import_heads: set[str], stdlib: set[str],
                    exclude: set[str] | None = None) -> dict[str, list[str]]:
    """core/ নিচের প্রতিটি আমদানি → কোনটা ঘোষিত নয় (ফাইল-তালিকা সহ)।

    বাংলা (`exclude`): বাদ দেওয়া ফাইল — ডিফল্টে `core/examples/sample_buggy.py`,
    কারণ সেটি ইচ্ছাকৃতভাবে ভাঙা **টিচিং ফিক্সচার** (pyerrorfix-এর প্রতিটি ডিটেক্টর
    মহড়া দেয়, `imp`-এর মতো 3.12-এ-সরা কেসসহ)। রানটাইম কোড এটি আমদানি করে না;
    গার্ডের নিজের স্ক্যানই ছিল এর একমাত্র ভোক্তা — তাই ধরা মানে গার্ড নিজের
    ফিক্সচারকে "অঘোষিত প্যাকেজ" বলা, আর লোকে ব্যবহারযোগ্য `imp`-এর জন্য
    ব্যাকপোর্ট প্যাকেজ যোগ করতে যেত। ফিক্সচারটির কেস-মূল্য অটুট থাকে।
    """
    undeclared: dict[str, list[str]] = {}
    src = root / "apps" / "core"
    if not src.is_dir():
        return undeclared
    skipped = {EXAMPLES_ROOT} if exclude is None else {str(item).replace("\\", "/") for item in exclude}
    for path in sorted(src.rglob("*.py")):
        if "tests" in path.parts or "__pycache__" in path.parts or path.name == "conftest.py":
            continue
        if path.relative_to(root).as_posix() in skipped:
            continue
        heads, _ = _imports_in_file(path)
        for head in sorted(heads):
            # বাংলা: `REMOVED_IN_312` আগে — 3.11-এ এগুলো stdlib তালিকাতেও থাকে, তাই শুধু
            # `stdlib` দেখলে ইন্টারপ্রিটারের উপর রায় নির্ভর করত (P1-৯)।
            if head in REMOVED_IN_312:
                pass  # 3.12-এ আর stdlib নয় → নিচে third-party হিসেবে যাচাই হবে
            elif head in stdlib or head in FIRST_PARTY_PACKAGES or head in _NOT_A_PACKAGE:
                continue
            if head.startswith("_") or head in declared_import_heads:
                continue
            undeclared.setdefault(head, []).append(str(path.relative_to(root)))
    return undeclared
