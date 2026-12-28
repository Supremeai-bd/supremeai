#!/usr/bin/env python3
"""Unified Architecture Gap & Reality Guardian — reachability from LIVE entrypoints.

# বাংলা সারসংক্ষেপ:
# আগের ভার্সনটা ১৭টা hardcoded subsystem-এর লিস্ট ধরে শুধু ১০টা ফাইল স্ক্যান করত,
# আর stem-কে raw substring হিসেবে খুঁজত। ফলে verdict সত্যের বদলে লিস্টের
# আর্টিফ্যাক্ট হয়ে যেত — যেমন `supabase_client` (১০৬টা ফাইল import করে) আর
# `redis_manager` (১১৬টা) দুটোকেই "NEVER called by live traffic" বলা হচ্ছিল।
#
# এই ভার্সনটা আসল import graph বানায়: পুরো repo-র প্রতিটা module AST দিয়ে parse
# করে edge বের করে, তারপর **লাইভ entrypoint থেকে** (gateway/main.py, core/lifespan.py,
# browser/server.py) reachability 계산 করে। কোনো লিস্ট নেই, কোনো substring ম্যাচ নেই।

WHY (the defect this replaces)
------------------------------
The previous implementation decided reachability from a hardcoded dict of 17
subsystems, reading only those 10 files, and matching a target module's *stem*
as a raw substring of the source text. Two things follow from that:

1. Verdicts are an artifact of the list, not of the code. Adding ONE real
   importer of ``supabase_client`` flipped its status from ``FLOATING_NO_ENTRY``
   to ``ISOLATED_CHAIN`` — so the report described the tool, not the repo.
2. The stems ``app`` / ``main`` / ``server`` appear in 2087 / 1466 / (most) files
   respectively, so nearly every scanned file got a fake edge to
   ``Gateway_Arbiter``. That fake edge is what made ``is_live`` true and produced
   the "7 LIVE | 7 GAPS" summary.

MEASURED before/after (same repo):
    module                              before            after
    apps.core.cache.redis_manager            "NEVER called"    88 importers, LIVE
    apps.core.database.supabase_client       "NEVER called"    7 importers, LIVE
    apps.core.api.routes.mcp_hub             "NEVER called"    LIVE (dynamic mount)
    apps.core.memory.rag_pipeline            "NEVER called"    LIVE (lazy import)
    apps.core.brain.task_execution_engine    "disconnected"    LIVE (lazy import)
    apps.core.brain.reasoning_orchestrator   "disconnected"    LIVE (lazy import)

DESIGN
------
* **Modules are the unit**, not a curated list. Every ``.py`` under the scanned
  roots becomes a node; nothing is hand-listed.
* **Roots**: ``gateway``, ``core``, ``browser``. The repo runs several
  ``sys.path`` roots at once (``scripts/ops`` imports ``lib.*``, ``core/api``
  imports ``api.routes.*``), so a name that fails under its own package prefix is
  retried under the other candidates before being dropped. This is why
  ``"api.routes.mcp_hub"`` — a *string* in ``core/api/routers.py`` — still
  resolves to ``apps.core.api.routes.mcp_hub``.
* **Edge kinds** (import, type_checking, string, dynamic, script, dispatch,
  shell), because several are invisible to a plain
  ``import`` walk and would otherwise produce false "unreachable" verdicts:
    1. ``import x`` / ``from x import y``
    2. **module-path string literals** (``"api.routes.mcp_hub"``) — how 157
       routers are mounted from a table
    3. **``importlib.import_module(...)``** calls, literal arguments included
    4. **``subprocess``/shell invocation of a ``scripts/`` file** — a script is
       reachable when CI or a workflow runs it
* **Entrypoints are explicit and few** (``LIVE_ENTRYPOINTS``). Everything else
  is judged by reachability from them.
* **Deterministic output.** Every iteration is over ``sorted()`` data, so the
  same repo always produces the same bytes. The previous version emitted a
  different file on every run (``set`` iteration + ``PYTHONHASHSEED``): three
  runs, three different hashes.
* **No network.** The old ``probe_public_repo_tree()`` hardcoded a "verified
  present" file list as an offline fallback, including ``src/services/mcpViewer.ts``
  which does not exist in the public repo — so the verdict depended on whether
  the network was up. Public-repo checks are reported separately and never
  silently assumed.

USAGE
-----
    python3 scripts/ci/architecture_gap_guardian.py            # report
    python3 scripts/ci/architecture_gap_guardian.py --check    # exit 1 on regression
    python3 scripts/ci/architecture_gap_guardian.py --json     # machine-readable
    python3 scripts/ci/architecture_gap_guardian.py --self-test

``--check`` compares against ``scripts/ops/architecture_gap_baseline.json`` so
new unreachable modules fail CI rather than accumulating.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess  # nosec B404 - static argv only
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parents[2]

# বাংলা: SCC অ্যালগরিদম আলাদা ফাইলে (scripts/ci/import_cycles.py)।
sys.path.insert(0, str(Path(__file__).resolve().parent))
import import_cycles as _import_cycles  # noqa: E402

#: Directories holding first-party Python. Order matters only for reporting.
SCAN_ROOTS = ("gateway", "core", "browser")

#: Modules whose import is the definition of "live traffic".
#:
#: THERE IS NO HARDCODED LIST. Entrypoints are DERIVED from
#: ``config/service_registry.yaml`` — the repo's own machine-readable SSOT for
#: what is deployed — so adding, renaming or removing a service updates the
#: graph with no code change here.
#:
#: Why this matters: the first two drafts of this file carried a literal tuple,
#: and the second one was wrong in a way that made the whole gateway look dead
#: (it named ``apps.gateway.main``, the boot-smoke factory, while production runs
#: ``uvicorn apps.gateway.service.app:app``). Any hand-maintained list of "important
#: modules" rots the moment someone ships a service. The registry cannot rot
#: silently, because ``--check`` fails if a declared service stops resolving.
SERVICE_REGISTRY_PATH = ROOT / "config/service_registry.yaml"

#: Fallback when the registry is unavailable or unreadable. Used ONLY so the tool
#: degrades loudly rather than reporting everything dead; a warning is emitted.
#: This is not the source of truth and is never consulted when the registry loads.
_FALLBACK_ENTRYPOINTS = ("apps.gateway.service.app", "apps.core.services.worker.main", "apps.core.services.brain.main")

#: Never counted as importers/nodes: tests assert behaviour, they are not traffic.
#: Matched on path SEGMENTS (not substrings) so a production file called
#: ``latest_handler.py`` is not silently treated as a test.
#: Directory segments that mean "this file is a test".
#:
#: ``testing`` was in this set and is NOT here: ``core/testing/qa_suite.py`` is
#: shipped production code that happens to live under a directory called
#: "testing". Filtering it out made a live module look deleted (one of the 32
#: dangling references). Test directories in this repo are unambiguous: they are
#: ``tests/`` or a ``test_*.py`` file.
_TEST_PATH_SEGMENTS = frozenset({"tests", "__tests__"})
_TEST_FILE_PREFIXES = ("test_",)
_TEST_FILE_SUFFIXES = ("_test.py",)
_TEST_FILE_NAMES = frozenset({"conftest.py"})

BASELINE_PATH = ROOT / "ops/ops/architecture_gap_baseline.json"
OUT_MMD = ROOT / "docs/generated/architecture_gap_map.mmd"
OUT_JSON = ROOT / "docs/generated/architecture_gap_map.json"

#: A module reachable only through a lazy/deferred import still counts as live —
#: it runs on a real request. The distinction is reported, not penalised.
_STRING_MODULE_RE = re.compile(r"^[a-z_][a-z0-9_]*(\.[a-z_][a-z0-9_]*){2,}$")
_DYNAMIC_PREFIXES = (
    "api.", "core.", "apps.core.", "agents.", "memory.", "services.", "brain.",
    "database.", "cache.", "tools.", "gateway.", "browser.",
)


# ── data model ──────────────────────────────────────────────────────────────
@dataclass
class Edge:
    """One directed reference, with the reason it exists."""

    src: str
    dst: str
    kind: str  # "import" | "type_checking" | "string" | "dynamic" | "script" | "dispatch" | "shell"


@dataclass
class Report:
    modules: Dict[str, Path] = field(default_factory=dict)
    edges: List[Edge] = field(default_factory=list)
    incoming: Dict[str, Set[str]] = field(default_factory=dict)
    reachable: Set[str] = field(default_factory=set)
    unreachable: List[str] = field(default_factory=list)
    #: Reachable, but with no importer at all — the real "floating" set.
    floating: List[str] = field(default_factory=list)
    entrypoints_found: List[str] = field(default_factory=list)
    #: Services declared in the registry whose entrypoint maps to no real module.
    entrypoints_missing: List[str] = field(default_factory=list)
    edge_kind_counts: Dict[str, int] = field(default_factory=dict)
    #: First-party references that resolve to nothing: "src -> dotted.name (kind)".
    #: This is the "dangling reference" gap — a deleted or renamed module still
    #: named by a live import or mount table.
    missing_refs: List[str] = field(default_factory=list)
    #: References to packages that are not installed in the analysis environment
    #: and not declared in a requirements file (e.g. ``mcp``, installed inline by
    #: CI; ``ossinsight``, an optional integration). These may be perfectly fine
    #: at runtime, so they are reported as UNVERIFIED and never fail the guard.
    unverified_refs: List[str] = field(default_factory=list)
    #: Dotted strings that resemble module paths but resolve to nothing and look
    #: like capability names. Reported for visibility, never a failure.
    string_hints: List[str] = field(default_factory=list)
    #: Modules that call ``import_module(<non-literal>)``. Their reach is unknown,
    #: so their whole subtree is treated as reachable instead of dead.
    opaque_importers: List[str] = field(default_factory=list)
    #: Declared services with non-Python entrypoints (not a Python gap).
    entrypoints_skipped: List[str] = field(default_factory=list)
    #: Derived metadata, so the report explains its own anchors.
    scan_roots: Tuple[str, ...] = ()
    path_roots: Tuple[str, ...] = ()
    #: Attribution: for each reachable module, the deployment entrypoints that
    #: reach it and its immediate importers. Turns the opaque "floating" pile
    #: into an answerable question ("which entrypoint makes X live?").
    attribution: Dict[str, dict] = field(default_factory=dict)
    #: Classification of unreachable modules: intentional tooling isolation vs a
    #: genuine orphaned-production-code defect.
    unreachable_classification: Dict[str, dict] = field(default_factory=dict)


# ── module discovery ────────────────────────────────────────────────────────
def _is_test_path(path: Path) -> bool:
    """True when a path is test code, matched on SEGMENTS not substrings.

    The earlier version used ``"/test_" in posix``, which would classify a
    production file named ``latest_handler.py`` as a test. Segment matching makes
    the decision structural, so no list needs maintaining as files move.
    """
    parts = path.parts
    if any(seg in _TEST_PATH_SEGMENTS for seg in parts[:-1]):
        return True
    name = parts[-1] if parts else ""
    return (
        name in _TEST_FILE_NAMES
        or name.startswith(_TEST_FILE_PREFIXES)
        or name.endswith(_TEST_FILE_SUFFIXES)
    )


def discover_module_aliases(modules: Dict[str, Path]) -> Dict[str, str]:
    """Additional names under which each module is importable.

    ``scripts/agents/continuous_agent_loop.py`` does ``import dynamic_router``
    because ``scripts/agents/`` is on sys.path when it runs. The module map keys
    only repo-relative paths (``scripts.agents.dynamic_router``), so every such
    bare or sibling import looked like a deleted module (measured: 10 false
    positives, all existing files).

    For each module this registers its name relative to every ancestor package.
    Ambiguous aliases (same leaf reachable via two different packages) are dropped
    rather than guessed.
    """
    aliases: Dict[str, str] = {}
    ambiguous: set[str] = set()
    for name in modules:
        parts = name.split(".")
        for cut in range(1, len(parts) - 1):
            alias = ".".join(parts[cut:])
            if alias in modules:
                continue
            if alias in aliases and aliases[alias] != name:
                ambiguous.add(alias)
            else:
                aliases[alias] = name
    for alias in ambiguous:
        aliases.pop(alias, None)
    return aliases


def discover_modules(root: Path) -> Dict[str, Path]:
    """Map dotted module name -> file, for every first-party ``.py``.

    ``SCAN_ROOTS`` is derived (see :func:`discover_scan_roots`): it is every
    top-level directory that contains at least one ``.py`` file, minus known
    non-import trees. Nothing is hardcoded, so a new package is picked up
    automatically.
    """
    modules: Dict[str, Path] = {}
    for scan_root in discover_scan_roots(root):
        base = root / scan_root
        for path in sorted(base.rglob("*.py")):
            if "__pycache__" in path.parts or _is_test_path(path):
                # Tests are excluded from the module map entirely: they are not
                # production nodes, so leaving them out is simpler and faster
                # than filtering them at every later step.
                continue
            mod = ".".join(path.relative_to(root).with_suffix("").parts)
            if mod.endswith(".__init__"):
                mod = mod[: -len(".__init__")]
            modules[mod] = path
    return modules


def discover_scan_roots(root: Path) -> Tuple[str, ...]:
    """Top-level directories containing Python — derived, never listed.

    Skips tooling and vendored trees that are not part of the shipped graph.
    """
    out: List[str] = []
    for child in sorted(root.iterdir()):
        if not child.is_dir() or child.name in _NON_SOURCE_DIRS or child.name.startswith("."):
            continue
        for candidate in child.rglob("*.py"):
            if "__pycache__" in candidate.parts:
                continue
            out.append(child.name)
            break
    return tuple(out)


#: Extra importable names, populated by :func:`discover_module_aliases`.
_MODULE_ALIASES: Dict[str, str] = {}

#: Derived sys.path roots, populated by :func:`compute_path_roots`. Every entry is
#: ``""`` (repo root) plus ``"<pkg>."`` for each first-party package, so a name
#: written relative to any shipped sys.path root resolves.
_PATH_ROOTS: Tuple[str, ...] = ("",)


def compute_path_roots(root: Path) -> Tuple[str, ...]:
    """Derive the ``sys.path`` prefixes the project actually imports through.

    Measured on this repo: 521 ``import api.*`` and 156 ``import database.*``
    references resolve only because ``core/`` is a sys.path root at runtime. A
    hardcoded ``("", "core.")`` covered those but nothing else; a new package
    would silently start producing phantom "unreachable" modules.

    Derivation: any top-level package directory (one containing ``__init__.py``)
    is a potential sys.path root, because that is exactly how the runtime adds
    them. Extend with roots observed in ``sys.path.insert`` calls.
    """
    roots: List[str] = [""]
    for child in sorted(root.iterdir()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        if child.name in _NON_SOURCE_DIRS:
            continue
        if (child / "__init__.py").exists():
            roots.append(f"{child.name}.")
    # Namespace packages: a directory with .py files but no __init__.py is still
    # importable once its PARENT is on sys.path (``ops.agents.*`` works when
    # ``scripts/`` is a root). Registering every such parent makes sibling imports
    # resolvable instead of looking deleted.
    for scan_root in discover_scan_roots(root):
        base = root / scan_root
        for sub in sorted(base.rglob("*")):
            if not sub.is_dir() or "__pycache__" in sub.parts:
                continue
            if not any(sub.glob("*.py")):
                continue
            dotted = str(sub.relative_to(root)).replace("/", ".")
            pref = f"{dotted}."
            if pref not in roots:
                roots.append(pref)
    for extra in _OBSERVED_PATH_ROOTS:
        pref = f"{extra}." if not extra.endswith(".") else extra
        if pref not in roots:
            roots.append(pref)
    return tuple(roots)


def resolve_module(
    dotted: str, modules: Dict[str, Path], *, strict: bool = False
) -> Optional[str]:
    """Map a dotted name to a real first-party module, or ``None``.

    ``strict=False`` (default) returns the longest existing PREFIX. That is what
    ``from pkg.sub import Symbol`` needs when ``Symbol`` is a class rather than a
    module.

    ``strict=True`` requires the whole name to exist. Dangling-reference
    detection must use this: with prefix matching, every ``core.*`` reference
    "resolves" to the bare ``core`` package, so a deleted module looks fine and
    the gap is invisible. Measured before this flag: ``from core.removed import x``
    produced an edge to ``core`` instead of a reported dangling reference.

    Each candidate is tried under every derived sys.path root
    (``api.routes.x`` -> ``core.api.routes.x``).
    """
    # A STDLIB head must never resolve to a first-party module. Measured
    # (#1969): the path-root loop tried ``apps.core.api.routes.`` + ``email`` for a
    # plain ``import email`` (stdlib), fabricating the email SCC. Only STDLIB
    # is checked here — a THIRD_PARTY check is unsafe because pkgutil also
    # enumerates scripts/ci/*.py (sys.path[0]) and would mark our own bare
    # imports (``label_github_io`` …) external, orphaning their edges.
    head = dotted.split(".", 1)[0]
    if head in _STDLIB_HEADS:
        return None
    if strict:
        # বাংলা: পূর্ণ নাম চাইলে প্রতিটি prefix-এর জন্য split/join লাগে না।
        for prefix in _PATH_ROOTS:
            candidate = prefix + dotted
            if candidate in modules:
                return candidate
        return _MODULE_ALIASES.get(dotted)
    for prefix in _PATH_ROOTS:
        base_parts = f"{prefix}{dotted}".split(".")
        for i in range(len(base_parts), 0, -1):
            candidate = ".".join(base_parts[:i])
            if candidate in modules:
                return candidate
    return None


# ── deployment-derived entrypoints ──────────────────────────────────────────
#: Directories that are not part of the shipped graph (tooling, build output,
#: vendored code). This is the ONLY remaining deny-list, and it describes
#: environment, not architecture: adding a source package needs no edit here.
_NON_SOURCE_DIRS = frozenset(
    {
        "__pycache__", "node_modules", ".git", "dist", "build", "coverage",
        "docs", "reports", "data", "knowledge", "archives", "examples",
        "infrastructure", "vscode", "api-schemas", "evals", "config",
        # বাংলা: public-mirror/ = supremeai-public-এর হুবহু মিরর (ভিন্ন রিপোর কোড, এই গ্রাফের অংশ নয়)।
        "public-mirror",
    }
)

#: sys.path roots discovered from ``sys.path.insert(...)`` calls in the source.
#: Filled by :func:`scan_runtime_path_roots`.
_OBSERVED_PATH_ROOTS: Tuple[str, ...] = ()


def _module_from_path_token(token: str, modules: Dict[str, Path]) -> Optional[str]:
    """Map an entrypoint token to a module name, trying every plausible reading.

    Handles the three shapes the registry actually uses:
      * ``apps.gateway.service.app:app``            -> dotted module before the colon
      * ``core/services/worker/main.py``       -> file path
      * ``main.py``                            -> file, resolved via the service
                                                  directory or Dockerfile context
    """
    token = token.strip("'\"")
    if ":" in token:
        head = token.split(":", 1)[0]
        resolved = resolve_module(head, modules)
        if resolved:
            return resolved
    if token.endswith(".py"):
        norm = token.removeprefix("./")
        # বাংলা মন্তব্য (#1495): graph-এর parent-relative script hints আগের মতো
        # conservative রাখি; exact ../ segment বাদ, .github dot নয়। এটি runtime
        # cwd/path-existence বা authorization-এর প্রমাণ নয় — কেবল module hint।
        while norm.startswith("../"):
            norm = norm.removeprefix("../")
        resolved = resolve_module(norm[: -len(".py")].replace("/", "."), modules)
        if resolved:
            return resolved
    return None


def derive_entrypoints(
    root: Path, modules: Dict[str, Path], report_skipped: Optional[List[str]] = None
) -> Tuple[List[str], List[str]]:
    """Read ``config/service_registry.yaml`` and return (found, unresolved).

    The registry is the repo's own SSOT for *what is deployed*. Deriving from it
    means adding a service to the YAML is the only step needed for the graph to
    account for it — no code change, which is the whole point.

    ``unresolved`` is important: if the registry declares a service whose
    entrypoint cannot be mapped to a real module, that is a genuine gap (a
    deleted module, a renamed file, a typo in the YAML). It is returned rather
    than dropped so ``--check`` can fail on it.
    """
    path = root / "config/service_registry.yaml"
    if not path.exists():
        return [], []

    try:
        import yaml  # local import: keeps the tool importable without PyYAML
    except ImportError:
        # FAIL LOUD. Measured: without PyYAML this returned ([], []) -> the graph
        # fell back to built-in entrypoints and reachability collapsed from 38.1%
        # to 2.5% while still reporting "success". A silent partial answer is
        # worse than an error, because nobody re-checks a number that "passed".
        raise RuntimeError(
            "PyYAML is required to derive entrypoints from config/service_registry.yaml. "
            "Install it (pip install pyyaml) — refusing to emit a graph from a "
            "partial entrypoint set."
        ) from None

    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception as exc:  # noqa: BLE001 - malformed YAML must not be silent
        raise RuntimeError(
            f"config/service_registry.yaml could not be parsed ({exc}); refusing to "
            "fall back to built-in entrypoints, which misreports reachability."
        ) from exc

    found: List[str] = []
    unresolved: List[str] = []
    skipped_non_python: List[str] = []
    for name, svc in sorted((doc.get("services") or {}).items()):
        if not isinstance(svc, dict):
            continue
        entry = str(svc.get("entrypoint") or "")
        if not entry.strip():
            # A service with no entrypoint (e.g. a static frontend) has no Python
            # graph contribution — not a gap.
            continue
        # A non-Python entrypoint (JS/TS edge proxy, static frontend) contributes
        # nothing to a Python import graph. Skipping it is not a gap — treating it
        # as one would train people to ignore the report.
        if entry.strip().endswith((".js", ".ts", ".tsx", ".mjs", ".json", ".sh")):
            skipped_non_python.append(f"{name}: {entry}")
            continue

        resolved = None
        tokens = entry.split()
        # The service's build context: the directory of its Dockerfile. Bare
        # ``main.py`` / ``main:app`` entrypoints resolve HERE, never against an
        # arbitrary sys.path root (see step 2 below).
        dockerfile = str(svc.get("dockerfile") or "")
        service_dir = Path(dockerfile).parent if dockerfile else Path(".")
        # Prefer an explicit ``module:app`` token, then any file path.
        for token in tokens:
            if ":" in token and token.split(":")[0].count(".") >= 1:
                resolved = _module_from_path_token(token, modules)
                if resolved:
                    break
        if not resolved:
            # ``.py`` tokens. A BARE filename (``main.py``) must be resolved
            # against the service's build context, not as a bare dotted module
            # under an arbitrary sys.path root — that matches the package root
            # instead of the real entrypoint. Measured bug: the ``core`` service's
            # ``python main.py`` (context apps/core) resolved to the bare ``apps``
            # package (apps/__init__.py), so ``apps.core.main`` — its genuine
            # anchor — was dropped and only ``apps`` (1 module) looked live.
            for token in tokens:
                if not token.endswith(".py"):
                    continue
                norm = token.strip("'\"")
                norm = norm.removeprefix("./")
                if "/" not in norm and "\\" not in norm and dockerfile:
                    candidate = root / service_dir / norm
                    if candidate.exists():
                        rel = candidate.relative_to(root).as_posix()[:-len(".py")].replace("/", ".")
                        resolved = resolve_module(rel, modules, strict=True)
                        if resolved:
                            break
                    continue
                resolved = _module_from_path_token(token, modules)
                if resolved:
                    break
        if not resolved:
            # e.g. ``uvicorn main:app`` — resolve ``main`` inside the service's
            # own directory (the build context computed above).
            for token in tokens:
                if ":" not in token and not token.endswith(".py"):
                    continue
                head = token.split(":", 1)[0]
                module_name = head[: -len(".py")] if head.endswith(".py") else head
                candidate = (service_dir / (module_name.replace(".", "/") + ".py"))
                if (root / candidate).exists():
                    resolved = resolve_module(
                        (service_dir / module_name.replace(".", "/")).as_posix().replace("/", "."),
                        modules,
                    )
                    if resolved:
                        break
        if resolved:
            found.append(resolved)
        else:
            unresolved.append(f"{name}: {entry}")

    report_skipped.extend(skipped_non_python) if report_skipped is not None else None
    return sorted(set(found)), unresolved


def scan_runtime_path_roots(root: Path) -> Tuple[str, ...]:
    """Derive extra sys.path roots from ``sys.path.insert`` calls in the source.

    ``browser/server.py`` inserts ``ghost_tower_dir`` so ``import ghost_tower``
    works at runtime. Those roots are invisible to a static ``("", "core.")``
    list, and every module reached only through them would look dead.
    """
    found: set[str] = set()
    for child in sorted(root.iterdir()):
        if not child.is_dir() or child.name.startswith(".") or child.name in _NON_SOURCE_DIRS:
            continue
        for path in child.rglob("*.py"):
            if "__pycache__" in path.parts:
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if "sys.path.insert" not in text and "sys.path.append" not in text:
                continue
            for match in re.finditer(
                r"sys\.path\.(?:insert|append)\(\s*[^,]+,\s*([^)]+)\)", text
            ):
                arg = match.group(1).strip().strip("'\"")
                # Only literal, repo-relative directory arguments are usable.
                if not arg or not re.fullmatch(r"[\w./-]+", arg):
                    continue
                base = (path.parent / arg).resolve()
                try:
                    rel = base.relative_to(root.resolve())
                except ValueError:
                    continue
                dotted = str(rel).replace("/", ".")
                if dotted and dotted not in found:
                    found.add(dotted)
                    break
    return tuple(sorted(found))


# ── edge extraction ─────────────────────────────────────────────────────────
#: TLDs that show up in this repo's provider registry. A string ending in one is a
#: hostname, not a module path. Derived-style: any 2-4 char lowercase alpha segment
#: after a dot is treated as a likely TLD when the string also has 3+ segments.
_HOSTNAME_TLDS = frozenset(
    {"com", "ai", "org", "net", "cn", "io", "dev", "xyz", "co", "app", "sh"}
)


def _looks_like_hostname(value: str) -> bool:
    """True for ``api.openai.com``-shaped strings.

    ``core/services/integration_discovery`` keeps provider base URLs in a table.
    They match the module-path regex exactly, so without this guard every
    provider hostname is reported as a deleted module (measured: 9 false
    positives, all ``api.<provider>.com|ai|cn|xyz``).
    """
    parts = value.split(".")
    return len(parts) >= 3 and parts[-1] in _HOSTNAME_TLDS


#: Trailing segments that mark a dotted string as a callable/capability name
#: rather than a module (``browser.session.close``, ``core.router.execute``).
#:
#: Deliberately a small, high-precision list of verbs: guessing from case or
#: length alone produced false positives, and wrongly classifying a real module
#: path here would HIDE a defect, which is the failure mode this tool exists to
#: avoid. A name that is a genuine module and also on this list would simply be
#: reported as a hint instead of an edge — conservative by construction.
_VERB_SEGMENTS = frozenset({
    "close", "open", "start", "stop", "run", "execute", "call", "invoke",
    "send", "recv", "receive", "emit", "publish", "subscribe", "connect",
    "disconnect", "read", "write", "create", "delete", "update", "patch",
    "get", "post", "put", "list", "search", "query", "fetch", "load", "save",
    "upload", "download", "cancel", "retry", "restart", "shutdown", "boot",
    "health", "status", "ping", "sync", "flush", "clear", "reset", "register",
    "login", "logout", "refresh", "validate", "verify", "scan", "crawl",
    "navigate", "click", "type", "screenshot", "record", "capture", "stream",
})


def _looks_like_callable_name(value: str) -> bool:
    """True when the last dotted segment is a verb, i.e. a capability name."""
    return value.rsplit(".", 1)[-1] in _VERB_SEGMENTS


def _is_dynamic_module_string(value: str) -> bool:
    if _looks_like_hostname(value):
        return False
    return (
        _STRING_MODULE_RE.match(value) is not None
        and value.startswith(_DYNAMIC_PREFIXES)
    )


#: Files outside Python that also dispatch Python modules: CI workflows,
#: composite actions (G10), and the Makefile. They are real callers — a script
#: invoked only from `.github/workflows/*.yml` or `.github/actions/**/action.yml`
#: is live, and ignoring them was measured to make every roster-driven guard
#: look unreachable (the roster is invoked from YAML only). G10 (2026-11-26)
#: moved deep-audit/live-smoke steps into composites; without the actions glob
#: `ops.ci.resolve_production_targets` became falsely unreachable.
_NON_PYTHON_DISPATCHERS = (
    ".github/workflows/*.yml",
    ".github/actions/**/action.yml",
    "Makefile",
)

#: Agent-protocol dispatchers (unreachable-module audit, 2026-12-07): the
#: pre-commit config and the committed git hooks run on every commit/push, the
#: constitution (rules.yml) is the contract every agent session executes, and a
#: skill's SKILL.md ``entry:`` is what the skill runtime launches. Each one is a
#: live caller by definition — ignoring them reported 22 hook-/protocol-invoked
#: scripts (claim_lease, check_ci_failures, scan_secret_logs …) as dead code.
MANUAL_TOOLS_REGISTRY = "docs/runbooks/manual_tools.yml"
_MANUAL_TOOL_PATH_RE = re.compile(r"^\s*-?\s*path:\s*([\w./-]+\.py)\s*$", re.MULTILINE)

_PROTOCOL_DISPATCHERS = (
    ".pre-commit-config.yaml",
    ".githooks/*",
    ".github/constitution/rules.yml",
    "skills/*/SKILL.md",
    # Dead-code audit batch 11 (#892): the operator manual-tools registry. Each
    # entry is a tool a human/agent runs on demand (login, vault, backup,
    # release); tests/test_manual_tools_registry.py keeps it honest (path
    # exists, purpose/when/command present). Only `path:` lines count.
    MANUAL_TOOLS_REGISTRY,
)

#: Shell scripts are INTERMEDIATE callers, never anchors: a ``.sh`` is live only
#: when a live caller (workflow, hook, constitution, Python module or another
#: live ``.sh``) names it. Treating every ``.sh`` as an anchor would resurrect
#: the dead scripts that only a dead shell wrapper still mentions.
_SHELL_DISPATCHER_GLOBS = (
    "scripts/**/*.sh",
    "ops/**/*.sh",
    "apps/**/*.sh",
    ".github/**/*.sh",
    "skills/**/*.sh",
)

# বাংলা মন্তব্য: ops/ ও apps/ ডিরেক্টরির স্ক্রিপ্টগুলোও ডিসপ্যাচার থেকে শনাক্ত করতে ops ও apps যোগ করা হলো।
_PY_PATH_TOKEN_RE = re.compile(
    r"[\w./-]*(?:scripts|ops|apps|core|gateway|browser|skills|tests|tooling|infra)/[\w./-]+\.py"
)
_PY_MODULE_TOKEN_RE = re.compile(r"\bpython(?:\d+(?:\.\d+)*)?\s+-m\s+([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)")
_PY_BASENAME_RE = re.compile(r"(?<![\w.-])[\w-]+\.py\b")
_SH_TOKEN_RE = re.compile(r"[\w./-]*[\w-]+\.sh\b")
_SKILL_ENTRY_RE = re.compile(r"^\s*entry:\s*[\"']?([^\s\"']+)", re.MULTILINE)


def _is_pathspec_exclusion(text: str, start: int) -> bool:
    """``':!scripts/x.py'`` is a git pathspec EXCLUDING the file — not a call."""
    return text[max(0, start - 2):start] in (":!", ":^") or text[
        max(0, start - 10):start
    ].endswith(":(exclude)")

#: Top-level names that belong to this repo, derived from the module map and the
#: derived sys.path roots. Populated by :func:`compute_first_party_heads`.
_FIRST_PARTY_HEADS: Set[str] = set()


def compute_first_party_heads(modules: Dict[str, Path]) -> Set[str]:
    """Derive every top-level import name that resolves to OUR code.

    Two families exist and both must be represented:

    * ``core.*`` / ``gateway.*`` / ``skills.*`` — absolute package names.
    * ``api.*``, ``database.*``, ``models.*`` … — names written relative to the
      ``core/`` sys.path root (521 + 156 + 123 references). They are ours even
      though their first segment is not a top-level directory, because the
      runtime inserts ``core/`` on ``sys.path``.

    Only the FIRST path-root segment contributes a head. Stripping arbitrary deep
    namespace prefixes (``apps.core.tools.mcp.`` -> ``mcp``) made ``mcp`` look
    first-party, so the real third-party ``mcp`` SDK's absence was reported as a
    dangling reference (measured: 13 false dangling refs across 4 files).
    """
    heads: Set[str] = {name.split(".")[0] for name in modules}
    for prefix in _PATH_ROOTS:
        stripped = prefix.strip(".")
        if not stripped or "." in stripped:
            # Deeper namespace roots (used only to resolve sibling imports) must
            # not nominate new top-level names.
            continue
        for name in modules:
            if name.startswith(prefix):
                rest = name[len(prefix):]
                if rest:
                    heads.add(rest.split(".")[0])
    return heads


#: Top-level names that are installed third-party packages, derived from the
#: running interpreter. Used only to explain WHY a name is external.
_THIRD_PARTY_HEADS: Set[str] = set()

#: Standard-library top-level names, derived from the interpreter (never listed).
_STDLIB_HEADS: Set[str] = set()


#: Top-level names of DECLARED dependencies, derived from lock/requirements files.
#: A dependency that is declared but not installed in the analysis environment
#: (``mcp`` is installed by CI inline, not via a lock file) is external — not a
#: dangling first-party reference. Deriving this from the repo replaces guessing.
_DECLARED_DEPS: Set[str] = set()

_REQUIREMENT_GLOBS = (
    "*requirements*.txt",
    "*requirements*.lock",
    "requirements*.txt",
)


def compute_declared_deps(root: Path) -> Set[str]:
    """Derive dependency names from every requirements/lock file in the repo."""
    names: Set[str] = set()
    seen_files: Set[Path] = set()
    for pattern in _REQUIREMENT_GLOBS:
        for path in root.rglob(pattern):
            if path in seen_files or "node_modules" in path.parts:
                continue
            seen_files.add(path)
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for line in text.splitlines():
                line = line.strip()
                # NOTE: filter on "://", not on "http" — the latter also skipped
                # the very common package ``httpx`` (measured: httpx was declared
                # in 8 requirements files and still reported as unknown).
                if not line or line.startswith(("#", "-", "git+")) or "://" in line:
                    continue
                # ``package==1.2`` / ``package[extra]>=1`` / ``package ; marker``
                name = re.split(r"[=<>!~\[\];\s]", line, maxsplit=1)[0].strip()
                if name:
                    names.add(name.lower())
    return _add_import_aliases(names)


#: Distribution name -> import name, for the cases PyPI does not encode in the
#: package metadata. Only entries whose import differs from the distribution.
_DIST_IMPORT_ALIASES = {
    "pyyaml": "yaml",
    "beautifulsoup4": "bs4",
    "pillow": "pil",
    "python-dotenv": "dotenv",
    "python-dateutil": "dateutil",
    "python-jose": "jose",
    "python-multipart": "multipart",
    "protobuf": "google",
    "psycopg2-binary": "psycopg2",
    "msgpack-python": "msgpack",
    "attrdict": "attr",
    "opencv-python": "cv2",
    "opencv-python-headless": "cv2",
    "scikit-learn": "sklearn",
    "sentence-transformers": "sentence_transformers",
    "python-telegram-bot": "telegram",
    "restrictedpython": "restrictedpython",
    "duckduckgo-search": "duckduckgo_search",
    "ddgs": "ddgs",
    "pymupdf": "fitz",
    "edge-tts": "edge_tts",
    "google-cloud-storage": "google",
    "google-cloud-firestore": "google",
    "google-cloud-pubsub": "google",
    "google-api-core": "google",
    "google-auth": "google",
    "supabase-auth": "supabase_auth",
}


def _add_import_aliases(dist_names: Set[str]) -> Set[str]:
    """Add the *import* name for every declared distribution.

    A requirements file lists DISTRIBUTION names; code imports MODULE names, and
    the two differ often enough to matter (measured on this repo: ``pyyaml``,
    ``beautifulsoup4``, ``python-dotenv``, ``python-dateutil`` were all declared
    while their import names were treated as unknown). Without this, a declared
    dependency is reported as UNVERIFIED, which is noise on every run.
    """
    out = set(dist_names)
    # PyPI metadata is authoritative when available; the static map covers the
    # common cases without requiring the package to be installed.
    try:
        from importlib.metadata import packages_distributions

        for import_name, dists in packages_distributions().items():
            if any(d.lower() in dist_names for d in dists):
                out.add(import_name.lower())
    except Exception as exc:
        import logging
        logging.getLogger(__name__).debug("Suppressed exception (%s)", type(exc).__name__)
    for dist, import_name in _DIST_IMPORT_ALIASES.items():
        if dist in dist_names:
            out.add(import_name.lower())
    return out


def compute_stdlib_heads() -> Set[str]:
    """Derive stdlib top-level module names from the running interpreter."""
    names = set(getattr(sys, "stdlib_module_names", set()) or set())
    # Older interpreters lack stdlib_module_names; fall back to the build-in names
    # plus the stdlib directory listing.
    if not names:
        import sysconfig

        stdlib = sysconfig.get_paths().get("stdlib")
        if stdlib:
            try:
                names = {p.stem for p in Path(stdlib).iterdir() if p.is_dir() or p.suffix == ".py"}
            except OSError:
                names = set()
    return names


def compute_third_party_heads(root: Optional[Path] = None) -> Set[str]:
    """Derive external top-level package names from requirements + interpreter.

    REPRODUCIBILITY: the interpreter is only a fallback. If externality were read
    from ``sys.modules``/``pkgutil`` alone, the verdict would depend on whichever
    packages happen to be installed on the analysing machine — measured: a venv
    without ``httpx`` moved 30+ references from "external" into "unverified" and
    changed the committed ``docs/generated/architecture_gap_map.json``. A tool
    whose output depends on the local venv cannot be a CI gate.

    Import shadowing is why this matters: when a repo directory shares its name
    with an installed package, the name is ambiguous. The historical case was
    ``core/github/`` (deleted in #1612): ``from github import Github`` is PyGithub
    (external), while ``from github.constitution import ...`` was ours. Resolving the ambiguity
    by filesystem alone produced 60 false dangling references, including
    ``apps.core.api.routes.dock_integrations -> github.Github`` where ``github`` is
    simply not installed in the analysis environment.
    """
    names: Set[str] = set()
    # Requirements first: this is the same on every machine and on CI.
    names |= set(_DECLARED_DEPS)
    for mod in sorted(sys.modules):
        names.add(mod.split(".")[0])
    try:
        import pkgutil

        for info in pkgutil.iter_modules():
            names.add(info.name)
    except Exception as exc:
        import logging
        logging.getLogger(__name__).debug("Suppressed exception (%s)", type(exc).__name__)
    # ``pkgutil`` enumerates the CURRENT WORKING DIRECTORY's top-level packages
    # too, so running this tool from the repo root made ``core`` look third-party
    # and every ``core.*`` import was silently excluded from gap checking
    # (measured: it hid a genuinely absent ``core/llm/language_model.py``).
    # Our own top-level packages are never third-party.
    base = root or ROOT
    try:
        for child in sorted(base.iterdir()):
            if child.is_dir() and (child.name in names):
                names.discard(child.name)
    except OSError as exc:
        import logging
        logging.getLogger(__name__).debug("Suppressed exception (%s)", type(exc).__name__)
    return names


def _module_exists_on_disk(dotted: str, root: Optional[Path] = None) -> bool:
    """Second opinion from the filesystem: does ``dotted`` exist as a .py or dir?

    ``modules`` only holds production modules, so a name that exists but was
    filtered out (or a package directory without ``__init__.py``) must not be
    reported as missing.
    """
    base = root or ROOT
    for prefix in _PATH_ROOTS:
        rel = f"{prefix}{dotted}".replace(".", "/")
        candidate = base / rel
        if candidate.with_suffix(".py").exists() or (candidate / "__init__.py").exists():
            return True
    return False


#: Optional integrations that genuinely may be absent at runtime. Derived list is
#: not possible for a package that is imported behind a try/except; instead such
#: refs are collected as UNVERIFIED rather than failed.
def _is_declared_dependency(dotted: str) -> bool:
    return dotted.split(".")[0].lower() in _DECLARED_DEPS


def _names_existing_directory(dotted: str) -> bool:
    """True when ``dotted`` resolves to a directory (package) that exists."""
    rel = dotted.replace(".", "/")
    if (ROOT / rel).is_dir():
        return True
    for prefix in _PATH_ROOTS:
        if (ROOT / (prefix.replace(".", "/") + rel)).is_dir():
            return True
    return False


def _is_first_party_reference(dotted: str) -> bool:
    """True when ``dotted`` could name one of OUR packages.

    A name is first-party when its root is a directory (or module) in this repo.
    Third-party and stdlib roots are excluded, and a root that is BOTH ours and
    installed externally (historically ``core.github`` vs PyGithub) is resolved in favour of
    ours only when the full name exists — otherwise it is ambiguous and dropped
    rather than reported as a breakage we cannot prove.
    """
    head = dotted.split(".")[0]
    # EXCLUSION WINS. stdlib/third-party names are disqualifying even when a repo
    # directory shares the name: ``core/tools/social/`` and ``core/services/``
    # shadow nothing at runtime, but registering namespace roots made
    # ``email.mime.text`` and ``logging.config`` look like first-party breakage
    # (measured: 8 false positives). Runtime import order decides these cases, and
    # stdlib always wins.
    if head in _STDLIB_HEADS or head in _THIRD_PARTY_HEADS or head.lower() in _DECLARED_DEPS:
        return False
    # A NAME THAT NAMES A DIRECTORY OF OURS IS NOT MISSING. ``ops.agents`` is
    # a namespace package; the module map keys repo-relative *files*, so the
    # package itself never appears in it and looked deleted (measured: 5 false
    # positives). Checked against every derived root, not just the repo root.
    if _names_existing_directory(dotted):
        return False
    return head in _FIRST_PARTY_HEADS


def extract_edges(
    module: str,
    source: str,
    modules: Dict[str, Path],
    missing: Optional[List[str]] = None,
    opaque: Optional[List[str]] = None,
    unverified: Optional[List[str]] = None,
    hint_sink: Optional[List[str]] = None,
) -> Tuple[List[Edge], int]:
    """Return (edges, unparseable_flag) for one module source.

    ``missing`` collects first-party references that do NOT resolve — a module
    that was deleted or renamed while a mount table or import still names it.
    These used to be dropped silently, which meant the single most valuable gap a
    static analysis can find (a dangling reference) was invisible.

    ``opaque`` collects ``import_module(<non-literal>)`` frames. Such a call can
    reach an unknown set of modules; the caller treats the frame as reaching its
    whole subtree, conservatively, rather than declaring those modules dead.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return [], 1

    edges: List[Edge] = []
    missing = missing if missing is not None else []
    opaque = opaque if opaque is not None else []
    unverified = unverified if unverified is not None else []
    hints: List[str] = []

    def add(dst: Optional[str], kind: str) -> None:
        if dst and dst != module:
            edges.append(Edge(module, dst, kind))

    def add_missing(raw: str, kind: str) -> None:
        """Record an unresolved reference, splitting three ways.

        1. stdlib / installed third-party / declared requirement -> not our
           problem, silent.
        2. our own name that should resolve but does not -> DANGLING (a real
           defect: a deleted or renamed module still named by live code).
        3. neither ours nor importable here (``mcp`` is installed inline by CI,
           ``ossinsight`` is optional) -> UNVERIFIED, never a failure. Failing on
           these trains people to ignore the guard, which is how a guard dies.
        """
        root_head = raw.split(".")[0]
        # EXTERNAL CHECK FIRST: a name that is stdlib/installed is external even
        # when a repo package shares the name (``core/tools/social/`` vs ``email``).
        # Runtime import order always prefers stdlib, so this cannot be our module.
        if root_head in _STDLIB_HEADS:
            return
        ours = root_head in _FIRST_PARTY_HEADS
        if not ours:
            if root_head in _STDLIB_HEADS or root_head in _THIRD_PARTY_HEADS:
                return
            if root_head.lower() in _DECLARED_DEPS:
                return
            # Nothing to resolve it against; record, never fail.
            if raw not in unverified:
                unverified.append(raw)
            return
        if _names_existing_directory(raw) or _module_exists_on_disk(raw):
            return
        if raw not in missing:
            missing.append(raw)

    def add_unresolved_hint(raw: str) -> None:
        # HINTS are strings that merely resemble a module path. They belong in
        # their own bucket: `unverified` means "external package we cannot
        # check", and mixing the two made a control-plane vocabulary
        # ("browser.session.close") look like an unresolvable dependency.
        if raw not in hints:
            hints.append(raw)

    # Import nodes that sit inside a ``try: ... except ImportError`` block are
    # OPTIONAL by construction: the author already decided the module may be
    # absent. Reporting them as defects teaches people to ignore the report
    # (measured: 6 of the 13 "defects" were deliberate fallback chains).
    nodes = list(ast.walk(tree))  # বাংলা: একই মডিউলের AST দুবার traverse নয়।
    optional_nodes: Set[int] = set()
    for node in nodes:
        if not isinstance(node, ast.Try):
            continue
        handles_import_error = any(
            (isinstance(h.type, ast.Name) and h.type.id == "ImportError")
            or (isinstance(h.type, ast.Tuple) and any(
                isinstance(e, ast.Name) and e.id in {"ImportError", "ModuleNotFoundError"}
                for e in h.type.elts
            ))
            or (isinstance(h.type, ast.Attribute) and h.type.attr == "ImportError")
            or h.type is None  # bare except
            for h in node.handlers
        )
        if not handles_import_error:
            continue
        for child in ast.walk(node):
            if isinstance(child, (ast.Import, ast.ImportFrom)):
                optional_nodes.add(id(child))

    # TYPE_CHECKING-only imports never run at runtime: they are type
    # vocabulary, not import-order edges. The edge itself still exists —
    # reachability must keep the target module alive (get_type_hints,
    # docs) — so it is recorded under its own kind that find_cycles
    # excludes. Measured on #1969: phantom SCC members were type-only
    # imports (e.g. execution_recorder -> conversation_orchestrator).
    type_checking_nodes: Set[int] = set()
    for node in nodes:
        if not isinstance(node, ast.If):
            continue
        test = node.test
        is_type_checking = (
            (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING")
            or (isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING")
        )
        if not is_type_checking:
            continue
        for child in ast.walk(node):
            if isinstance(child, (ast.Import, ast.ImportFrom)):
                type_checking_nodes.add(id(child))

    def _import_kind(node: ast.AST) -> str:
        return "type_checking" if id(node) in type_checking_nodes else "import"

    def _is_optional(node: ast.AST) -> bool:
        return id(node) in optional_nodes

    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                dst = resolve_module(alias.name, modules, strict=True)
                if dst is None:
                    # ``import dynamic_router as dr`` written inside
                    # scripts/agents/: a bare name that only resolves relative to
                    # its own package's directory. Existing files were being
                    # reported missing because only root-relative roots were tried.
                    pkg = ".".join(module.split(".")[:-1])
                    sibling = f"{pkg}.{alias.name}" if pkg else alias.name
                    if sibling in modules:
                        dst = sibling
                add(dst, _import_kind(node))
                if dst is None and not _is_optional(node):
                    add_missing(alias.name, "import")

        elif isinstance(node, ast.ImportFrom):
            if node.level or not node.module:
                # RELATIVE import (``from . import studio_data``). Resolved
                # against the importing module's own package: dropping these made
                # real, live imports look non-existent (measured: 6 false
                # dangling references in gateway/service/frontend_compat.py).
                if node.level:
                    pkg_parts = module.split(".")
                    # ``from .`` = the module's package; ``from ..`` = one higher.
                    # বাংলা মন্তব্য: package-এর __init__.py-র module নাম নিজেই
                    # package (``browser.runtime``), তাই তার ``from .config`` মানে
                    # ``browser.runtime.config`` — parent নয়। আগে শেষ অংশ কেটে
                    # ``browser.config`` বানানো হতো, ফলে __init__ থেকে re-export
                    # হওয়া প্রতিটা live submodule ভুলভাবে "unreachable" দেখাত
                    # (measured 2026-12-07: browser.runtime.* সহ একাধিক false positive)।
                    own_path = modules.get(module)
                    is_pkg_init = own_path is not None and own_path.name == "__init__.py"
                    container = pkg_parts if is_pkg_init else pkg_parts[:-1]
                    drop = node.level - 1
                    base_parts = container if drop == 0 else container[:-drop]
                    if base_parts and node.module:
                        base_parts = base_parts + node.module.split(".")
                    base = ".".join(base_parts)
                    for alias in node.names:
                        if alias.name == "*":
                            if base in modules:
                                add(base, _import_kind(node))
                            continue
                        cand = f"{base}.{alias.name}" if base else alias.name
                        if cand in modules:
                            add(cand, _import_kind(node))
                        elif base in modules:
                            add(base, _import_kind(node))
                    continue
                continue
            for alias in node.names:
                if alias.name == "*":
                    dst = resolve_module(node.module, modules, strict=True)
                    add(dst, _import_kind(node))
                    if dst is None:
                        add_missing(node.module, "import")
                    continue
                # Resolve the MODULE first. Falling back to a shorter prefix
                # turns ``from core.removed import x`` into an edge to ``core``,
                # which silently buries a dangling reference (measured: every
                # dangling import looked satisfied by the bare package root).
                dst = resolve_module(node.module, modules, strict=True)
                if dst is None:
                    # ``from ops.advanced_analysis import duplicate_logic_detector``:
                    # the package is a NAMESPACE package (no __init__.py), so it is
                    # never a module key — but the imported name is a real submodule.
                    # Dropping this edge made live, lazily-imported submodules look
                    # unreachable (measured 2026-12-07: duplicate_logic_detector,
                    # imported inside scripts/ci/detect_new_duplicates.py).
                    sub = resolve_module(f"{node.module}.{alias.name}", modules, strict=True)
                    if sub is not None:
                        add(sub, "import")
                        continue
                    if _is_optional(node):
                        # Deliberate fallback chain: not a defect.
                        continue
                    # Report the MODULE, not ``module.Symbol``. ``from X import Y``
                    # may pull a class, function or constant out of X, and
                    # deciding which without a symbol table is guesswork —
                    # measured: guessing produced 32 false positives, every one of
                    # them a live module plus a legitimate symbol name.
                    add_missing(node.module, "import")
                    continue
                if alias.name[:1].isupper() and f"{dst}.{alias.name}" not in modules:
                    # ``from core.llm.language_model import LanguageModel`` — the
                    # module resolves, the imported name is a class. Never a gap.
                    add(dst, _import_kind(node))
                    continue
                submod = f"{dst}.{alias.name}"
                if submod in modules:
                    # ``from pkg import submodule`` -> prefer the submodule node.
                    dst = submod
                # NOTE: when ``dst`` resolves but ``dst.alias`` does not, that is
                # NOT reported. ``from apps.core.config import settings`` imports a
                # symbol, not a module, and functions/classes/variables are
                # lowercase about as often as they are capitalised. Deciding
                # "deleted submodule vs imported symbol" needs a per-module symbol
                # table; without one, guessing produced 2862 false positives on
                # this repo (``logger``, ``is_safe_url_resolved``, ...). The
                # module-level check below catches the real defect — a module
                # that no longer exists — with no false positives.
                add(dst, _import_kind(node))

        elif isinstance(node, ast.Call):
            # importlib.import_module("api.routes.x") and friends
            func = node.func
            name = getattr(func, "attr", None) or getattr(func, "id", None)
            if name in {"import_module", "__import__"} and node.args:
                arg = node.args[0]
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    dst = resolve_module(arg.value, modules, strict=True)
                    add(dst, "dynamic")
                    if dst is None:
                        add_missing(arg.value, "dynamic")
                else:
                    # Non-literal target: unknown, but definitely not "dead".
                    opaque.append(module)

        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            # PATH-JOINED FILE REFERENCES: ``REPO_ROOT / "scripts" / "tower" / "x.py"``
            # fed to ``spec_from_file_location`` / ``runpy`` / subprocess. Each
            # segment is a separate Constant, so the single-string rule below never
            # saw the path. Measured: scripts.ci.bridge_landing_watchdog loads
            # scripts/tower/work_queue_query_reference.py at import time this way,
            # and the reference was reported unreachable. Only trailing literal
            # segments ending in ``.py`` count — a partial join is not an edge.
            parts: List[str] = []
            cur: ast.AST = node
            while isinstance(cur, ast.BinOp) and isinstance(cur.op, ast.Div):
                if isinstance(cur.right, ast.Constant) and isinstance(cur.right.value, str):
                    parts.insert(0, cur.right.value)
                    cur = cur.left
                else:
                    break
            if isinstance(cur, ast.Constant) and isinstance(cur.value, str):
                parts.insert(0, cur.value)
            if len(parts) >= 2 and parts[-1].endswith(".py"):
                via_path = _module_from_path_token("/".join(p.strip("/") for p in parts), modules)
                if via_path:
                    add(via_path, "string")

        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            # SCRIPT PATHS stored as data. The dispatcher pattern — a list of
            # ``"scripts/ci/<name>.py"`` strings that a runner iterates — used to
            # contribute NO edges, so every module invoked that way was reported
            # unreachable. Measured: `ops.ci.guard_inventory` was newly
            # created, correctly registered in run_all_guards.py, and still
            # reported as dead code by --check.
            if node.value.endswith(".py") and "/" in node.value:
                via_path = _module_from_path_token(node.value, modules)
                if via_path:
                    add(via_path, "string")
                    continue
            # Module paths stored as data (the router mount table, plugin lists).
            if _is_dynamic_module_string(node.value):
                # Verb-like trailing segments are capability/event names, not
                # modules: ``"browser.session.close"`` is a capability id whose
                # first segment happens to be a real package. Measured: two such
                # strings were excused into the UNVERIFIED bucket, which is how a
                # control-plane vocabulary silently pollutes the dependency report.
                dst = resolve_module(node.value, modules, strict=True)
                if dst is not None:
                    # Resolution is the authority. Vocabulary must never veto a
                    # real module: `api.routes.health` ends in the verb "health"
                    # but IS a module, and an earlier verb-only rule dropped that
                    # edge (measured regression).
                    add(dst, "string")
                    continue
                if _looks_like_callable_name(node.value):
                    add_unresolved_hint(node.value)
                    continue
                add(None, "string")
                # A string that merely LOOKS like a module path is a guess. It
                # becomes a HINT, never a dangling reference: the measured
                # failure mode was this tool's own test fixtures
                # ({"core.tests.test_x": ...}) being reported as deleted modules.
                if _is_first_party_reference(node.value):
                    add_unresolved_hint(node.value)

    # Deduplicate identical (src, dst, kind) triples.
    if hint_sink is not None:
        hint_sink.extend(hints)
    return list({(e.src, e.dst, e.kind): e for e in edges}.values()), 0


def _shell_nodes(root: Path) -> Dict[str, Path]:
    """Every tracked-tree shell script, keyed by its repo-relative posix path."""
    nodes: Dict[str, Path] = {}
    for pattern in _SHELL_DISPATCHER_GLOBS:
        for path in sorted(root.glob(pattern)):
            if path.is_file() and "__pycache__" not in path.parts:
                nodes[path.relative_to(root).as_posix()] = path
    return nodes


def _resolve_relative_token(
    token: str, here: Path, root: Path, known: Set[str]
) -> Optional[str]:
    """Resolve a path token root-relative first, then relative to ``here``'s dir."""
    norm = token.removeprefix("./")
    while norm.startswith("../"):
        norm = norm.removeprefix("../")
    if norm in known:
        return norm
    try:
        rel = (here.parent / Path(token).name).relative_to(root).as_posix()
    except ValueError:
        return None
    return rel if rel in known else None


def _strict_module_from_rel(rel: str, modules: Dict[str, Path]) -> Optional[str]:
    """Exact module for a repo-relative ``.py`` path — no longest-prefix fallback.

    Prefix matching would turn a skill-relative ``scripts/dispatch.py`` into an
    edge to the bare ``scripts`` package and silently hide the real target.
    """
    norm = rel.removeprefix("./")
    while norm.startswith("../"):
        norm = norm.removeprefix("../")
    if not norm.endswith(".py"):
        return None
    dotted = norm[: -len(".py")].replace("/", ".").removesuffix(".__init__")
    return resolve_module(dotted, modules, strict=True)


def _module_from_relative_py(
    token: str, here: Path, root: Path, modules: Dict[str, Path]
) -> Optional[str]:
    """``scripts/x.py`` inside skills/s/SKILL.md or ``$(dirname "$0")/x.py`` in a .sh."""
    try:
        rel = (here.parent / token).relative_to(root).as_posix()
    except ValueError:
        return None
    return _strict_module_from_rel(rel, modules)


def _shell_edges_from_text(
    src: str, here: Path, text: str, root: Path, shells: Dict[str, Path]
) -> List[Edge]:
    """Edges from any caller into the shell scripts it names (kind ``shell``)."""
    edges: List[Edge] = []
    known = set(shells)
    for match in _SH_TOKEN_RE.finditer(text):
        rel = _resolve_relative_token(match.group(0), here, root, known)
        if rel and "@" + rel != src:
            edges.append(Edge(src=src, dst="@" + rel, kind="shell"))
    return edges


def extract_dispatcher_edges(root: Path, modules: Dict[str, Path]) -> List[Edge]:
    """Edges from non-Python dispatchers (workflows, Makefile) into modules.

    A shell/YAML file cannot be parsed as Python, but it names the scripts or
    ``python -m`` modules it runs, and that *is* the call graph. Without this,
    the only caller of ``run_all_guards.py`` (and therefore of 60+ guards) is
    invisible, so the guardian reports its own roster as dead code.
    Synthetic source ids use prefixed file paths to avoid module-name collisions.
    Agent-protocol dispatchers (pre-commit, git hooks, constitution, SKILL.md) are
    anchors too; shell scripts are intermediate ``@…sh`` nodes counted only
    when reached from a live caller (``shell`` edges).
    """
    edges: List[Edge] = []
    shells = _shell_nodes(root)
    callers: List[Tuple[Path, bool]] = []  # (file, allow dir-relative .py)
    for pattern in _NON_PYTHON_DISPATCHERS:
        callers.extend((p, False) for p in sorted(root.glob(pattern)))
    for pattern in _PROTOCOL_DISPATCHERS:
        callers.extend((p, True) for p in sorted(root.glob(pattern)) if p.is_file())
    seen_callers: Set[Path] = {p for p, _ in callers}
    callers.extend((p, True) for p in shells.values() if p not in seen_callers)
    for path, dir_relative in callers:
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if path.name == "SKILL.md":
            # Only the frontmatter ``entry:`` is launched by the skill runtime;
            # prose like "thin wrapper over scripts/x.py" is documentation.
            text = "\n".join(_SKILL_ENTRY_RE.findall(text))
        elif path.relative_to(root).as_posix() == MANUAL_TOOLS_REGISTRY:
            # Only the registry's ``path:`` keys are entrypoints; purpose/when
            # prose that names other scripts must not resurrect them.
            text = "\n".join(_MANUAL_TOOL_PATH_RE.findall(text))
        src = "@" + path.relative_to(root).as_posix()
        targets: Set[str] = set()
        for match in _PY_PATH_TOKEN_RE.finditer(text):
            if _is_pathspec_exclusion(text, match.start()):
                continue
            token = match.group(0).removeprefix("./")
            if dir_relative:
                # Protocol files and shells: exact matches only (dir-relative
                # first, as a skill's ``entry:`` is relative to its folder).
                dst = _module_from_relative_py(token, path, root, modules)
                dst = dst or _strict_module_from_rel(token, modules)
            else:
                dst = _module_from_path_token(token, modules)
            if dst:
                targets.add(dst)
        # ``python -m`` reaches only first-party modules.
        targets.update(m for m in _PY_MODULE_TOKEN_RE.findall(text) if m in modules)
        if dir_relative:
            for match in _PY_BASENAME_RE.finditer(text):
                if _is_pathspec_exclusion(text, match.start()):
                    continue
                dst = _module_from_relative_py(match.group(0), path, root, modules)
                if dst:
                    targets.add(dst)
        edges.extend(Edge(src=src, dst=dst, kind="dispatch") for dst in sorted(targets))
        edges.extend(_shell_edges_from_text(src, path, text, root, shells))
    # Python modules that shell out to a .sh (subprocess / os.system) call it.
    for module, mpath in sorted(modules.items()):
        full = mpath if mpath.is_absolute() else root / mpath
        try:
            text = full.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if ".sh" in text:
            edges.extend(_shell_edges_from_text(module, full, text, root, shells))
    # বাংলা মন্তব্য (audit B2, 2026-11-26): Python dispatcher-এর PYTHONPATH import-ও edge।
    # run_guards.py মতো runner run_all_guards.py-কে import করে — এটা মানা না পেলে
    # roster SSOT নিজেই 'unreachable' হয়ে যায় (লাইভ ইন্সট্যান্স)।
    # resolve via direct-path module id (sys.path trick) — dotted fallback নয়।
    for path in sorted((root / "scripts" / "ci").glob("run_*.py")):
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        src = "@" + path.relative_to(root).as_posix()
        for m in re.finditer(
            r"^\s*from\s+(run_all_guards|\w+)\s+import|^\s*import\s+(\w+)", text, re.M
        ):
            name = m.group(1) or m.group(2)
            target = root / "scripts" / "ci" / f"{name}.py"
            mod_id = f"ops.ci.{name}"
            if target.is_file() and mod_id in modules:
                edges.append(Edge(src=src, dst=mod_id, kind="dispatch"))
    return edges


def build_graph(root: Path) -> Report:
    """Parse every module and return the full edge set.

    Derivation order matters: scan roots and sys.path roots must exist before any
    edge is resolved, because :func:`resolve_module` consults ``_PATH_ROOTS``.
    """
    global _PATH_ROOTS, _OBSERVED_PATH_ROOTS

    report = Report()
    report.scan_roots = discover_scan_roots(root)
    _OBSERVED_PATH_ROOTS = scan_runtime_path_roots(root)
    _PATH_ROOTS = compute_path_roots(root)
    report.path_roots = _PATH_ROOTS

    modules = discover_modules(root)
    report.modules = modules
    global _FIRST_PARTY_HEADS, _THIRD_PARTY_HEADS, _MODULE_ALIASES
    _MODULE_ALIASES = discover_module_aliases(modules)
    _FIRST_PARTY_HEADS = compute_first_party_heads(modules)
    # ORDER MATTERS: declared requirements feed the external set, and the external
    # set decides whether a reference is checkable. Computing them after
    # ``_THIRD_PARTY_HEADS`` silently made every requirement "unknown".
    global _STDLIB_HEADS, _DECLARED_DEPS
    _STDLIB_HEADS = compute_stdlib_heads()
    _DECLARED_DEPS = compute_declared_deps(root)
    _THIRD_PARTY_HEADS = compute_third_party_heads(root)

    skipped: List[str] = []
    entrypoints, unresolved = derive_entrypoints(root, modules, skipped)
    report.entrypoints_found = entrypoints
    report.entrypoints_missing = unresolved
    report.entrypoints_skipped = skipped
    if not entrypoints:
        # Degrade loudly: without anchors every module looks dead, which would be
        # a far worse failure than using a documented fallback.
        report.entrypoints_found = [m for m in _FALLBACK_ENTRYPOINTS if m in modules]
        report.entrypoints_missing.append(
            "WARNING: service registry unavailable; fell back to built-in entrypoints"
        )

    kind_counts: Dict[str, int] = defaultdict(int)
    missing: List[str] = []
    opaque: List[str] = []
    unverified: List[str] = []
    hints: List[str] = []

    for module in sorted(modules):
        try:
            source = modules[module].read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        module_missing: List[str] = []
        module_opaque: List[str] = []
        module_unverified: List[str] = []
        module_hints: List[str] = []
        edges, _bad = extract_edges(
            module, source, modules, module_missing, module_opaque,
            module_unverified, module_hints,
        )
        for raw in module_hints:
            hints.append(f"{module} -> {raw}")
        for raw in module_missing:
            missing.append(f"{module} -> {raw}")
        for raw in module_unverified:
            unverified.append(f"{module} -> {raw}")
        opaque.extend(module_opaque)
        for edge in sorted(edges, key=lambda e: (e.dst, e.kind)):
            report.edges.append(edge)
            kind_counts[edge.kind] += 1

    # Non-Python dispatchers (CI workflows, Makefile, hooks, constitution,
    # skills; shell scripts as intermediate nodes) are callers too.
    for edge in extract_dispatcher_edges(root, modules):
        report.edges.append(edge)
        kind_counts[edge.kind] += 1
    dispatcher_ids = sorted(
        {"@" + p.relative_to(root).as_posix()
         for pattern in _NON_PYTHON_DISPATCHERS + _PROTOCOL_DISPATCHERS
         for p in root.glob(pattern)
         if p.is_file()}
    )
    report.entrypoints_found = sorted(
        {e for e in report.entrypoints_found if not e.startswith("@")}
    ) + dispatcher_ids

    report.edges.sort(key=lambda e: (e.src, e.dst, e.kind))
    report.edge_kind_counts = dict(sorted(kind_counts.items()))
    report.missing_refs = sorted(set(missing))
    report.unverified_refs = sorted(set(unverified))
    report.string_hints = sorted(set(hints))
    report.opaque_importers = sorted(set(opaque))
    return report


#: Top-level directories whose Python is deliberately standalone tooling/deploy
#: code, not part of the deployment import mesh. A module reached from none of
#: the live entrypoints but living here is intentional isolation, not a defect —
#: the old report could not say so, so every ``infra.*``/``ops.*`` script looked
#: like dead code (measured: all 13 unreachable modules were exactly this).
_TOOLING_TOP_DIRS = frozenset({
    "infra", "ops", "scripts", "tooling", "benchmarks", "evals",
    "migrations", "fixtures", "tools", "knowledge", "archives",
})

#: Runtime service packages. A module under one of these that nothing imports is
#: a *genuine* orphan — production code that should be wired up or removed, never
#: "tooling". This is the distinction that makes the unreachable list actionable.
_RUNTIME_TOP_DIRS = frozenset({"apps", "gateway", "browser"})


def _classify_unreachable(report: Report, unreachable: Set[str]) -> Dict[str, dict]:
    """Classify each unreachable module: intentional isolation vs real defect.

    The guardian's job is not "find code nobody imports" — half of that set is
    legitimate standalone tooling (deploy scripts, one-off operators, legacy
    fixtures). Reporting it as a defect trains people to ignore the report. So we
    split the unreachable set into:

    * ``intentional_isolated`` — under a tooling/deploy top directory
      (``infra/``, ``ops/`` …). Not part of the deployment import mesh by design.
    * ``production_orphan`` — under a runtime package (``apps/``, ``gateway/``,
      ``browser/``) and imported by nothing. *This* is the genuine gap: orphaned
      production code that should be wired up or deleted.
    * ``frozen_in_baseline`` — also present in the ratchet allow-list, i.e. a
      known, reason-tracked case (see ``ops/ops/architecture_gap_baseline.json``).

    ``frozen_in_baseline`` is orthogonal to category: a frozen module is still
    reported as intentional vs orphan so the *reason* is visible even when it is
    already accounted for.
    """
    baseline = set()
    try:
        bl = load_baseline()
        if bl:
            baseline = set(bl.get("unreachable_modules", []))
    except Exception:  # noqa: BLE001 - classification must never fail the guard
        baseline = set()
    out: Dict[str, dict] = {}
    for m in unreachable:
        top = m.split(".", 1)[0]
        if top in _RUNTIME_TOP_DIRS:
            cat = "production_orphan"
            reason = (
                f"module under runtime package '{top}/' is imported by nothing — "
                "candidate for wiring up or removal"
            )
        elif top in _TOOLING_TOP_DIRS:
            cat = "intentional_isolated"
            reason = (
                f"standalone tooling/deploy module under '{top}/' — not part of "
                "the deployment import mesh by design"
            )
        else:
            cat = "intentional_isolated"
            reason = f"module under '{top}/' has no deployment caller"
        out[m] = {
            "category": cat,
            "reason": reason,
            "frozen_in_baseline": m in baseline,
        }
    return dict(sorted(out.items()))


def compute_reachability(report: Report) -> Report:
    """Breadth-first from the derived entrypoints; classify everything else.

    Two conservative rules keep this from crying wolf:

    1. A module that calls ``import_module(<non-literal>)`` can reach anything
       under its own package, so its whole subtree is marked reachable. Measured
       on this repo that rescues ~695 modules that would otherwise be reported
       dead while running fine in production (``apps.core.models`` and
       ``apps.core.api.routes`` both import their own directory at import time).
    2. Reachability is not "has an importer". A module reached only through such
       an opaque call is live but unattributed; it is reported in ``floating``
       rather than being called dead.
    """
    outgoing: Dict[str, Set[str]] = defaultdict(set)
    incoming: Dict[str, Set[str]] = defaultdict(set)
    for edge in report.edges:
        outgoing[edge.src].add(edge.dst)
        incoming[edge.dst].add(edge.src)
    # বাংলা মন্তব্য: Python dotted import-এ parent __init__.py-ও চলে; শুধু বাস্তব
    # package initializer যুক্ত করি, sibling বা unrelated subtree নয়। Parent-এর
    # নিজের import-ও একই BFS-এ চলবে; প্রতিবার graph local হওয়ায় rerun idempotent।
    for module in report.modules:
        parent = module.rpartition(".")[0]
        while parent:
            path = report.modules.get(parent)
            if path is not None and path.name == "__init__.py":
                outgoing[module].add(parent)
                incoming[parent].add(module)
            parent = parent.rpartition(".")[0]
    report.incoming = dict(incoming)

    # Opaque importers (import_module(<non-literal>)) reach their own subtree.
    # The edge is *synthetic* — we never saw a concrete target — but we record it
    # on BOTH sides so the subtree becomes ATTRIBUTED to the importer instead of
    # floating with no parent. Without this, all 288 members of apps.core.* looked
    # "reachable but unattributed" because the dynamic import has no literal edge
    # (measured: this was 288 of the 289 "floating" modules).
    opaque_roots = [m for m in report.opaque_importers if m in report.modules]
    opaque_set = set(opaque_roots)
    opaque_subtree: Set[str] = set()
    for frame in opaque_roots:
        prefix = frame + "."
        for candidate in report.modules:
            if candidate.startswith(prefix):
                outgoing[frame].add(candidate)
                incoming[candidate].add(frame)
                opaque_subtree.add(candidate)

    entrypoints = list(report.entrypoints_found)
    # Multi-source BFS: track, for every reachable module, the SET of deployment
    # entrypoints that reach it. This is the attribution the old "floating" list
    # could not provide — it answers "which entrypoint makes X live?".
    origins: Dict[str, Set[str]] = defaultdict(set)
    queue: List[Tuple[str, str]] = []
    for ep in entrypoints:
        origins[ep].add(ep)
        queue.append((ep, ep))
    while queue:
        current, origin = queue.pop()
        for nxt in sorted(outgoing.get(current, ())):
            if origin not in origins[nxt]:
                origins[nxt].add(origin)
                queue.append((nxt, origin))

    non_test = set(report.modules)
    seen = set(origins.keys()) & non_test

    # বাংলা মন্তব্য: seen সেটে entrypoints/dangling নোড থাকতে পারে যা report.modules-এর
    # বাইরে — তাই reachable + unreachable == total_modules ইনভ্যারিয়েন্ট বজায় রাখতে
    # reachable-কে non_test-এর সাথে intersect করা হলো।
    report.reachable = seen
    report.incoming = dict(incoming)

    # Sort for determinism: the old version emitted a different order each run.
    report.unreachable = sorted(non_test - seen)
    # Floating = reachable, but with NO recorded importer AND not itself an
    # entrypoint. After attributing the opaque subtree this is empty in practice:
    # the 289 "unattributed" modules were all opaque-subtree members now pinned to
    # their opaque importer. A non-empty result here is the *real* floating set
    # (e.g. a genuinely orphaned entrypoint) and is worth investigating.
    report.floating = sorted(
        m for m in seen if m not in entrypoints and not incoming.get(m, set())
    )

    # Attribution map: every reachable module -> how it is live.
    attribution: Dict[str, dict] = {}
    for m in seen:
        if m in entrypoints:
            kind = "entrypoint"
        elif m in opaque_subtree and incoming.get(m, set()) <= opaque_set:
            kind = "opaque_subtree"
        else:
            kind = "import"
        attribution[m] = {
            "entrypoints": sorted(origins.get(m, set())),
            "via": sorted(incoming.get(m, set())),
            "kind": kind,
        }
    report.attribution = dict(sorted(attribution.items()))

    # Classification of the unreachable set: intentional tooling isolation vs a
    # genuine orphaned-production-code defect.
    report.unreachable_classification = _classify_unreachable(report, non_test - seen)
    return report


# ── output ──────────────────────────────────────────────────────────────────
def render_mermaid(report: Report) -> str:
    """Subsystem-level diagram built from the real graph (deterministic)."""
    lines = [
        "flowchart TD",
        "    %% SupremeAI Architecture Reality — derived from the import graph",
        "    %% Auto-generated by scripts/ci/architecture_gap_guardian.py",
        "    %% Deterministic: identical repo state produces identical bytes.",
        "    classDef live fill:#1b4332,stroke:#40916c,stroke-width:2px,color:#d8f3dc;",
        "    classDef floating fill:#7f4f24,stroke:#a68a64,stroke-width:2px,color:#ede0d4;",
        "    classDef dead fill:#5c0002,stroke:#ba181b,stroke-width:2px,color:#ffccd5,stroke-dasharray: 5 5;",
        "",
    ]
    entry_set = set(report.entrypoints_found)
    lines.append("    subgraph LiveEntry [Live Entrypoints]")
    for name in sorted(entry_set):
        lines.append(f'        {_nid(name)}["{name}"]')
    lines.append("    end")
    lines.append("")

    # Top-level subsystem rollup: count modules per 2-part prefix.
    rollup: Dict[str, Set[str]] = defaultdict(set)
    for module in report.reachable:
        parts = module.split(".")
        key = ".".join(parts[:2]) if len(parts) > 1 else parts[0]
        rollup[key].add(module)
    lines.append("    subgraph Subsystems [Reachable Subsystems (module counts)]")
    for key in sorted(rollup):
        lines.append(f'        {_nid(key)}["{key} · {len(rollup[key])} modules"]')
    lines.append("    end")
    lines.append("")

    for name in sorted(entry_set):
        parts = name.split(".")
        key = ".".join(parts[:2]) if len(parts) > 1 else parts[0]
        lines.append(f"    {_nid(name)} --> {_nid(key)}")
    lines.append("")

    if report.unreachable:
        lines.append("    subgraph Unreachable [Unreachable from LIVE entrypoints]")
        for name in report.unreachable[:40]:
            lines.append(f'        {_nid(name)}["{name}"]')
        if len(report.unreachable) > 40:
            lines.append(f'        _more["… {len(report.unreachable) - 40} more (see JSON)"]')
        lines.append("    end")
        lines.append("")

    for name in sorted(entry_set):
        lines.append(f"    class {_nid(name)} live;")
    for key in sorted(rollup):
        lines.append(f"    class {_nid(key)} live;")
    if report.unreachable:
        for name in report.unreachable[:40]:
            lines.append(f"    class {_nid(name)} dead;")
        lines.append("    class _more dead;")
    return "\n".join(lines) + "\n"


def _nid(dotted: str) -> str:
    return dotted.replace(".", "__")


README_PATH = ROOT / "README.md"
START_MARKER = "<!-- ARCHITECTURE_GAP_MAP:START -->"
END_MARKER = "<!-- ARCHITECTURE_GAP_MAP:END -->"


def update_readme(report: Report) -> bool:
    """Replace the README section between the markers with truthful numbers.

    The section previously published a hardcoded "7 LIVE | 7 GAPS" whose gap list
    was wrong in the most load-bearing way (it called the Redis and Supabase
    clients dead). Numbers here come from the same graph as ``--json``, so the
    README cannot drift from the tool.
    """
    if not README_PATH.exists():
        return False

    content = README_PATH.read_text(encoding="utf-8")
    if START_MARKER not in content or END_MARKER not in content:
        return False

    total = len(report.modules)
    # Service anchors and non-Python dispatchers are listed separately: nineteen
    # "@.github/workflows/..." ids in one line made the README table unreadable.
    dispatch_anchors = [e for e in report.entrypoints_found if e.startswith("@")]
    svc_anchors = [e for e in report.entrypoints_found if not e.startswith("@")]
    edge_summary = ", ".join(f"{k}: {v}" for k, v in sorted(report.edge_kind_counts.items()))
    live = len(report.reachable)
    pct = (100.0 * live / total) if total else 0.0
    dead = len(report.unreachable)

    block = f"""{START_MARKER}
### 🗺️ Architecture Reality & Gap Map (generated from the import graph)

> **Modules:** `{total}` | **Reachable from live entrypoints:** `{live}` ({pct:.1f}%) | **Unreachable:** `{dead}`<br>
> **Service entrypoints:** `{', '.join(svc_anchors) or 'none found'}` | **Dispatcher entrypoints:** `{len(dispatch_anchors)}` (CI workflows, Makefile, git hooks, constitution, skills)<br>
> **Edges:** `{len(report.edges)}` ({edge_summary})<br>
> _Generated by `scripts/ci/architecture_gap_guardian.py`. Recounted from every `import`, router-mount string and `importlib` call — no hand-maintained module list. Full data: `docs/generated/architecture_gap_map.json`._

```mermaid
{render_mermaid(report).strip()}
```
{END_MARKER}"""

    before = content.split(START_MARKER)[0]
    after = content.split(END_MARKER)[1]
    README_PATH.write_text(before + block + after, encoding="utf-8")
    return True


def build_json(report: Report) -> dict:
    total = len(report.modules)
    _cycles = find_cycles(report)
    return {
        "generated_by": "ops/ci/architecture_gap_guardian.py",
        "derivation": {
            "entrypoints_from": "config/service_registry.yaml",
            "scan_roots": list(report.scan_roots),
            "path_roots": list(report.path_roots),
            "opaque_importers": report.opaque_importers,
        },
        "graph": {
            "modules": total,
            "edges": len(report.edges),
            "edge_kinds": report.edge_kind_counts,
        },
        "entrypoints": {
            "found": sorted(report.entrypoints_found),
            "missing": sorted(report.entrypoints_missing),
        },
        "reachability": {
            "reachable": len(report.reachable),
            "unreachable": len(report.unreachable),
            "reachable_pct": round(100.0 * len(report.reachable) / total, 1) if total else 0.0,
        },
        # Circular dependencies (audit 2026-12-07, Batch 2). Lives in this same
        # artifact on purpose — no second registry file to drift out of date.
        "cycles": {
            "count": len(_cycles),
            "modules": sum(len(c) for c in _cycles),
            "components": [{"size": len(c), "members": c} for c in _cycles],
        },
        "gaps": {
            # A live import or mount-table entry naming a module that is gone.
            # The highest-signal category: it is a guaranteed runtime failure path.
            "dangling_references": report.missing_refs,
            "dangling_count": len(report.missing_refs),
            # ENVIRONMENT-DEPENDENT, informational only. A package that is
            # importable here but absent elsewhere moves in and out of this list
            # (measured: 87 entries in one venv, 98 in another — differing only by
            # sse_starlette). It is NOT part of the verdict: reachability, the
            # dangling set and the unreachable set are byte-identical across venvs.
            # Consumers must not gate on this key.
            "unverified_references": report.unverified_refs,
            "unverified_count": len(report.unverified_refs),
            "unverified_is_environment_dependent": True,
            # Capability-style dotted strings ("browser.session.close") that
            # resolve to nothing. Vocabulary, not dependencies; never a failure.
            "string_hints": report.string_hints,
            "string_hint_count": len(report.string_hints),
            # Declared services whose entrypoint maps to no real module.
            "unresolved_services": report.entrypoints_missing,
        },
        "reachable_but_unattributed": report.floating,
        "attribution_summary": _attribution_summary(report),
        "unreachable_summary": _unreachable_summary(report),
        "unreachable_modules": report.unreachable,
        "unreachable_classification": report.unreachable_classification,
        # Full attribution map: every reachable module -> its live origin(s).
        # The 289 "floating" modules of the previous version are here, each pinned
        # to the entrypoint that reaches it, so the live mesh is no longer opaque.
        "attribution": report.attribution,
    }


def _attribution_summary(report: Report) -> dict:
    """Roll up the attribution map into counts that answer the useful questions.

    * ``genuinely_unattributed`` — the *real* floating set (entrypoints aside);
      was 289 before the opaque-subtree fix, should be ~0 now.
    * ``by_kind`` — how many reachable modules are entrypoints, concrete imports,
      or only reachable through an opaque dynamic import.
    * ``by_entrypoint`` — which deployment entrypoint makes how many modules live.
      This is the headline: it shows the live mesh is anchored by a handful of
      services, and flags an entrypoint that reaches almost nothing (a candidate
      for review).
    """
    by_kind: Dict[str, int] = defaultdict(int)
    by_ep_dep: Dict[str, int] = defaultdict(int)
    by_ep_disp: Dict[str, int] = defaultdict(int)
    for info in report.attribution.values():
        by_kind[info["kind"]] += 1
        for ep in info["entrypoints"]:
            # Dispatcher anchors (``@…`` files) reference many scripts by regex,
            # so they legitimately anchor the broad CI surface; keep them apart
            # from the *deployment* entrypoints that anchor production traffic.
            if ep.startswith("@"):
                by_ep_disp[ep] += 1
            else:
                by_ep_dep[ep] += 1
    return {
        "reachable_total": len(report.attribution),
        "genuinely_unattributed": len(report.floating),
        "by_kind": dict(sorted(by_kind.items())),
        # Deployment entrypoints only: answers "which service makes X live?".
        "by_entrypoint_deployment": dict(
            sorted(by_ep_dep.items(), key=lambda kv: (-kv[1], kv[0]))
        ),
        # Non-Python dispatchers (workflows, Makefile, hooks, constitution,
        # skills): the broad CI surface, shown separately so it cannot drown out
        # the deployment anchors above.
        "by_entrypoint_dispatcher": dict(
            sorted(by_ep_disp.items(), key=lambda kv: (-kv[1], kv[0]))
        ),
    }


def _unreachable_summary(report: Report) -> dict:
    """Roll up the unreachable classification into actionable counts."""
    cats: Dict[str, int] = defaultdict(int)
    frozen = 0
    for info in report.unreachable_classification.values():
        cats[info["category"]] += 1
        if info["frozen_in_baseline"]:
            frozen += 1
    return {
        "total": len(report.unreachable_classification),
        "by_category": dict(sorted(cats.items())),
        "frozen_in_baseline": frozen,
        # The number that actually matters for "is the repo rotting?": orphaned
        # production code that is neither frozen nor intentional tooling.
        "actionable_orphans": cats.get("production_orphan", 0) - sum(
            1 for i in report.unreachable_classification.values()
            if i["category"] == "production_orphan" and i["frozen_in_baseline"]
        ),
    }


# ── baseline / ratchet ──────────────────────────────────────────────────────
def _current_git_sha() -> str:
    try:
        out = subprocess.run(  # nosec B603 B607 - static argv
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=30, check=False
        )
        return out.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def load_baseline() -> Optional[dict]:
    try:
        return json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def check_against_baseline(report: Report, baseline: Optional[dict]) -> List[str]:
    """Return regressions: modules that became unreachable since the baseline.

    Dangling references are checked separately and are NEVER baselined — a live
    import pointing at a module that does not exist is always a defect, so it
    fails the guard immediately rather than accumulating.
    """
    if baseline is None:
        return []
    allowed = set(baseline.get("unreachable_modules", []))
    return sorted(set(report.unreachable) - allowed)


# ── Circular-dependency detection (audit 2026-12-07, Batch 2) ────────────────
# `.importlinter` can say "A must not import B"; it cannot say "A and B depend on
# each other in a loop". The algorithm lives in `scripts/ci/import_cycles.py` and
# the policy (new vs frozen vs grown) stays here, next to the baseline it reads.
#
# Why split: the 123-line SCC block inline took this file from 2,043 to 2,227
# lines, which the new `new_code_budget_guard.py` correctly flagged as
# MONOLITH_GREW. The guardian builds the graph; import_cycles analyses it.

def find_cycles(report: "Report") -> List[List[str]]:
    """Strongly-connected components of size > 1 in this report's import graph."""
    return _import_cycles.find_cycles(
        # type_checking edges are excluded: a type-only import cannot
        # deadlock module execution, so it is not an import-order cycle.
        ((e.src, e.dst) for e in report.edges if e.kind != "type_checking"),
        report.modules,
    )


def cycles_from_baseline(baseline: Optional[dict]) -> List[List[str]]:
    return _import_cycles.from_baseline(baseline)


def check_cycles(report: "Report", baseline: Optional[dict]) -> List[str]:
    """Cycle regressions: NEW components, or frozen ones that gained members."""
    return _import_cycles.regressions(find_cycles(report), cycles_from_baseline(baseline))


def check_dangling(report: Report, baseline: Optional[dict] = None) -> List[str]:
    """Return dangling references that are NOT already known.

    Known defects are frozen in the baseline under ``known_dangling``: they are
    real bugs, tracked, and printed on every run so they cannot be forgotten. A
    NEW dangling reference always fails, which is what keeps the guard useful.

    An empty allow-list by design would mean the guard stays red until six
    unrelated bugs across the codebase are fixed — the standard outcome of that
    is somebody switching the guard off. Freezing with visibility is the honest
    middle ground.
    """
    known = set()
    if baseline:
        known = set(baseline.get("known_dangling", []))
    return sorted(set(report.missing_refs) - known)


# ── self-test ───────────────────────────────────────────────────────────────
def self_test() -> int:
    """Prove the classifier's decisions on synthetic input, not on the repo.

    The old tests asserted only that the output had a Mermaid header, so the
    tool could report anything and stay green. These cases pin the *decision*
    that was wrong: a module imported only by a real, reachable file must be
    live — regardless of whether it appears in any hand-written list.
    """
    failures: List[str] = []

    def check(label: str, condition: bool) -> None:
        if not condition:
            failures.append(label)

    modules = {
        "apps.gateway.main": Path("apps/gateway/main.py"),
        "apps.core.lifespan": Path("apps/core/lifespan.py"),
        "apps.core.database.supabase_client": Path("apps/core/database/supabase_client.py"),
        "apps.core.api.routes.mcp_hub": Path("apps/core/api/routes/mcp_hub.py"),
        "core.orphan_module": Path("core/orphan_module.py"),
        "core.tests.test_x": Path("core/tests/test_x.py"),
    }

    # The resolvers read module-level state that build_graph normally fills in.
    # Configure it here so the self-test exercises the same code paths without
    # touching the real repository.
    global _PATH_ROOTS, _MODULE_ALIASES, _FIRST_PARTY_HEADS, _THIRD_PARTY_HEADS, _STDLIB_HEADS
    saved_state = (
        _PATH_ROOTS,
        _MODULE_ALIASES,
        _FIRST_PARTY_HEADS,
        _THIRD_PARTY_HEADS,
        _STDLIB_HEADS,
    )
    # Fixed synthetic state: the self-test must not depend on what happens to be
    # installed in the interpreter running it.
    _PATH_ROOTS = ("", "apps.core.", "core.")
    _MODULE_ALIASES = {}
    _FIRST_PARTY_HEADS = {"core", "gateway", "browser"}
    _THIRD_PARTY_HEADS = {"fastapi", "pydantic", "httpx"}
    _STDLIB_HEADS = {"json", "typing", "re", "ast", "os", "sys", "pathlib", "logging", "email"}


    # 1. A plain import from a live file makes the target live.
    edges, _ = extract_edges(
        "apps.core.lifespan",
        "from apps.core.database.supabase_client import db\n",
        modules,
    )
    check("plain import edge missing", any(e.dst == "apps.core.database.supabase_client" for e in edges))

    # 2. The mount-table string form resolves under the core/ sys.path root.
    edges, _ = extract_edges(
        "apps.core.lifespan",
        'ROUTERS = {"path": "api.routes.mcp_hub"}\n',
        modules,
    )
    check(
        "module-path string not resolved to core.*",
        any(e.dst == "apps.core.api.routes.mcp_hub" and e.kind == "string" for e in edges),
    )

    # 3. A lazy (function-body) import still counts — it runs on a real request.
    edges, _ = extract_edges(
        "apps.core.lifespan",
        "def f():\n    from apps.core.api.routes.mcp_hub import router\n",
        modules,
    )
    check("lazy import ignored", any(e.dst == "apps.core.api.routes.mcp_hub" for e in edges))

    # 4. importlib literal argument counts.
    edges, _ = extract_edges(
        "apps.core.lifespan",
        'import importlib\nimportlib.import_module("core.orphan_module")\n',
        modules,
    )
    check("importlib literal ignored", any(e.dst == "core.orphan_module" for e in edges))

    # 4a. Path-joined file reference (``ROOT / "scripts" / "tower" / "x.py"``) is an edge;
    # a partial join without a ``.py`` leaf is not.
    path_modules = dict(modules, **{"scripts.tower.ref": Path("scripts/tower/ref.py")})
    edges, _ = extract_edges(
        "scripts.ci.watchdog",
        'p = REPO_ROOT / "scripts" / "tower" / "ref.py"\nq = REPO_ROOT / "scripts" / "tower"\n',
        path_modules,
    )
    check("path-joined .py reference ignored", any(e.dst == "scripts.tower.ref" for e in edges))
    check("partial path join produced an edge", sum(e.dst == "scripts.tower.ref" for e in edges) == 1)

    # 4b. A package __init__'s relative import resolves INSIDE that package.
    pkg_modules = {
        "browser.runtime": Path("browser/runtime/__init__.py"),
        "browser.runtime.config": Path("browser/runtime/config.py"),
        "browser.runtime.session": Path("browser/runtime/session.py"),
    }
    edges, _ = extract_edges(
        "browser.runtime",
        "from .config import BrowserProfile\n",
        pkg_modules,
    )
    check("__init__ relative import resolved outside its package", any(e.dst == "browser.runtime.config" for e in edges))
    edges, _ = extract_edges(
        "browser.runtime.session",
        "from .config import BrowserProfile\n",
        pkg_modules,
    )
    check("module relative import no longer resolves to sibling", any(e.dst == "browser.runtime.config" for e in edges))

    # 4c. ``from <namespace package> import <submodule>`` (no __init__.py) is an edge
    # to the submodule, not a silently dropped reference.
    ns_modules = {
        "scripts.ci.detect": Path("scripts/ci/detect.py"),
        "ops.advanced_analysis.logic": Path("ops/advanced_analysis/logic.py"),
    }
    edges, _ = extract_edges(
        "scripts.ci.detect",
        "def f():\n    from ops.advanced_analysis import logic as lg\n",
        ns_modules,
    )
    check(
        "namespace-package submodule import dropped",
        any(e.dst == "ops.advanced_analysis.logic" for e in edges),
    )

    # 5. Reachability + classification on a synthetic graph.
    rep = Report(modules=modules)
    rep.entrypoints_found = ["apps.gateway.main"]
    rep.edges = [
        Edge("apps.gateway.main", "apps.core.lifespan", "import"),
        Edge("apps.core.lifespan", "apps.core.database.supabase_client", "import"),
        Edge("apps.core.lifespan", "apps.core.api.routes.mcp_hub", "string"),
    ]
    compute_reachability(rep)
    check("live importer judged unreachable", "apps.core.database.supabase_client" in rep.reachable)
    check("dynamically mounted module judged unreachable", "apps.core.api.routes.mcp_hub" in rep.reachable)
    check("orphan judged reachable", "core.orphan_module" in rep.unreachable)
    check(
        "test module counted as production dead code",
        "core.tests.test_x" not in rep.unreachable or _is_test_path(Path("core/tests/test_x.py")),
    )
    check("reachable module reported floating", "apps.core.database.supabase_client" not in rep.floating)

    # 5d. Attribution: every reachable module is now pinned to the entrypoint(s)
    # that reach it, so the old 289-deep "floating" pile is answerable.
    check("attribution map missing for live module", "apps.core.lifespan" in rep.attribution)
    check(
        "entrypoint attributed to itself",
        rep.attribution.get("apps.gateway.main", {}).get("entrypoints") == ["apps.gateway.main"],
    )
    check(
        "dynamically mounted module attributed to its reach",
        rep.attribution.get("apps.core.api.routes.mcp_hub", {}).get("entrypoints") == ["apps.gateway.main"],
    )
    check("unreachable module classified", "core.orphan_module" in rep.unreachable_classification)
    _cls = rep.unreachable_classification.get("core.orphan_module", {})
    check(
        "classification has expected shape",
        _cls.get("category") in {"intentional_isolated", "production_orphan"}
        and "reason" in _cls and "frozen_in_baseline" in _cls,
    )

    # 5b. Dangling-reference detection: a missing MODULE is reported, a missing
    # SYMBOL is not, and a hostname is never a module path.
    modules2 = {"apps.core.lifespan": Path("apps/core/lifespan.py"), "core": Path("apps/core/__init__.py")}
    miss: List[str] = []
    extract_edges("apps.core.lifespan", "from core.gone_module import Thing\n", modules2, miss, [])
    check("missing module not reported", "core.gone_module" in miss)

    miss2: List[str] = []
    extract_edges("apps.core.lifespan", "from core import helper_symbol\n", modules2, miss2, [])
    check("imported symbol wrongly reported as missing module", miss2 == [])

    miss3: List[str] = []
    extract_edges("apps.core.lifespan", "import json\nimport fastapi\n", modules2, miss3, [])
    check("stdlib/third-party import reported as missing", miss3 == [])

    check("hostname treated as a module path", not _is_dynamic_module_string("api.openai.com"))

    # 5c. Cycle detection's decisions are covered by
    # tests/test_maintainability_guards.py (12 cases there, incl. growth and
    # baseline matching). Kept out of this file on purpose: this module is
    # already 2,000+ lines and the new_code_budget_guard flags growth.

    # 6. Determinism: same input, same bytes.
    first = build_json(rep)
    second = build_json(rep)
    check("output is not deterministic", json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True))

    # Always restore: callers (tests, guards, a shell script) may have their own
    # derived state in place, and this function must leave no trace.
    (
        _PATH_ROOTS,
        _MODULE_ALIASES,
        _FIRST_PARTY_HEADS,
        _THIRD_PARTY_HEADS,
        _STDLIB_HEADS,
    ) = saved_state

    for item in failures:
        print(f"  [FAIL] {item}")
    if failures:
        print(f"architecture_gap_guardian self-test: FAIL ({len(failures)} cases)")
        return 1
    print("architecture_gap_guardian self-test: PASS")
    return 0


# ── main ────────────────────────────────────────────────────────────────────
def stamp_baseline(path: Path, measured_sha: str, now: Optional[str] = None) -> dict:
    """বাংলা: frozen baseline-এ ``generatedAt`` ও ``measured_at_sha`` লেখে।

    শুধু মানুষের নেতৃত্বে baseline refresh-এর পরে ডাকা হয় (``--stamp-baseline``),
    প্রতিটা ``--write``-এ নয় — নইলে frozen ফাইল প্রতিবার বদলে churn তৈরি হতো।
    """
    from datetime import datetime, timezone

    data = json.loads(path.read_text(encoding="utf-8"))
    data["generatedAt"] = now or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    data["measured_at_sha"] = measured_sha
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return data


def baseline_freshness_note(baseline: Optional[dict], now: Optional[str] = None) -> str:
    """বাংলা: ``--check``-এর তথ্য-বার্তা। ``generatedAt`` না থাকলে স্পষ্ট warning।"""
    from datetime import datetime, timezone

    stamp = (baseline or {}).get("generatedAt")
    if not stamp:
        return "WARNING: baseline-এ generatedAt নেই — `--stamp-baseline` দিয়ে refresh-এর সময় লিখুন"
    try:
        then = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return f"WARNING: baseline-এর generatedAt পড়া যায়নি: {stamp!r}"
    current = (
        datetime.strptime(now, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        if now
        else datetime.now(timezone.utc)
    )
    age_days = (current - then).days
    sha = (baseline or {}).get("measured_at_sha", "unknown")
    return f"baseline generatedAt {stamp} ({age_days} দিন আগে; sha {sha})"


def main(argv: Optional[Iterable[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="exit 1 on new unreachable modules")
    parser.add_argument("--json", action="store_true", help="print the JSON report to stdout")
    parser.add_argument("--self-test", action="store_true", help="run built-in checks")
    parser.add_argument("--write", action="store_true", help="write artifacts (mmd + json)")
    parser.add_argument(
        "--stamp-baseline",
        action="store_true",
        help="baseline-এ generatedAt/measured_at_sha লেখো (শুধু গেট পাস করলে)",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.self_test:
        return self_test()

    report = compute_reachability(build_graph(ROOT))
    payload = build_json(report)

    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=False))
    else:
        g = payload["graph"]
        r = payload["reachability"]
        print("=== Architecture Reality & Gap Guardian (import-graph) ===")
        print(f"modules: {g['modules']}  edges: {g['edges']}  ({g['edge_kinds']})")
        print(f"entrypoints: {', '.join(report.entrypoints_found) or 'NONE FOUND'}")
        if report.entrypoints_missing:
            print(f"  MISSING entrypoints: {', '.join(report.entrypoints_missing)}")
        print(f"reachable: {r['reachable']}  unreachable: {r['unreachable']}  ({r['reachable_pct']}% live)")
        print(f"scan roots (derived): {', '.join(report.scan_roots)}")
        print(f"path roots (derived): {len(report.path_roots)} prefix(es)")

        gaps = payload["gaps"]
        if gaps["dangling_references"]:
            print(f"\nDANGLING REFERENCES ({gaps['dangling_count']}) — module named but gone:")
            for ref in gaps["dangling_references"][:20]:
                print(f"  • {ref}")
        if gaps["unverified_references"]:
            print(
                f"\nUNVERIFIED references ({gaps['unverified_count']}) — dependency not "
                "installed here; cannot be checked statically, NOT a failure:"
            )
            for ref in gaps["unverified_references"][:5]:
                print(f"  • {ref}")
        if gaps["unresolved_services"]:
            print(f"\nUNRESOLVED SERVICES ({len(gaps['unresolved_services'])}):")
            for ref in gaps["unresolved_services"]:
                print(f"  • {ref}")
        if report.opaque_importers:
            print(
                f"\nopaque dynamic importers ({len(report.opaque_importers)}) "
                "— subtree treated as reachable, not dead:"
            )
            for name in report.opaque_importers[:8]:
                print(f"  • {name}")

    if args.write or not (args.check or args.json):
        OUT_MMD.parent.mkdir(parents=True, exist_ok=True)
        OUT_MMD.write_text(render_mermaid(report), encoding="utf-8")
        OUT_JSON.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        print(f"\nwrote {OUT_MMD.relative_to(ROOT)}")
        print(f"wrote {OUT_JSON.relative_to(ROOT)}")
        if update_readme(report):
            print("updated README.md architecture section")

    if args.stamp_baseline:
        baseline_now = load_baseline() or {}
        blocking = (
            check_dangling(report, baseline_now)
            or check_against_baseline(report, baseline_now)
            or check_cycles(report, baseline_now)
        )
        if blocking:
            print("REFUSED: গেট লাল — baseline stamp করা যাবে না। আগে `--check` পাস করুন।")
            return 1
        sha = _current_git_sha()
        stamp_baseline(BASELINE_PATH, sha)
        print(f"stamped {BASELINE_PATH.relative_to(ROOT)} (sha {sha})")
        return 0

    if args.check:
        baseline = load_baseline()
        dangling = check_dangling(report, baseline)
        known = set((baseline or {}).get("known_dangling", []))
        still_broken = sorted(set(report.missing_refs) & known)
        if still_broken:
            print(f"\nKNOWN DEFECTS still present ({len(still_broken)}) — tracked, not new:")
            for ref in still_broken:
                print(f"  • {ref}")
        regressions = check_against_baseline(report, baseline)
        cycle_regressions = check_cycles(report, baseline)
        failed = False

        if dangling:
            failed = True
            print(f"\nFAIL: {len(dangling)} dangling reference(s) — a live import or")
            print("mount-table entry names a module that no longer exists:")
            for ref in dangling[:25]:
                print(f"  • {ref}")
            if len(dangling) > 25:
                print(f"  … and {len(dangling) - 25} more")

        if regressions:
            failed = True
            print(f"\nFAIL: {len(regressions)} module(s) became unreachable:")
            for name in regressions[:25]:
                print(f"  • {name}")

        # Circular-dependency ratchet (audit 2026-12-07, Batch 2): a NEW strongly-
        # connected component, or a frozen one that gained members, fails here.
        if cycle_regressions:
            failed = True
            print(f"\nFAIL: {len(cycle_regressions)} circular-dependency regression(s):")
            for entry in cycle_regressions[:25]:
                print(f"  • {entry}")
            print("  (frozen inventory: scripts/ops/architecture_gap_baseline.json → known_cycles)")

        if report.entrypoints_missing and not report.entrypoints_missing[0].startswith("WARNING"):
            failed = True
            print(f"\nFAIL: {len(report.entrypoints_missing)} declared service(s) whose")
            print("entrypoint maps to no real module:")
            for name in report.entrypoints_missing:
                print(f"  • {name}")

        if failed:
            return 1

        # বাংলা মন্তব্য: কমিটেড আর্টিফ্যাক্ট বাসি হলে শুধু warning দেখাও (fail নয়)
        stale_artifacts: list[str] = []
        expected_mmd = render_mermaid(report)
        expected_json = json.dumps(payload, indent=2) + "\n"
        if not OUT_MMD.exists() or OUT_MMD.read_text(encoding="utf-8") != expected_mmd:
            stale_artifacts.append(str(OUT_MMD.relative_to(ROOT)))
        if not OUT_JSON.exists() or OUT_JSON.read_text(encoding="utf-8") != expected_json:
            stale_artifacts.append(str(OUT_JSON.relative_to(ROOT)))
        if stale_artifacts:
            print(
                f"\nWARNING: stale generated artifact(s): {', '.join(stale_artifacts)} "
                "— run `python scripts/ci/architecture_gap_guardian.py --write` to refresh."
            )

        print(baseline_freshness_note(baseline))

        known_cycles = cycles_from_baseline(baseline)
        if known_cycles:
            print(
                f"\nknown cycles frozen: {len(known_cycles)} "
                f"({sum(len(c) for c in known_cycles)} module(s)) — shrink-only; "
                "delete the entry when broken"
            )
        if still_broken:
            print(
                f"\nOK: no NEW dangling references and no new unreachable modules "
                f"({len(still_broken)} known defect(s) tracked above)"
            )
        else:
            print("\nOK: no dangling references, no new unreachable modules")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
