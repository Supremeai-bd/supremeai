#!/usr/bin/env python3
"""Canonical Graphify AST Intelligence, Blast-Radius & Memory Bridge Engine.

বাংলা মন্তব্য:
আগে এই স্ক্রিপ্টটি কেবল `graphify extract` চালানোর একটি শেল ছিল — `--query` ও `--trace`
ফ্ল্যাগ কোডের ভেতরে সংযুক্ত ছিল না এবং উবুন্টু CI-তে `graphify` CLI না থাকায় exit 2 দিয়ে ফেল করত।
এখন এটি পুরো সিস্টেমের একক Graph Intelligence SSOT হিসেবে কাজ করে:
  ১. `load_or_build_graph()`: `graphify-out/graph.json` থাকলে সরাসরি পড়ে, আর না থাকলে
     stdlib Python AST দিয়ে সতর্ক fallback dependency graph তৈরি করে (CI-safe)।
  ২. `analyze_blast_radius()`: যেকোনো `Touching files:` তালিকার জন্য 1-hop dependents,
     transitive blast count, impacted pytest ফাইলসমূহ, layer violations এবং import cycles বের করে।
  ৩. `audit_graph_health()`: পুরো রিপোর God nodes, circular import cycles, layer violations
     এবং zero-importer dead-code প্রার্থীদের রিপোর্ট তৈরি করে।
  ৪. `--query/--trace/--blast-radius/--audit` মোডে গ্রাফ তাজা বানানো হলে (মেশিনে বিদ্যমান
     graph.json না থাকলে) `_persist_graph_for_ci()` সেটি ডকুমেন্টেড দ্বিতীয় পাথেও লেখে —
     নইলে নাইটলি graph-health-sweep চললেও কোনো workspace graph artifact থাকে না।
"""
from __future__ import annotations

import argparse
import ast
import json
import shutil
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import sys
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "graph.json"
# বাংলা মন্তব্য (issue #1191, 2026-12-02): রুটের graph.json root-lockdown gitignore
# (`/*` + allowlist) দিয়ে আটকায় — তাই কমিটযোগ্য মিরর-পাথ যোগ হলো। CI/artifact
# রান এখন দুই জায়গাতেই লেখে: রুট (Tower-এর canonical candidate) + docs/generated
# (tracked path — এক-বার কমিট করলেই Tower-এর checkout-এ ফাইলটি পৌঁছায়)।
OUT_COMMITTED = ROOT / "docs" / "generated" / "graph.json"
DEFAULT_DOMAINS = {
    "studio": ROOT / "public-mirror" / "src",
    "gateway": ROOT / "apps" / "gateway",
    "core": ROOT / "apps" / "core",
}

DEPENDENCY_RELATIONS = frozenset(
    {"imports", "imports_from", "calls", "inherits", "references", "uses", "re_exports"}
)
IMPORT_RELATIONS = frozenset({"imports", "imports_from"})


def _write_graph_dual(data: str) -> None:
    """বাংলা মন্তব্য: একই বাইট দুই পাথে — রুট (Tower runtime) + docs/generated (committable mirror)।

    মিরর-লেখা ব্যর্থ হলে স্ক্রিপ্ট ভাঙে না (রুটের লেখা প্রাথমিক চুক্তি) — কিন্তু stderr-এ
    সৎ সতর্কবার্তা যায়, নীরব ব্যর্থতা নয়।
    """
    OUT.write_text(data, encoding="utf-8")
    try:
        OUT_COMMITTED.parent.mkdir(parents=True, exist_ok=True)
        OUT_COMMITTED.write_text(data, encoding="utf-8")
        # বাংলা মন্তব্য: সাফল্যে কোনো print নেই — কেউ এই বার্তা খায় না এবং
        # --audit মোডের stdout বিশুধ JSON থাকতে হবে (nightly sweep redirect);
        # ফাইলের অস্তিত্বই প্রমাণ। ব্যর্থ হলেই সতৎ stderr সতর্কবার্তা — নীরব
        # ব্যর্থতা নয়।
    except OSError as exc:
        print(f"WARN: mirror write to {OUT_COMMITTED} failed: {exc}", file=sys.stderr)


def _persist_graph_for_ci(existing: Path | None, graph: dict[str, Any]) -> None:
    """বাংলা মন্তব্য: query/trace/blast-radius/audit মোডে গ্রাফ তাজা বানালে (মেশিনে কোনো
    graph.json না থাকলে) ডকুমেন্টেড dual-path চুক্তি অনুযায়ী রুট + docs/generated মিররে
    persist করি — নইলে weekly graph-health-sweep চললেও workspace-এ কোনো graph.json
    থাকে না এবং Tower-এর checkout লেন ফাঁকা থাকে। বিদ্যমান ফাইল থাকলে একই বাইট
    পুনর্লেখা বর্জ্য (Rule 19) — তখন আর লিখি না। রুট-লেখা ব্যর্থ হলে ব্যতিক্রম
    প্রোপাগেট করে — নাইটলি job লাল হয়ে লাউড fail-closed সংকেত দেয় (নীরব
    ব্যর্থতা নয়); মিরর-লেখার ব্যর্থতা _write_graph_dual-এই stderr WARN দেয়।"""
    if existing is not None:
        return
    _write_graph_dual(json.dumps(graph, ensure_ascii=False))


def _normalize_rel_path(raw_path: str) -> str:
    clean = str(raw_path or "").strip().replace("\\", "/")
    while clean.startswith("./") or clean.startswith("/"):
        clean = clean[2:] if clean.startswith("./") else clean[1:]
    return clean


def _is_test_path(rel_path: str) -> bool:
    parts = rel_path.split("/")
    base = parts[-1] if parts else ""
    return (
        "tests" in parts
        or "__tests__" in parts
        or base.startswith("test_")
        or base.endswith(("_test.py", ".test.ts", ".test.tsx", ".spec.ts", ".spec.tsx"))
    )


def find_existing_graph_file(root: Path = ROOT) -> Path | None:
    """Locate an existing Graphify JSON artifact without triggering heavy subprocesses."""
    candidates = (
        root / "graphify-out" / "graph.json",
        root / ".cache" / "graphify-full" / "graphify-out" / "graph.json",
        root / "graph.json",
        root / "docs" / "generated" / "graph.json",
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def build_stdlib_fallback_graph(
    root: Path = ROOT,
    scan_dirs: tuple[str, ...] = ("apps/core", "apps/gateway", "apps/browser", "ops", "infra", "tests", "core", "gateway", "scripts"),
) -> dict[str, Any]:
    """বাংলা মন্তব্য: `graphify` CLI বা `graph.json` অনুপস্থিত থাকলে (যেমন CI কন্টেইনারে)
    পিওর stdlib AST দিয়ে দ্রুত ফাইল ও সিম্বল ডিপেন্ডেন্সি গ্রাফ তৈরি করে।"""
    nodes: list[dict[str, Any]] = []
    links: list[dict[str, Any]] = []
    module_index: dict[str, str] = {}
    aliases: dict[str, set[str]] = defaultdict(set)
    discovered: dict[str, Path] = {}
    diagnostics: list[dict[str, Any]] = []
    import_edges: set[tuple[str, str]] = set()

    def module_name(rel: str) -> str:
        dotted = rel[:-3].replace("/", ".")
        return dotted.removesuffix(".__init__")

    for dname in scan_dirs:
        base = root / dname
        if not base.is_dir():
            continue
        for fpath in sorted(base.rglob("*.py")):
            if any(part in {"__pycache__", "node_modules", ".git", ".venv", ".cache", "dist", "build", "target"} for part in fpath.parts):
                continue
            rel = _normalize_rel_path(str(fpath.relative_to(root)))
            discovered[rel] = fpath

    # বাংলা মন্তব্য: canonical নাম আগে; package initializer Python-এর মতো অগ্রাধিকার পায়।
    py_files = sorted(discovered.items())
    for rel, _ in py_files:
        dotted = module_name(rel)
        if dotted not in module_index or rel.endswith("/__init__.py"):
            module_index[dotted] = rel
    for dotted, rel in sorted(module_index.items()):
        if dotted.startswith(("core.", "gateway.")):
            aliases[dotted.split(".", 1)[1]].add(rel)
        if dotted.startswith(("apps.core.", "apps.gateway.", "apps.browser.")):
            layer, suffix = dotted.split(".", 2)[1:]
            aliases[f"{layer}.{suffix}"].add(rel)
            aliases[suffix].add(rel)
        if dotted.startswith("ops."):
            aliases[f"scripts.{dotted.split('.', 1)[1]}"].add(rel)

    def resolve(module: str, source: str, line: int, relative: bool) -> tuple[str | None, bool]:
        if module in module_index:
            return module_index[module], False
        # বাংলা মন্তব্য: relative import কখনো অন্য layer-এর stripped alias-এ যাবে না।
        candidates = sorted(aliases.get(module, ())) if not relative else []
        if len(candidates) == 1:
            return candidates[0], False
        if len(candidates) > 1:
            diagnostics.append({"source_file": source, "line": line, "module": module,
                                "reason": "ambiguous-alias", "candidates": candidates})
            return None, True
        return None, False

    for rel, fpath in py_files:
        file_node_id = f"file:{rel}"
        nodes.append(
            {
                "id": file_node_id,
                "label": Path(rel).name,
                "source_file": rel,
                "source_location": "L1",
                "_callable": False,
                "_origin": "stdlib-ast",
            }
        )
        try:
            tree = ast.parse(fpath.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue

        for stmt in tree.body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                sym_id = f"{file_node_id}#{stmt.name}"
                nodes.append(
                    {
                        "id": sym_id,
                        "label": stmt.name,
                        "source_file": rel,
                        "source_location": f"L{stmt.lineno}",
                        "_callable": True,
                        "_callable_class": isinstance(stmt, ast.ClassDef),
                        "_origin": "stdlib-ast",
                    }
                )
                links.append({"source": file_node_id, "target": sym_id, "relation": "contains"})

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                target_mods = [alias.name for alias in node.names]
                relative = False
            elif isinstance(node, ast.ImportFrom):
                relative = node.level > 0
                base_module = node.module or ""
                if relative:
                    package = module_name(rel).split(".")
                    if not rel.endswith("/__init__.py"):
                        package = package[:-1]
                    if node.level > len(package):
                        diagnostics.append({"source_file": rel, "line": node.lineno,
                                            "module": "." * node.level + base_module,
                                            "reason": "relative-beyond-top-level", "candidates": []})
                        continue
                    anchor = package[:len(package) - node.level + 1]
                    base_module = ".".join(anchor + ([base_module] if base_module else []))
                resolved, ambiguous = resolve(base_module, rel, node.lineno, relative)
                if resolved and resolved != rel:
                    import_edges.add((rel, resolved))
                if ambiguous:
                    continue
                target_mods = [f"{base_module}.{alias.name}" for alias in node.names if alias.name != "*"]
            else:
                continue
            for candidate in target_mods:
                resolved, _ = resolve(candidate, rel, node.lineno, relative)
                if resolved and resolved != rel:
                    import_edges.add((rel, resolved))

    # বাংলা মন্তব্য: repeated imports ও scan-order যেন graph evidence বদলাতে না পারে।
    links.extend({"source": f"file:{source}", "target": f"file:{target}", "relation": "imports"}
                 for source, target in sorted(import_edges))
    # বাংলা মন্তব্য (#3118 রুট-কজ #৪ — Rule 16 schema-unification): fallback এখন
    # canonical স্কিমায় লেখে — metadata + nodes + edges (graphify/repo_map-এর সাথে
    # এক), তাই graph_refresh.py --check-এর validate_graph fallback-লেখা root
    # graph.json-কে আর অবৈতনিক ডিক্লেয়ার করে না। কনজিউমার-চুক্তি যাচাইকৃত:
    # Tower (intelligence.tools.ts) links||edges পড়ে ও fallback-নোডে label/
    # source_file আছে; sync-এর trace/_build_file_adjacency links||edges টলারেট
    # করে। top-level "provenance" blast-radius/audit আউটপুটের graph_provenance
    # ফিল্ডে ব্যবহৃত — তাই metadata-র কপির পাশাপাশি রাখা হয়েছে; "directed" কেউ
    # পড়ে না — Rule 12 Hard-Cut-এ বাদ।
    return {
        "metadata": {
            "indexed": bool(nodes),
            "nodesCount": len(nodes),
            "edgesCount": len(links),
            "fileCount": len(discovered),
            "generatedBy": "supremeai-sync-graph-stdlib-ast",
            "provenance": "stdlib-ast-fallback",
        },
        "provenance": "stdlib-ast-fallback",
        "import_diagnostics": diagnostics,
        "nodes": nodes,
        "edges": links,
    }


def load_or_build_graph(root: Path = ROOT, refresh: bool = False) -> dict[str, Any]:
    """Load cached Graphify `graph.json` or build deterministic stdlib fallback."""
    if refresh:
        graphify = shutil.which("graphify")
        if graphify:
            subprocess.run(  # nosec B603 - static list-argv tool invocation, shell=False
                [graphify, "extract", ".", "--code-only", "--output", str(root)],
                cwd=root,
                text=True,
                timeout=300,
                check=False,
            )

    existing = find_existing_graph_file(root)
    if existing is not None:
        try:
            payload = json.loads(existing.read_text(encoding="utf-8"))
            if isinstance(payload, dict) and payload.get("nodes"):
                payload.setdefault("provenance", str(existing.relative_to(root)))
                return payload
        except (OSError, json.JSONDecodeError):
            pass

    return build_stdlib_fallback_graph(root)


def query_symbol(graph: dict[str, Any], query: str, limit: int = 25) -> list[dict[str, Any]]:
    """Search nodes matching query string in id, label, or source_file."""
    query_lower = query.lower()
    matches: list[dict[str, Any]] = []
    for n in graph.get("nodes", []):
        lbl = str(n.get("label", "")).lower()
        nid = str(n.get("id", "")).lower()
        src = str(n.get("source_file", "")).lower()
        if query_lower in lbl or query_lower in nid or query_lower in src:
            matches.append(n)
            if len(matches) >= limit:
                break
    return matches


def trace_node_relations(graph: dict[str, Any], node_id: str) -> list[dict[str, Any]]:
    """Trace incoming and outgoing links for a given node id."""
    links = (graph.get("links") or []) + (graph.get("edges") or [])
    return [
        link
        for link in links
        if link.get("source") == node_id or link.get("target") == node_id
    ]


def _build_file_adjacency(
    graph: dict[str, Any],
) -> tuple[dict[str, set[str]], dict[str, set[str]], dict[str, set[str]], set[str]]:
    """Return (file_out_deps, file_in_dependents, import_only_out, all_files)."""
    nodes = graph.get("nodes") or []
    links = (graph.get("links") or []) + (graph.get("edges") or [])
    node_file: dict[str, str] = {}
    all_files: set[str] = set()

    for n in nodes:
        nid = n.get("id")
        sf = _normalize_rel_path(str(n.get("source_file") or ""))
        if nid and sf:
            node_file[str(nid)] = sf
            all_files.add(sf)

    file_out: dict[str, set[str]] = defaultdict(set)
    file_in: dict[str, set[str]] = defaultdict(set)
    imp_out: dict[str, set[str]] = defaultdict(set)

    for link in links:
        rel = str(link.get("relation") or "relates_to")
        if rel not in DEPENDENCY_RELATIONS:
            continue
        sf_s = node_file.get(str(link.get("source") or ""))
        sf_t = node_file.get(str(link.get("target") or ""))
        if sf_s and sf_t and sf_s != sf_t:
            file_out[sf_s].add(sf_t)
            file_in[sf_t].add(sf_s)
            if rel in IMPORT_RELATIONS:
                imp_out[sf_s].add(sf_t)

    return file_out, file_in, imp_out, all_files


def _find_import_sccs(imp_out: dict[str, set[str]]) -> list[list[str]]:
    """Tarjan's strongly connected components algorithm for circular import detection."""
    idx_counter = [0]
    stack: list[str] = []
    on_stack: set[str] = set()
    index: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    sccs: list[list[str]] = []

    def strongconnect(v: str) -> None:
        index[v] = idx_counter[0]
        lowlink[v] = idx_counter[0]
        idx_counter[0] += 1
        stack.append(v)
        on_stack.add(v)
        for w in sorted(imp_out.get(v, ())):
            if w not in index:
                strongconnect(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            elif w in on_stack:
                lowlink[v] = min(lowlink[v], index[w])
        if lowlink[v] == index[v]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                sccs.append(sorted(comp))

    for node in sorted(imp_out.keys()):
        if node not in index:
            strongconnect(node)
    return sorted(sccs)


def analyze_blast_radius(
    graph: dict[str, Any],
    target_files: list[str],
    root: Path = ROOT,
) -> dict[str, Any]:
    """বাংলা মন্তব্য: যেকোনো ফাইলে হাত দেওয়ার আগে বা PR খোলার আগে তার ডাউনস্ট্রিম ব্লাস্ট রেডিয়াস,
    কোন কোন টেস্ট চালানো আবশ্যক, এবং লেয়ার/সাইকেল ঝুঁকি নির্ধারণ করে।"""
    targets = sorted({_normalize_rel_path(f) for f in target_files if _normalize_rel_path(f)})
    file_out, file_in, imp_out, all_files = _build_file_adjacency(graph)
    target_set = set(targets)

    direct_dependents: set[str] = set()
    upstream_dependencies: set[str] = set()
    for tf in targets:
        direct_dependents.update(file_in.get(tf, set()) - target_set)
        upstream_dependencies.update(file_out.get(tf, set()) - target_set)

    two_hop_dependents: set[str] = set(direct_dependents)
    for dep in list(direct_dependents):
        two_hop_dependents.update(file_in.get(dep, set()) - target_set)

    # Impacted tests: graph-connected test files + heuristic stem match in tests/
    impacted_tests: set[str] = {
        f for f in (direct_dependents | two_hop_dependents) if _is_test_path(f)
    }
    stems = {Path(tf).stem for tf in targets if Path(tf).stem not in ("__init__", "main", "app", "index")}
    if stems:
        for known_file in all_files:
            if _is_test_path(known_file) and any(stem in Path(known_file).stem for stem in stems):
                impacted_tests.add(known_file)
        tests_dir = root / "tests"
        if tests_dir.is_dir():
            for tf_candidate in tests_dir.rglob("test_*.py"):
                if any(stem in tf_candidate.stem for stem in stems):
                    impacted_tests.add(_normalize_rel_path(str(tf_candidate.relative_to(root))))

    prod_dependents = sorted(f for f in direct_dependents if not _is_test_path(f))
    sorted_tests = sorted(impacted_tests)[:15]
    dep_count = len(prod_dependents)
    if dep_count >= 50:
        risk_level = "CRITICAL"
    elif dep_count >= 15:
        risk_level = "HIGH"
    elif dep_count >= 4:
        risk_level = "MEDIUM"
    else:
        risk_level = "LOW"

    # Layer violation check on touched files (core -> gateway/studio/scripts)
    layer_violations: list[str] = []
    for tf in targets:
        if tf.startswith(("core/", "apps/core/")) and not _is_test_path(tf):
            for out_f in sorted(file_out.get(tf, ())):
                if out_f.startswith(("gateway/", "studio/", "ops/", "apps/gateway/", "public-mirror/")):
                    layer_violations.append(f"{tf} -> {out_f}")

    # Circular dependency check touching target_files
    all_cycles = _find_import_sccs(imp_out)
    touching_cycles = [cyc for cyc in all_cycles if any(f in target_set for f in cyc)]

    py_tests = [t for t in sorted_tests if t.endswith(".py")]
    recommended_pytest_cmd = (
        f"pytest {' '.join(py_tests[:8])}" if py_tests else "pytest tests/"
    )

    return {
        "target_files": targets,
        "risk_level": risk_level,
        "direct_dependent_count": dep_count,
        "transitive_2hop_count": len(two_hop_dependents),
        "direct_dependents": prod_dependents[:25],
        "upstream_dependencies": sorted(upstream_dependencies)[:20],
        "impacted_tests": sorted_tests,
        "recommended_pytest_cmd": recommended_pytest_cmd,
        "layer_violations": layer_violations,
        "import_cycles": touching_cycles,
        "graph_provenance": graph.get("provenance", "graph.json"),
        "import_diagnostics_available": "import_diagnostics" in graph,
        "import_diagnostic_count": len(graph.get("import_diagnostics") or []),
        "import_diagnostics": graph.get("import_diagnostics") or [],
    }


def audit_graph_health(graph: dict[str, Any], root: Path = ROOT) -> dict[str, Any]:
    """বাংলা মন্তব্য: পুরো কোডবেসের আর্কিটেকচারাল স্বাস্থ্য পরীক্ষা (লেয়ার ভায়োলেশন, সাইক্লিক ইমপোর্ট, হটস্পট ও ডেড-কোড প্রার্থী)।"""
    file_out, file_in, imp_out, all_files = _build_file_adjacency(graph)

    layer_violations: list[str] = []
    for src in sorted(all_files):
        if src.startswith(("core/", "apps/core/")) and not _is_test_path(src):
            for tgt in sorted(file_out.get(src, ())):
                if tgt.startswith(("gateway/", "studio/", "ops/", "apps/gateway/", "public-mirror/")):
                    layer_violations.append(f"{src} -> {tgt}")

    cycles = _find_import_sccs(imp_out)
    hotspots = sorted(
        ((f, len(file_in.get(f, ()))) for f in all_files if not _is_test_path(f)),
        key=lambda item: (-item[1], item[0]),
    )[:15]

    zero_importer_candidates = sorted(
        f
        for f in all_files
        if f.startswith(("core/", "gateway/", "apps/core/", "apps/gateway/"))
        and not _is_test_path(f)
        and not f.endswith(("__init__.py", "main.py", "app.py"))
        and "alembic" not in f
        and len(file_in.get(f, ())) == 0
    )

    analysis_path = root / "graphify-out" / ".graphify_analysis.json"
    gods: list[Any] = []
    surprises: list[Any] = []
    if analysis_path.is_file():
        try:
            raw_a = json.loads(analysis_path.read_text(encoding="utf-8"))
            gods = raw_a.get("gods", [])[:10]
            surprises = raw_a.get("surprises", [])[:10]
        except (OSError, json.JSONDecodeError):
            pass

    return {
        "total_files": len(all_files),
        "total_nodes": len(graph.get("nodes") or []),
        "total_links": len((graph.get("links") or []) + (graph.get("edges") or [])),
        "layer_violation_count": len(layer_violations),
        "layer_violations": layer_violations,
        "import_cycle_count": len(cycles),
        "import_cycles": cycles,
        "top_hotspots": [{"file": f, "dependents": c} for f, c in hotspots],
        "zero_importer_count": len(zero_importer_candidates),
        "zero_importer_sample": zero_importer_candidates[:30],
        "god_nodes": gods,
        "surprises": surprises,
        "graph_provenance": graph.get("provenance", "graph.json"),
        "import_diagnostics_available": "import_diagnostics" in graph,
        "import_diagnostic_count": len(graph.get("import_diagnostics") or []),
        "import_diagnostics": graph.get("import_diagnostics") or [],
    }


def format_entities_for_memory(graph: dict[str, Any], domain: str) -> dict[str, Any]:
    """Format nodes and edges into MCP memory entity payload."""
    entities = [
        {
            "name": n.get("label") or n.get("id"),
            "entityType": "CodeSymbol",
            "observations": [
                f"Domain: {domain}",
                f"Source: {n.get('source_file')}:{n.get('source_location')}",
                f"Callable: {n.get('_callable', False)}",
                f"Community: {n.get('community', 'default')}",
            ],
        }
        for n in graph.get("nodes", [])
    ]
    links = (graph.get("links") or []) + (graph.get("edges") or [])
    relations = [
        {
            "from": link.get("source"),
            "to": link.get("target"),
            "relationType": link.get("relation", "relates_to"),
        }
        for link in links
    ]
    return {
        "domain": domain,
        "entity_count": len(entities),
        "relation_count": len(relations),
        "entities": entities,
        "relations": relations,
    }


def self_test() -> int:
    """Validate internal parser, blast-radius, cycle, and layer-violation invariants."""
    dummy_graph = {
        "provenance": "unit-test",
        "nodes": [
            {
                "id": "core_router",
                "label": "ModelRouter",
                "source_file": "apps/core/brain/model_router.py",
                "source_location": "L10",
                "_callable": True,
            },
            {
                "id": "gw_chat",
                "label": "chat_endpoint",
                "source_file": "gateway/routes/chat.py",
                "source_location": "L45",
                "_callable": True,
            },
            {
                "id": "test_router",
                "label": "test_model_router_fallback",
                "source_file": "tests/test_model_router.py",
                "source_location": "L12",
                "_callable": True,
            },
            {
                "id": "cyc_a",
                "label": "A",
                "source_file": "core/a.py",
                "source_location": "L1",
            },
            {
                "id": "cyc_b",
                "label": "B",
                "source_file": "core/b.py",
                "source_location": "L1",
            },
        ],
        "links": [
            {"source": "gw_chat", "target": "core_router", "relation": "calls"},
            {"source": "test_router", "target": "core_router", "relation": "imports"},
            {"source": "cyc_a", "target": "cyc_b", "relation": "imports"},
            {"source": "cyc_b", "target": "cyc_a", "relation": "imports"},
        ],
    }
    matches = query_symbol(dummy_graph, "modelrouter")
    assert len(matches) == 1 and matches[0]["label"] == "ModelRouter"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

    rels = trace_node_relations(dummy_graph, "gw_chat")
    assert len(rels) == 1 and rels[0]["relation"] == "calls"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

    payload = format_entities_for_memory(dummy_graph, "core")
    assert payload["entity_count"] == 5 and payload["relation_count"] == 4  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

    # বাংলা মন্তব্য: self-test fixture-এ caller-এর বাস্তব tests/ কখনো স্ক্যান নয়।
    with TemporaryDirectory(prefix="graph-self-test-") as directory:
        fixture_root = Path(directory)
        blast = analyze_blast_radius(dummy_graph, ["apps/core/brain/model_router.py"], root=fixture_root)
        assert blast["direct_dependent_count"] == 1  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        assert "gateway/routes/chat.py" in blast["direct_dependents"]  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        assert "tests/test_model_router.py" in blast["impacted_tests"]  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        assert "pytest tests/test_model_router.py" == blast["recommended_pytest_cmd"]  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

        cyc_blast = analyze_blast_radius(dummy_graph, ["core/a.py"], root=fixture_root)
        assert len(cyc_blast["import_cycles"]) == 1  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

        health = audit_graph_health(dummy_graph, root=fixture_root)
        assert health["import_cycle_count"] == 1  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Canonical Graphify AST Intelligence, Blast-Radius & Memory Bridge"
    )
    parser.add_argument("--self-test", action="store_true", help="Run self-tests and exit")
    parser.add_argument("--domain", choices=list(DEFAULT_DOMAINS.keys()), default="studio")
    parser.add_argument("--query", help="Search AST graph for symbol or filename")
    parser.add_argument("--trace", help="Trace all relations for a specific node ID")
    parser.add_argument(
        "--blast-radius",
        nargs="+",
        metavar="FILE",
        help="Compute downstream dependents, impacted tests, and cycle/layer risks for files",
    )
    parser.add_argument(
        "--audit",
        action="store_true",
        help="Run repo-wide graph architecture audit (cycles, layer violations, hotspots)",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Force fresh `graphify extract` if CLI is installed",
    )
    args, _ = parser.parse_known_args(argv)

    if args.self_test:
        rc = self_test()
        if rc == 0:
            print("sync_graph_to_memory self-test: PASS")
        return rc

    if args.query or args.trace or args.blast_radius or args.audit:
        existing_graph = find_existing_graph_file(ROOT)
        graph = load_or_build_graph(ROOT, refresh=args.refresh)
        _persist_graph_for_ci(existing_graph, graph)
        if args.query:
            print(json.dumps(query_symbol(graph, args.query), indent=2, ensure_ascii=False))
        elif args.trace:
            print(json.dumps(trace_node_relations(graph, args.trace), indent=2, ensure_ascii=False))
        elif args.blast_radius:
            print(
                json.dumps(
                    analyze_blast_radius(graph, args.blast_radius, root=ROOT),
                    indent=2,
                    ensure_ascii=False,
                )
            )
        elif args.audit:
            print(json.dumps(audit_graph_health(graph, root=ROOT), indent=2, ensure_ascii=False))
        return 0

    # Default sync mode (used by CI workflow regenerate-architecture-gap-baseline):
    # Try `graphify` CLI first if installed; otherwise fall back cleanly to stdlib AST graph.
    graphify = shutil.which("graphify")
    generated = ROOT / "graphify-out" / "graph.json"
    if graphify:
        extract = subprocess.run(  # nosec B603 - static list-argv tool invocation, shell=False
            [graphify, "extract", ".", "--code-only", "--output", str(ROOT)],
            cwd=ROOT,
            text=True,
            timeout=300,
            check=False,
        )
        if extract.returncode == 0 and generated.is_file():
            _write_graph_dual(generated.read_text(encoding="utf-8"))
            print(f"wrote {OUT} (via graphify CLI)")
            return 0

    if generated.is_file():
        _write_graph_dual(generated.read_text(encoding="utf-8"))
        print(f"wrote {OUT} (from cached graphify-out/graph.json)")
        return 0

    fallback_payload = build_stdlib_fallback_graph(ROOT)
    if not fallback_payload.get("nodes"):
        print("AST fallback produced an empty graph", file=sys.stderr)
        return 4
    _write_graph_dual(json.dumps(fallback_payload, ensure_ascii=False))
    print(f"wrote {OUT} (via stdlib AST fallback: {len(fallback_payload['nodes'])} nodes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
