import json
import unittest

import pytest

from ops.ci.sync_graph_to_memory import (
    analyze_blast_radius,
    audit_graph_health,
    build_stdlib_fallback_graph,
    format_entities_for_memory,
    load_or_build_graph,
    query_symbol,
    self_test,
    trace_node_relations,
)


class TestSyncGraphToMemory(unittest.TestCase):
    def test_self_test(self):
        self.assertEqual(self_test(), 0)

    def test_query_and_trace(self):
        graph = {
            "nodes": [
                {"id": "service_login", "label": "login", "source_file": "services/auth.ts", "source_location": "L10"},
                {"id": "comp_btn", "label": "LoginButton", "source_file": "components/LoginButton.tsx", "source_location": "L5"},
            ],
            "edges": [
                {"source": "comp_btn", "target": "service_login", "relation": "calls"},
            ],
        }
        res = query_symbol(graph, "Login")
        self.assertEqual(len(res), 2)

        rels = trace_node_relations(graph, "comp_btn")
        self.assertEqual(len(rels), 1)
        self.assertEqual(rels[0]["target"], "service_login")

        payload = format_entities_for_memory(graph, "studio")
        self.assertEqual(payload["entity_count"], 2)
        self.assertEqual(payload["relation_count"], 1)


# বাংলা মন্তব্য: বাস্তব tmp-repo দিয়ে resolver যাচাই; runtime project import নয়।
def _fixture_graph(tmp_path, files, scan_dirs=("core", "gateway", "scripts", "ops", "tests")):
    for name, source in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    return build_stdlib_fallback_graph(tmp_path, scan_dirs=scan_dirs)


def _imports(graph, source):
    return {edge["target"].removeprefix("file:") for edge in graph["edges"]
            if edge["relation"] == "imports" and edge["source"] == f"file:{source}"}


@pytest.mark.parametrize("source,statement,target", [
    ("core/pkg/use.py", "from .sibling import value", "core/pkg/sibling.py"),
    ("core/pkg/use.py", "from ..config import value", "core/config.py"),
    ("core/pkg/use.py", "from .. import config", "core/config.py"),
    ("core/pkg/use.py", "from . import sibling", "core/pkg/sibling.py"),
    ("core/pkg/__init__.py", "from . import sibling", "core/pkg/sibling.py"),
    ("core/pkg/deep/use.py", "from ...config import value", "core/config.py"),
])
def test_relative_imports_use_the_importers_package(tmp_path, source, statement, target):
    graph = _fixture_graph(tmp_path, {
        "core/config.py": "value = 1", "gateway/config.py": "value = 2",
        "core/pkg/sibling.py": "value = 3", "gateway/sibling.py": "value = 4",
        source: statement,
    })
    assert _imports(graph, source) == {target}


def test_relative_missing_module_never_falls_back_to_another_layer(tmp_path):
    graph = _fixture_graph(tmp_path, {
        "core/pkg/use.py": "from .config import value",
        "gateway/config.py": "value = 2",
    })
    assert _imports(graph, "core/pkg/use.py") == set()


def test_relative_import_beyond_top_level_is_not_guessed(tmp_path):
    graph = _fixture_graph(tmp_path, {
        "core/use.py": "from ...config import value",
        "gateway/config.py": "value = 2",
    })
    assert _imports(graph, "core/use.py") == set()
    assert graph["import_diagnostics"][0]["reason"] == "relative-beyond-top-level"


def test_canonical_module_wins_over_a_stripped_alias(tmp_path):
    graph = _fixture_graph(tmp_path, {
        "core/use.py": "import core.config",
        "core/config.py": "value = 1",
        "gateway/core/config.py": "value = 2",
    })
    assert _imports(graph, "core/use.py") == {"core/config.py"}
    assert graph["import_diagnostics"] == []


def test_ambiguous_alias_reports_candidates_without_an_edge(tmp_path):
    graph = _fixture_graph(tmp_path, {
        "core/use.py": "from config import value",
        "core/config.py": "value = 1", "gateway/config.py": "value = 2",
    })
    assert _imports(graph, "core/use.py") == set()
    assert graph["import_diagnostics"] == [{
        "source_file": "core/use.py", "line": 1, "module": "config",
        "reason": "ambiguous-alias", "candidates": ["core/config.py", "gateway/config.py"],
    }]


def test_unique_legacy_alias_still_resolves(tmp_path):
    graph = _fixture_graph(tmp_path, {
        "tests/test_use.py": "from brain.router import Router",
        "core/brain/router.py": "class Router: pass",
    })
    assert _imports(graph, "tests/test_use.py") == {"core/brain/router.py"}


def test_explicit_cross_layer_imports_remain_real_findings(tmp_path):
    graph = _fixture_graph(tmp_path, {
        "core/use.py": "import gateway.config\nfrom scripts.tool import run",
        "gateway/config.py": "value = 1", "ops/tool.py": "def run(): pass",
    })
    report = audit_graph_health(graph, tmp_path)
    assert report["layer_violations"] == [
        "core/use.py -> gateway/config.py", "core/use.py -> ops/tool.py",
    ]


def test_repeated_imports_produce_only_one_file_edge(tmp_path):
    graph = _fixture_graph(tmp_path, {
        "core/use.py": "import core.config\nfrom core.config import a, b\nimport core.config",
        "core/config.py": "a = b = 1",
    })
    edges = [edge for edge in graph["edges"] if edge["relation"] == "imports"]
    assert edges == [{"source": "file:core/use.py", "target": "file:core/config.py", "relation": "imports"}]


def test_fallback_graph_matches_canonical_schema(tmp_path):
    # বাংলা মন্তব্য (#3118 রুট-কজ #৪): fallback এখন canonical {metadata, nodes,
    # edges} স্কিমায় লেখে — অর্থাৎ graph_refresh.py-র validate_graph fallback-লেখা
    # root graph.json-কে বৈধ গণ্য করে (Rule 16: এক artifact, এক রায়)।
    from ops.ci.graph_refresh import validate_graph

    graph = _fixture_graph(tmp_path, {
        "core/use.py": "import core.config",
        "core/config.py": "value = 1",
    })
    assert graph["edges"]  # canonical key উপস্থিত
    assert "links" not in graph  # পুরোনো স্কিমা key সম্পূর্ণ বাদ (Rule 12)
    meta = graph["metadata"]
    assert meta["indexed"] is True
    assert meta["nodesCount"] == len(graph["nodes"])
    assert meta["edgesCount"] == len(graph["edges"])
    assert meta["fileCount"] == len({n["source_file"] for n in graph["nodes"]})
    assert meta["generatedBy"] == "supremeai-sync-graph-stdlib-ast"
    assert graph["provenance"] == "stdlib-ast-fallback"  # blast/audit consumer চুক্তি
    (tmp_path / "graph.json").write_text(json.dumps(graph, ensure_ascii=False), encoding="utf-8")
    # graph_refresh.py-র রায়: fallback-লেখা গ্রাফ এখন বৈধ (schema-unification প্রমাণ)
    assert validate_graph(tmp_path / "graph.json") == []
    assert validate_graph(tmp_path / "graph.json") == []


def test_scan_order_does_not_change_graph_or_ambiguity(tmp_path):
    files = {
        "core/use.py": "import config", "core/config.py": "value = 1",
        "gateway/config.py": "value = 2", "ops/use.py": "import core.config",
    }
    forward = _fixture_graph(tmp_path, files)
    reverse = build_stdlib_fallback_graph(tmp_path, scan_dirs=("tests", "ops", "scripts", "gateway", "core", "core"))
    assert forward == reverse


def test_default_scan_includes_current_app_and_ops_layout(tmp_path):
    files = {
        "apps/core/use.py": "import gateway.config\nfrom scripts.tool import run",
        "apps/gateway/config.py": "value = 1",
        "ops/tool.py": "def run(): pass",
    }
    for name, source in files.items():
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8")
    graph = build_stdlib_fallback_graph(tmp_path)
    assert _imports(graph, "apps/core/use.py") == {"apps/gateway/config.py", "ops/tool.py"}
    assert audit_graph_health(graph, tmp_path)["layer_violations"] == [
        "apps/core/use.py -> apps/gateway/config.py", "apps/core/use.py -> ops/tool.py",
    ]


def test_package_initializer_has_python_precedence_over_same_name_file(tmp_path):
    graph = _fixture_graph(tmp_path, {
        "core/use.py": "import core.config",
        "core/config.py": "value = 1", "core/config/__init__.py": "value = 2",
    })
    assert _imports(graph, "core/use.py") == {"core/config/__init__.py"}


def test_relative_cycles_are_detected(tmp_path):
    graph = _fixture_graph(tmp_path, {
        "core/a.py": "from . import b", "core/b.py": "from . import a",
    })
    assert audit_graph_health(graph, tmp_path)["import_cycles"] == [["core/a.py", "core/b.py"]]


def test_reports_keep_ambiguity_visible(tmp_path):
    graph = _fixture_graph(tmp_path, {
        "core/use.py": "import config", "core/config.py": "value = 1", "gateway/config.py": "value = 2",
    })
    for report in (audit_graph_health(graph, tmp_path), analyze_blast_radius(graph, ["core/use.py"], tmp_path)):
        assert report["import_diagnostic_count"] == 1
        assert report["import_diagnostics"] == graph["import_diagnostics"]


def test_self_test_is_independent_of_callers_test_tree(tmp_path, monkeypatch):
    extra = tmp_path / "tests/test_extra_model_router.py"
    extra.parent.mkdir()
    extra.write_text("", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert self_test() == 0


def test_package_and_explicit_child_imports_are_both_preserved(tmp_path):
    graph = _fixture_graph(tmp_path, {
        "core/use.py": "from core.pkg import child\nfrom core.pkg import *",
        "core/pkg/__init__.py": "value = 1", "core/pkg/child.py": "value = 2",
    })
    assert _imports(graph, "core/use.py") == {"core/pkg/__init__.py", "core/pkg/child.py"}


def test_cached_graph_without_diagnostics_is_not_reported_as_verified(tmp_path):
    graph = {"nodes": [], "links": [], "provenance": "cached-graph"}
    for report in (audit_graph_health(graph, tmp_path), analyze_blast_radius(graph, [], tmp_path)):
        assert report["import_diagnostics_available"] is False
    assert "import_diagnostics" not in graph


def test_ambiguous_package_cannot_guess_from_a_unique_child(tmp_path):
    graph = _fixture_graph(tmp_path, {
        "core/use.py": "from pkg import child",
        "core/pkg/__init__.py": "", "gateway/pkg/__init__.py": "",
        "core/pkg/child.py": "value = 1",
    })
    assert _imports(graph, "core/use.py") == set()
    assert graph["import_diagnostics"][0]["module"] == "pkg"


def test_existing_cached_graph_is_loaded_without_fallback_rebuild(tmp_path, monkeypatch):
    path = tmp_path / "graphify-out/graph.json"
    path.parent.mkdir()
    cached = {"nodes": [{"id": "cached"}], "links": [], "provenance": "fixture-cache"}
    path.write_text(json.dumps(cached), encoding="utf-8")
    import ops.ci.sync_graph_to_memory as engine

    def unexpected_rebuild(*args, **kwargs):
        raise AssertionError("বাংলা মন্তব্য: cached graph lifecycle বদলানো যাবে না")

    monkeypatch.setattr(engine, "build_stdlib_fallback_graph", unexpected_rebuild)
    assert load_or_build_graph(tmp_path) == cached
    assert json.loads(path.read_text(encoding="utf-8")) == cached


# বাংলা মন্তব্য (Rule 16 dual-path চুক্তি): query/trace/blast-radius/audit মোডে গ্রাফ
# তাজা বানালে সেটি রুট + docs/generated মিররে persist হতে হবে — নইলে weekly
# graph-health-sweep চললেও workspace-এ কোনো graph.json artifact থাকে না।
def test_persist_graph_writes_only_when_no_existing_graph(monkeypatch):
    import ops.ci.sync_graph_to_memory as engine

    calls: list[str] = []
    monkeypatch.setattr(engine, "_write_graph_dual", lambda payload: calls.append(payload))
    graph = {"nodes": [{"id": "n1"}], "links": []}

    engine._persist_graph_for_ci(None, graph)
    assert len(calls) == 1
    assert calls[0] == json.dumps(graph, ensure_ascii=False)

    # বিদ্যমান ফাইল থাকলে একই বাইট পুনর্লেখা বর্জ্য (Rule 19) — লেখা হবে না।
    engine._persist_graph_for_ci(tmp_existing(), graph)
    assert len(calls) == 1


def tmp_existing():
    from pathlib import Path

    return Path("already-built-graph.json")


def test_write_graph_dual_silent_success_writes_both_paths(tmp_path, monkeypatch, capsys):
    import ops.ci.sync_graph_to_memory as engine

    monkeypatch.setattr(engine, "OUT", tmp_path / "graph.json")
    monkeypatch.setattr(engine, "OUT_COMMITTED", tmp_path / "docs" / "generated" / "graph.json")
    payload = json.dumps({"nodes": [1], "links": []}, ensure_ascii=False)

    engine._write_graph_dual(payload)

    captured = capsys.readouterr()
    assert captured.out == ""  # --audit stdout redirect-বান্ধব থাকতে হবে
    assert captured.err == ""  # সাফল্যে কোনো debug print নেই — ফাইলই প্রমাণ
    assert (tmp_path / "graph.json").read_text(encoding="utf-8") == payload
    assert (tmp_path / "docs" / "generated" / "graph.json").read_text(encoding="utf-8") == payload


def test_write_graph_dual_mirror_failure_warns_on_stderr(tmp_path, monkeypatch, capsys):
    import ops.ci.sync_graph_to_memory as engine

    monkeypatch.setattr(engine, "OUT", tmp_path / "graph.json")
    # বাংলা মন্তব্য: parent-টি ফাইল — mkdir ব্যর্থ হবেই (mirror-write fail-closed লেন)
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setattr(engine, "OUT_COMMITTED", blocker / "generated" / "graph.json")

    engine._write_graph_dual(json.dumps({"nodes": [1]}, ensure_ascii=False))

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "WARN: mirror write" in captured.err  # নীরব ব্যর্থতা নয়


def test_persist_graph_failure_is_loud_fail_closed(monkeypatch):
    import ops.ci.sync_graph_to_memory as engine

    def broken_write(payload):
        raise OSError("disk full")

    monkeypatch.setattr(engine, "_write_graph_dual", broken_write)
    # বাংলা মন্তব্য: রুট-লেখা ব্যর্থ মানে নাইটলি job লাল — লাউড সংকেত, নীরব ব্যর্থতা নয়।
    with pytest.raises(OSError):
        engine._persist_graph_for_ci(None, {"nodes": [1]})


def test_main_audit_persists_fresh_graph_and_keeps_stdout_pure_json(tmp_path, monkeypatch, capsys):
    import ops.ci.sync_graph_to_memory as engine

    root = tmp_path / "repo"
    pkg = root / "core" / "pkg"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "a.py").write_text("import core.pkg.b\n\n\ndef fa():\n    return 1\n", encoding="utf-8")
    (pkg / "b.py").write_text("def fb():\n    return 2\n", encoding="utf-8")

    # বাংলা মন্তব্য: main() গ্লোবাল ROOT/OUT/OUT_COMMITTED call-টাইমে পড়ে, তাই
    # monkeypatch দিয়ে বাস্তব nightly-sweep পরিবেশ হুবহু অনুকরণ করা যায়।
    monkeypatch.setattr(engine, "ROOT", root)
    monkeypatch.setattr(engine, "OUT", root / "graph.json")
    monkeypatch.setattr(engine, "OUT_COMMITTED", root / "docs" / "generated" / "graph.json")

    rc = engine.main(["--audit"])
    assert rc == 0

    captured = capsys.readouterr()
    report = json.loads(captured.out)  # stdout = বিশুধ JSON (redirect-safe)
    assert "total_files" in report and "import_cycle_count" in report

    graph = json.loads((root / "graph.json").read_text(encoding="utf-8"))
    assert graph.get("nodes")  # তাজা নির্মিত গ্রাফ এখন persist হয়
    mirror = json.loads((root / "docs" / "generated" / "graph.json").read_text(encoding="utf-8"))
    assert mirror == graph


if __name__ == "__main__":
    unittest.main()
