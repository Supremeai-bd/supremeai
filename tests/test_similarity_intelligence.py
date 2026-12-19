"""বাংলা: offline Phase1–2 evidence, conservative binding, indexed recall ও no-auto-delete।"""

import ast
import itertools
import json
import random
import sys
from collections import Counter
from types import SimpleNamespace

import pytest

from scripts.advanced_analysis import duplicate_logic_detector as logic
from scripts.ci import detect_new_duplicates as engine
from scripts.quality import self_audit_scan as audit


def fingerprint(source):
    return logic.normalize_ast(ast.parse(source).body[0])


def source(name="alpha", param="value"):
    return (f"def {name}({param}):\n"
            f"    result = {param} + {param}\n"
            "    result = result * 2\n"
            "    return result\n")


def write(root, name, content):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def fake_functions(sources):
    return [SimpleNamespace(file=f"{i}.py", normalized_source=text)
            for i, text in enumerate(sources)]


def test_local_renames_preserve_bindings_without_mutating_input():
    tree = ast.parse(source()).body[0]
    before = ast.dump(tree)
    result = logic.normalize_ast(tree)
    assert ast.dump(tree) == before
    assert result == fingerprint(source("fetch", "uid"))
    assert len(logic.compute_structural_hash(result)) == 64


@pytest.mark.parametrize("left,right", [
    ("def f(a,b): return a+a", "def f(a,b): return a+b"),
    ("def f(x): return x+1", "def f(x): return x+2"),
    ("def f(x): return x+1", "def f(x): return x-1"),
    ("def f(x): return True", "def f(x): return 1"),
    ('def f(x): return "admin"', 'def f(x): return "user"'),
    ("def f(x): return x.authorize()", "def f(x): return x.authenticate()"),
    ("def f(x): return len(x)", "def f(x): return sum(x)"),
    ("def f(x): return target(owner=x)", "def f(x): return target(tenant=x)"),
    ("@admin_only\ndef f(x): return x", "@public\ndef f(x): return x"),
    ("def f(x=1): return x", "def f(x=2): return x"),
    ("def f(x: int): return x", "def f(x: str): return x"),
    ("def f(x): return _v_0 + x", "def f(x): return x + x"),
])
def test_meaningful_differences_are_not_erased(left, right):
    assert fingerprint(left) != fingerprint(right)


def test_globals_not_confused_with_locals_and_binding_reuse_matters():
    assert fingerprint("def f(x):\n y=x\n return y+y") != fingerprint(
        "def f(x):\n y=x\n return y+x"
    )
    assert fingerprint("def f(x):\n global shared\n shared=x\n return shared") != fingerprint(
        "def f(x):\n shared=x\n return shared"
    )


def test_docstrings_comments_formatting_ignored_but_string_values_preserved():
    assert fingerprint('def f(x):\n "description"\n return x + 1 # note') == fingerprint(
        'def renamed(y):\n "different docs"\n return y+1'
    )


def test_async_and_keyword_only_arguments_are_extracted_and_normalized(tmp_path):
    text = "async def f(x, /, *, tenant=1):\n result=x+tenant\n return result\n"
    path = write(tmp_path, "a.py", text)
    funcs, _ = logic.extract_functions_from_file(str(path), min_lines=3)
    assert len(funcs) == 1
    assert funcs[0].param_count == 2
    assert fingerprint(text) == fingerprint(text.replace("f(", "g(").replace("x", "item").replace("tenant", "owner"))
    assert fingerprint(text) != fingerprint(text.replace("async ", ""))


@pytest.mark.parametrize("body", [
    "return [x for x in values]", "return lambda x: x + values",
    "def nested(x):\n        return x+values\n    return nested(1)",
])
def test_nested_scope_fallback_does_not_guess_alpha_equivalence(body):
    left = "def f(values):\n    " + body
    right = left.replace("values", "items")
    assert fingerprint(left) != fingerprint(right)


def test_extraction_min_lines_applies_to_exact_hash_candidates(tmp_path):
    path = write(tmp_path, "a.py", "def a(x): return x\n" + source("longer"))
    funcs, _ = logic.extract_functions_from_file(str(path), min_lines=3)
    assert [f.name for f in funcs] == ["longer"]
    assert all(f.body_line_count >= 3 for f in funcs)
    with pytest.raises(ValueError):
        logic.extract_functions_from_file(str(path), min_lines=0)


def test_python_encoding_and_parse_error_evidence(tmp_path):
    path = tmp_path / "latin.py"
    path.write_bytes(b"# coding: latin-1\ndef f(x):\n return '\xe9'\n")
    errors = []
    assert logic.extract_functions_from_file(str(path), errors=errors)[0]
    path.write_text("def broken(:", encoding="utf-8")
    assert logic.extract_functions_from_file(str(path), errors=errors) == ([], [])
    assert errors == [{"path": str(path), "kind": "SyntaxError"}]


def test_shingles_preserve_order_and_multiplicity():
    a = logic.token_shingles("a b c a b c a b c")
    b = logic.token_shingles("a b c a b c")
    c = logic.token_shingles("c b a c b a c b a")
    assert a != b
    assert logic.shingle_similarity(a, b) < 1
    assert logic.shingle_similarity(a, c) < 1
    assert logic.shingle_similarity(Counter(), Counter()) == 0


@pytest.mark.parametrize("threshold", [.2, .5, .8, 1.0])
def test_index_matches_brute_force_recall_on_deterministic_corpus(threshold):
    rng = random.Random(1684)
    sources = [" ".join(rng.choices(list("abcdefgh"), k=rng.randint(8, 30))) for _ in range(35)]
    sources += sources[:5]
    funcs = fake_functions(sources)
    pairs, stats = logic.indexed_similarity_pairs(funcs, threshold, max_pairs=10000)
    counters = [logic.token_shingles(s) for s in sources]
    expected = {(i, j) for i, j in itertools.combinations(range(len(funcs)), 2)
                if logic.shingle_similarity(counters[i], counters[j]) >= threshold}
    assert {(i, j) for i, j, _ in pairs} == expected
    assert stats["budget_exhausted"] is False


def test_index_avoids_all_pairs_for_disjoint_shingles():
    funcs = fake_functions([f"item{i}_a item{i}_b item{i}_c item{i}_d" for i in range(500)])
    pairs, stats = logic.indexed_similarity_pairs(funcs, .8)
    assert pairs == []
    assert stats["pairs_compared"] == 0


def test_all_overlapping_edges_are_retained_not_greedily_visited():
    funcs = fake_functions(["a b c d e f", "a b c d x y", "a b x d x y"])
    pairs, _ = logic.indexed_similarity_pairs(funcs, .14)
    assert {(i, j) for i, j, _ in pairs} == {(0, 1), (1, 2)}


def test_dense_input_budget_is_explicit_partial_not_clean():
    funcs = fake_functions(["same repeated code tokens"] * 20)
    pairs, stats = logic.indexed_similarity_pairs(funcs, .8, max_pairs=3)
    assert len(pairs) == stats["pairs_compared"] == 3
    assert stats["budget_exhausted"] is True


def test_changed_filter_keeps_pairs_with_unchanged_counterpart():
    funcs = fake_functions(["same repeated code tokens"] * 3)
    pairs, _ = logic.indexed_similarity_pairs(funcs, .8, changed={"0.py"})
    assert {(i, j) for i, j, _ in pairs} == {(0, 1), (0, 2)}


@pytest.mark.parametrize("threshold,budget", [(0, 1), (1.1, 1), (float("nan"), 1), (.8, 0)])
def test_invalid_join_configuration_rejected(threshold, budget):
    with pytest.raises(ValueError):
        logic.indexed_similarity_pairs([], threshold, max_pairs=budget)


def test_report_is_deterministic_advisory_with_unknown_semantics(tmp_path):
    write(tmp_path, "a.py", source())
    write(tmp_path, "services/b.py", source("fetch", "uid"))
    report = engine.build_similarity_report(tmp_path, min_lines=3)
    assert report == engine.build_similarity_report(tmp_path, min_lines=3)
    assert report["scan_status"] == "COMPLETE"
    assert len(report["candidates"]) == 1
    pair = report["candidates"][0]
    assert pair["structural_fingerprint_equal"] is True
    assert pair["dimensions"]["semantic"] is None
    assert pair["dimensions"]["behavior"] is None
    assert pair["automatic_consolidation_allowed"] is False
    assert pair["action"] == "review_only"
    assert "different_contexts" in pair["review_reasons"]
    assert report["semantic_analysis"]["status"] == "NOT_COMPUTED"
    assert report["parameters"]["threshold_calibrated"] is False
    assert "return result" not in json.dumps(report)


def test_existing_registry_annotates_but_never_suppresses_pair(tmp_path):
    write(tmp_path, "core/auth/a.py", source())
    write(tmp_path, "browser/a.py", source("g", "item"))
    registry = {"entries": [{"id": "intentional-fixture", "kind": "in-repo",
                "source_ssot": "core/auth/a.py", "consumer": "browser/a.py",
                "reason": "separate process", "review_date": "2000-01-01"}]}
    pair = engine.build_similarity_report(tmp_path, min_lines=3, registry=registry)["candidates"][0]
    assert pair["intentional_registry"][0]["id"] == "intentional-fixture"
    assert pair["intentional_registry"][0]["review_overdue"] is True
    assert "security_boundary_review" in pair["review_reasons"]
    assert pair["automatic_consolidation_allowed"] is False


def test_exact_multilanguage_reuses_sha256_auditor_and_normalized_python(tmp_path, monkeypatch):
    import hashlib

    calls = []
    real_hash = hashlib.sha256
    monkeypatch.setattr(audit.hashlib, "sha256", lambda data: calls.append(data) or real_hash(data))
    text = "export function fixture() { return 'same long literal repeated for test'; }\n"
    write(tmp_path, "a.ts", text)
    write(tmp_path, "b.ts", text)
    write(tmp_path, "a.py", source())
    write(tmp_path, "b.py", "# only formatting differs\n" + source().replace(" + ", "+"))
    report = engine.build_similarity_report(tmp_path, min_lines=3)
    assert ["a.ts", "b.ts"] in report["exact_files"]
    assert ["a.py", "b.py"] in report["normalized_python_files"]
    assert calls


def test_report_marks_syntax_errors_and_budget_truncation_partial(tmp_path):
    write(tmp_path, "broken.py", "def invalid(:\n")
    for name in ["a", "b", "c"]:
        write(tmp_path, name + ".py", source(name))
    report = engine.build_similarity_report(tmp_path, min_lines=3, max_pairs=1)
    assert report["scan_status"] == "PARTIAL"
    assert report["coverage"]["budget_exhausted"] is True
    assert report["coverage"]["errors"] == [{"path": "broken.py", "kind": "SyntaxError"}]


def test_symlink_cycles_and_outside_source_are_not_followed(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    write(outside, "private.py", source())
    root = tmp_path / "root"
    root.mkdir()
    (root / "escape").symlink_to(outside, target_is_directory=True)
    (root / "cycle").symlink_to(root, target_is_directory=True)
    report = engine.build_similarity_report(root)
    assert report["coverage"]["python_files_discovered"] == 0
    assert report["candidates"] == report["exact_files"] == []


def test_cache_build_and_tests_excluded_from_structural_scan(tmp_path):
    for name in [".cache/a.py", ".venv-custom/a.py", "build/a.py", "tests/test_example.py"]:
        write(tmp_path, name, source())
    report = engine.build_similarity_report(tmp_path, min_lines=3)
    assert report["coverage"]["functions"] == 0


def test_cli_report_exit_and_stale_output_invalidation(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    write(root, "a.py", source())
    write(root, "b.py", source("other"))
    report_dir = tmp_path / "reports"
    args = ["--scope", "similarity", "--scan-root", str(root), "--min-lines", "3",
            "--report-dir", str(report_dir)]
    assert engine.main(args) == 0
    report = report_dir / "similarity-summary.json"
    assert json.loads(report.read_text())["candidates"]
    assert engine.main(args + ["--similarity", "0"]) == 2
    assert not report.exists()


def test_unknown_git_diff_is_not_full_scan_or_empty_clean(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "_similarity_changed_files", lambda *args: None)
    assert engine.main(["--scope", "similarity", "--similarity-changed-only", "--scan-root", str(tmp_path),
                        "--report-dir", str(tmp_path / "out")]) == 2
    assert not (tmp_path / "out/similarity-summary.json").exists()


def test_no_changed_files_does_not_scan_whole_repo(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("empty changed-file scan traversed source")

    monkeypatch.setattr(audit, "iter_files", forbidden)
    report = engine.build_similarity_report(tmp_path, changed=set())
    assert report["coverage"]["functions"] == 0
    assert report["scope"] == "touching_changed_files"


def test_partial_cli_returns_tool_error_but_publishes_honest_report(tmp_path):
    write(tmp_path, "broken.py", "def invalid(:")
    out = tmp_path / "out"
    assert engine.main(["--scope", "similarity", "--scan-root", str(tmp_path), "--report-dir", str(out)]) == 2
    assert json.loads((out / "similarity-summary.json").read_text())["scan_status"] == "PARTIAL"


def test_existing_repo_and_cross_scope_defaults_unchanged():
    args = engine.parse_args([])
    assert args.scope == "repo"
    assert args.max_new is None
    assert engine.parse_args(["--scope", "cross-repo"]).scope == "cross-repo"


def test_workflows_reuse_existing_lanes_without_turning_similarity_into_gate():
    from pathlib import Path
    import yaml

    root = Path(__file__).resolve().parents[1]
    for filename, step_name, changed in [
        ("unified-pipeline.yml", "Advisory Python similarity evidence", False),
        ("ops-maintenance.yml", "Full similarity advisory", False),
    ]:
        if filename == "ops-maintenance.yml":  # বাংলা: umbrella + `_nightly-*.yml` — কার্যকর flattened রূপ
            sys.path.insert(0, str(root / "tests" / "ci"))
            from nightly_ops_support import nightly_jobs
            jobs = nightly_jobs()
        else:
            jobs = yaml.safe_load((root / ".github/workflows" / filename).read_text())["jobs"]
        matches = [step for job in jobs.values() for step in job.get("steps", [])
                   if step.get("name") == step_name]
        assert len(matches) == 1
        step = matches[0]
        assert step["continue-on-error"] is True
        assert "--scope similarity" in step["run"]
        assert ("--similarity-changed-only" in step["run"]) == changed
        assert "--max-new" not in step["run"]


def test_legacy_near_similarity_does_not_silently_discard_budget_error(monkeypatch):
    monkeypatch.setattr(logic, "indexed_similarity_pairs",
                        lambda *args: ([], {"budget_exhausted": True}))
    with pytest.raises(RuntimeError, match="budget exhausted"):
        logic.detect_substring_body_similarity([], 1, .8)


def test_float_threshold_length_boundary_preserves_recall():
    tokens = [f"word{i}" for i in range(102)]
    funcs = fake_functions([" ".join(tokens[:9]), " ".join(tokens)])
    a, b = [logic.token_shingles(f.normalized_source) for f in funcs]
    assert logic.shingle_similarity(a, b) == .07
    pairs, _ = logic.indexed_similarity_pairs(funcs, .07)
    assert {(i, j) for i, j, _ in pairs} == {(0, 1)}


def test_extractor_keeps_original_method_names_with_owned_tree_optimization(tmp_path):
    path = write(tmp_path, "a.py", "class First:\n    def original(self, item):\n        return item\n"
                 "    def second(self, value):\n        return value\n")
    funcs, classes = logic.extract_functions_from_file(str(path))
    assert [f.qname for f in funcs] == ["First.original", "First.second"]
    assert classes[0].method_names == ["original", "second"]


def test_legacy_zero_importers_is_not_deletion_evidence():
    import os

    path = os.path.abspath("fixture.py")
    lines = []
    logic._append_importer_line(lines, {"importer_counts": {path: {"prod": 0, "test": 0}}}, path)
    assert "deletion evidence নয়" in "".join(lines)
    assert "মুছার উপযুক্ত" not in "".join(lines)


def test_normalized_files_preserve_url_and_security_literal_differences(tmp_path):
    write(tmp_path, "a.py", 'def endpoint():\n    return "https://admin.example/authorize"\n')
    write(tmp_path, "b.py", 'def endpoint():\n    return "https://admin.example/authenticate"\n')
    report = engine.build_similarity_report(tmp_path, min_lines=1)
    assert report["normalized_python_files"] == []


def test_normalizer_does_not_leak_local_mapping_to_module_scope():
    tree = ast.parse("def f(value):\n return value\nvalue = 1\n")
    normalized = logic.ASTNormalizer().visit(tree)
    assert normalized.body[1].targets[0].id == "value"


def test_measured_similarity_cost_stays_out_of_tier1_and_has_own_base_parent():
    from pathlib import Path
    import yaml

    root = Path(__file__).resolve().parents[1]
    jobs = yaml.safe_load((root / ".github/workflows/unified-pipeline.yml").read_text())["jobs"]
    assert not any(step.get("name") == "Advisory Python similarity evidence"
                   for step in jobs["runtime-readiness"]["steps"])
    heavy = jobs["render-heavy-gate-fallback"]["steps"]
    step = next(s for s in heavy if s.get("name") == "Advisory Python similarity evidence")
    assert "--scope similarity" in step["run"]
    # বাংলা (#2344): PR-mode dispatch (`pr_number`) কিউ-সহ অবসরপ্রাপ্ত — `!inputs.pr_number`
    # ক্লজ মৃত হয়েছিল, তাই শর্ত সরল হয়েছে; লক নতুন স্ট্রিং ধরে। সুরক্ষা অক্ষত:
    # similarity স্ক্যান শুধু `guards`-শার্ডে schedule/dispatch-এই চলে (PR critical path-এ নয়)।
    assert step["if"] == ("matrix.shard == 'guards' && "
                          "(github.event_name == 'schedule' || github.event_name == 'workflow_dispatch')")
    checkout = next(s for s in heavy if s.get("uses", "").startswith("actions/checkout@"))
    assert checkout["with"]["fetch-depth"] >= 2


def git_fixture(root, *args):
    import subprocess

    return subprocess.run(["git", "-C", str(root), *args], check=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout


def initialized_repository(root):
    root.mkdir(exist_ok=True)
    git_fixture(root, "init", "-q")
    git_fixture(root, "config", "user.email", "fixture@example.invalid")
    git_fixture(root, "config", "user.name", "Similarity Fixture")
    write(root, "a.py", source())
    write(root, "b.py", "def distinct(value):\n    return value - 917\n")
    git_fixture(root, "add", ".")
    git_fixture(root, "commit", "-qm", "fixture baseline")
    return git_fixture(root, "rev-parse", "HEAD").decode().strip()


@pytest.mark.parametrize("edit_kind", ["unstaged", "staged", "untracked", "committed"])
def test_changed_only_includes_actual_working_tree_edits(tmp_path, edit_kind):
    root = tmp_path / "repo"
    base = initialized_repository(root)
    name = "new.py" if edit_kind == "untracked" else "b.py"
    write(root, name, source("renamed", "item"))
    if edit_kind in {"staged", "committed"}:
        git_fixture(root, "add", name)
    if edit_kind == "committed":
        git_fixture(root, "commit", "-qm", "introduce advisory clone")
    out = tmp_path / "report"
    assert engine.main(["--scope", "similarity", "--scan-root", str(root),
                        "--similarity-changed-only", "--base-ref", base, "--min-lines", "3",
                        "--report-dir", str(out)]) == 0
    report = json.loads((out / "similarity-summary.json").read_text())
    assert len(report["candidates"]) == 1
    assert {report["candidates"][0][side]["path"] for side in ("a", "b")} == {"a.py", name}


def test_changed_only_subdirectory_paths_and_newline_names(tmp_path):
    root = tmp_path / "repo"
    base = initialized_repository(root)
    write(root, "scope/a.py", source())
    git_fixture(root, "add", ".")
    git_fixture(root, "commit", "-qm", "nested corpus")
    # বাংলা: baseline-এ nested corpus আছে; quoted/newline path-ও raw Git NUL stream-এ অক্ষত।
    base = git_fixture(root, "rev-parse", "HEAD").decode().strip()
    write(root, "scope/new\nবাংলা.py", source("renamed"))
    write(root, "outside.py", source("outside"))
    out = tmp_path / "report"
    assert engine.main(["--scope", "similarity", "--scan-root", str(root / "scope"),
                        "--similarity-changed-only", "--base-ref", base, "--min-lines", "3",
                        "--report-dir", str(out)]) == 0
    report = json.loads((out / "similarity-summary.json").read_text())
    assert len(report["candidates"]) == 1
    assert {report["candidates"][0][s]["path"] for s in ("a", "b")} == {"a.py", "new\nবাংলা.py"}


def test_changed_only_git_inventory_failure_invalidates_old_report(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    base = initialized_repository(root)
    out = tmp_path / "report"
    write(out, "similarity-summary.json", '{"scan_status":"COMPLETE"}')
    real_run = engine.subprocess.run

    def fail_untracked(args, **kwargs):
        if "ls-files" in args:
            import subprocess
            return subprocess.CompletedProcess(args, 128, stdout=b"", stderr=b"failed")
        return real_run(args, **kwargs)

    monkeypatch.setattr(engine.subprocess, "run", fail_untracked)
    assert engine.main(["--scope", "similarity", "--scan-root", str(root),
                        "--similarity-changed-only", "--base-ref", base,
                        "--report-dir", str(out)]) == 2
    assert not (out / "similarity-summary.json").exists()


def test_changed_join_never_enumerates_unchanged_to_unchanged_postings():
    funcs = fake_functions(["identical"] * 500)
    pairs, stats = logic.indexed_similarity_pairs(funcs, .9, changed={"499.py"})
    assert len(pairs) == 499
    assert stats["pairs_compared"] == 499
    assert stats["posting_hits"] == 499
    assert stats["budget_exhausted"] is False


@pytest.mark.parametrize("threshold", [.3, .5, .8, 1.0])
def test_changed_join_matches_filtered_full_pairs_for_every_position(threshold):
    rng = random.Random(73)
    funcs = fake_functions([" ".join(rng.choices("abcdef", k=12)) for _ in range(20)])
    full, stats = logic.indexed_similarity_pairs(funcs, threshold, max_pairs=10000)
    assert not stats["budget_exhausted"]
    for changed in ({"0.py"}, {"19.py"}, {"0.py", "9.py", "19.py"}, set()):
        pairs, stats = logic.indexed_similarity_pairs(funcs, threshold, max_pairs=10000, changed=changed)
        assert pairs == [pair for pair in full if funcs[pair[0]].file in changed
                         or funcs[pair[1]].file in changed]
        assert not stats["budget_exhausted"]


def test_changed_inventory_honors_ignore_and_nested_git_relative_config(tmp_path):
    root = tmp_path / "repo"
    initialized_repository(root)
    write(root, ".gitignore", "*.ignored.py\n")
    write(root, "nested/a.py", source())
    git_fixture(root, "add", ".")
    git_fixture(root, "commit", "-qm", "nested baseline")
    base = git_fixture(root, "rev-parse", "HEAD").decode().strip()
    git_fixture(root, "config", "diff.relative", "true")
    write(root, "nested/a.py", source("changed"))
    write(root, "nested/b.py", source("untracked"))
    write(root, "nested/noise.ignored.py", source())
    write(root, "outside.py", source())
    assert engine._similarity_changed_files(base, root / "nested") == {"a.py", "b.py"}
    assert engine._similarity_changed_files("missing-reference", root / "nested") is None


@pytest.mark.parametrize("budget", [1, 3, 10])
def test_posting_budget_bounds_repeated_hits_before_length_filter(monkeypatch, budget):
    """বাংলা: score-call শূন্য হলেও rejected/repeated posting কাজ hard-cap মানে।"""
    monkeypatch.setattr(logic, "token_shingles", lambda source: Counter({"shared": int(source)}))
    funcs = fake_functions(["100", "200", "400"])
    pairs, stats = logic.indexed_similarity_pairs(funcs, .9, max_posting_hits=budget)
    assert pairs == [] and stats["pairs_compared"] == 0
    assert stats["posting_hits"] == budget
    assert stats["budget_exhausted"] is True
    assert stats["stop_reason"] == "posting_hit_budget"
    assert stats["functions_indexed"] == 1


def test_posting_budget_exact_boundary_is_complete_without_more_work():
    funcs = fake_functions(["a b c", "a b c"])
    pairs, stats = logic.indexed_similarity_pairs(funcs, 1, max_posting_hits=1)
    assert pairs == [(0, 1, 1.0)]
    assert stats["posting_hits"] == 1
    assert stats["functions_indexed"] == 2
    assert stats["budget_exhausted"] is False
    assert stats["stop_reason"] is None


@pytest.mark.parametrize("budget", [0, -1])
def test_nonpositive_posting_budget_rejected_even_for_empty_input(budget):
    with pytest.raises(ValueError, match="budget"):
        logic.indexed_similarity_pairs([], .9, max_posting_hits=budget)


def test_pair_budget_has_its_own_stop_reason():
    funcs = fake_functions(["same repeated code tokens"] * 5)
    _, stats = logic.indexed_similarity_pairs(funcs, .9, max_pairs=1)
    assert stats["stop_reason"] == "pair_budget"
    assert stats["pairs_compared"] == 1


@pytest.mark.parametrize("changed", [None, {"0.py"}, {"2.py"}])
def test_posting_budget_is_deterministic_for_full_and_changed_join(changed):
    funcs = fake_functions(["same repeated code tokens"] * 5)
    kwargs = dict(max_pairs=100, max_posting_hits=2, changed=changed)
    first = logic.indexed_similarity_pairs(funcs, .9, **kwargs)
    assert first == logic.indexed_similarity_pairs(funcs, .9, **kwargs)
    pairs, stats = first
    assert stats["posting_hits"] == 2 and stats["stop_reason"] == "posting_hit_budget"
    assert all(changed is None or funcs[a].file in changed or funcs[b].file in changed
               for a, b, _ in pairs)


def test_report_and_cli_publish_posting_truncation_not_clean(tmp_path):
    for name in ("a.py", "b.py", "c.py"):
        write(tmp_path, name, source())
    report = engine.build_similarity_report(tmp_path, min_lines=3, max_posting_hits=1)
    assert report["scan_status"] == "PARTIAL"
    assert report["coverage"]["max_posting_hits"] == 1
    assert report["coverage"]["posting_hits"] == 1
    assert report["coverage"]["stop_reason"] == "posting_hit_budget"
    assert report["semantic_analysis"]["status"] == "NOT_COMPUTED"
    out = tmp_path / "reports"
    args = ["--scope", "similarity", "--scan-root", str(tmp_path), "--min-lines", "3",
            "--report-dir", str(out), "--similarity-max-posting-hits", "1"]
    assert engine.main(args) == 2
    assert json.loads((out / "similarity-summary.json").read_text())["coverage"]["stop_reason"] == "posting_hit_budget"
    # বাংলা: invalid config পুরোনো PARTIAL/COMPLETE report-ও reuse করে না।
    args[-1] = "0"
    assert engine.main(args) == 2
    assert not (out / "similarity-summary.json").exists()


def test_large_posting_budget_preserves_complete_bruteforce_recall():
    funcs = fake_functions(["a b c d", "a b c x", "x y z", "a b c d"])
    pairs, stats = logic.indexed_similarity_pairs(funcs, .3, max_posting_hits=1000)
    counters = [logic.token_shingles(f.normalized_source) for f in funcs]
    expected = {(a, b) for a, b in itertools.combinations(range(len(funcs)), 2)
                if logic.shingle_similarity(counters[a], counters[b]) >= .3}
    assert {(a, b) for a, b, _ in pairs} == expected
    assert stats["functions_indexed"] == len(funcs)
    assert stats["stop_reason"] is None and not stats["budget_exhausted"]


def test_default_posting_budget_has_single_engine_source_without_eager_import():
    """বাংলা: existing enforcing repo/cross-repo path-এ AST engine নতুন dependency নয়।"""
    import subprocess
    import sys
    from pathlib import Path

    code = ("import sys; from scripts.ci import detect_new_duplicates as d; "
            "a=d.parse_args([]); assert a.similarity_max_posting_hits is None; "
            "assert 'scripts.advanced_analysis.duplicate_logic_detector' not in sys.modules")
    result = subprocess.run([sys.executable, "-c", code], cwd=Path(engine.__file__).resolve().parents[2],
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("changed", [None, {"0.py"}, {"3.py"}])
@pytest.mark.parametrize("pair_budget,hit_budget", [(1, 10000), (10000, 1), (2, 3)])
def test_resumed_join_matches_unbounded_pairs_without_duplicates(changed, pair_budget, hit_budget):
    """বাংলা: dense/overlapping/changed join-এর প্রতিটি page মিলে one-pass evidence হুবহু।"""
    funcs = fake_functions(["same repeated code tokens"] * 5 + ["other distinct words here"])
    full, _ = logic.indexed_similarity_pairs(funcs, .9, changed=changed)
    state = None
    for _ in range(100):
        pairs, stats = logic.indexed_similarity_pairs(
            funcs, .9, changed=changed, max_pairs=pair_budget,
            max_posting_hits=hit_budget, resume=state,
        )
        assert stats["batch_pairs_compared"] <= pair_budget
        assert stats["batch_posting_hits"] <= hit_budget
        assert len({(a, b) for a, b, _ in pairs}) == len(pairs)
        state = stats["checkpoint"]
        if state is None:
            assert not stats["budget_exhausted"] and pairs == full
            break
    else:
        pytest.fail("resume did not make bounded forward progress")


def test_rejected_posting_resume_advances_even_with_no_scored_pairs(monkeypatch):
    monkeypatch.setattr(logic, "token_shingles", lambda text: Counter({"shared": int(text)}))
    funcs = fake_functions(["100", "200", "400"])
    state, positions = None, []
    for _ in range(200):
        pairs, stats = logic.indexed_similarity_pairs(funcs, .9, max_posting_hits=1, resume=state)
        assert pairs == [] and stats["pairs_compared"] == 0
        state = stats["checkpoint"]
        if state is None:
            assert stats["functions_indexed"] == 3
            break
        positions.append(tuple(state["cursor"]))
    else:
        pytest.fail("rejected postings restarted instead of resuming")
    assert len(set(positions)) == len(positions)


@pytest.mark.parametrize("change", ["source", "path", "threshold", "changed_scope", "checksum"])
def test_stale_or_corrupted_join_checkpoint_is_rejected(change):
    import copy

    funcs = fake_functions(["identical source tokens"] * 4)
    _, stats = logic.indexed_similarity_pairs(funcs, .9, max_pairs=1)
    state = copy.deepcopy(stats["checkpoint"])
    threshold, changed = .9, None
    if change == "source":
        funcs[0].normalized_source += " changed"
    elif change == "path":
        funcs[0].file = "elsewhere.py"
    elif change == "threshold":
        threshold = .8
    elif change == "changed_scope":
        changed = {"0.py"}
    else:
        state["seen"] = []
        state["posting_hits"] += 1
    with pytest.raises(ValueError, match="checkpoint"):
        logic.indexed_similarity_pairs(funcs, threshold, changed=changed, resume=state)


def test_resume_budgets_can_change_without_losing_pair_at_boundary():
    funcs = fake_functions(["same source tokens"] * 4)
    _, first = logic.indexed_similarity_pairs(funcs, .9, max_pairs=1)
    expected, complete = logic.indexed_similarity_pairs(funcs, .9)
    pairs, resumed = logic.indexed_similarity_pairs(funcs, .9, max_pairs=100, resume=first["checkpoint"])
    assert pairs == expected
    assert resumed["pairs_compared"] == complete["pairs_compared"]
    assert resumed["posting_hits"] == complete["posting_hits"]
    assert resumed["batches"] == 2 and resumed["checkpoint"] is None
    assert resumed["input_fingerprint"] == first["checkpoint"]["fingerprint"]


def test_inventory_reuses_auditor_and_includes_small_source_files(tmp_path):
    inventory = {}
    write(tmp_path, "tiny.ts", "let a=1;")
    write(tmp_path, "a.py", source())
    write(tmp_path, "b.py", source())
    groups = audit.scan_duplicates(tmp_path, inventory=inventory)
    assert ["a.py", "b.py"] in groups
    assert set(inventory) == {"tiny.ts", "a.py", "b.py"}
    assert all(len(digest) == 64 for digest in inventory.values())


@pytest.mark.parametrize("mutation", ["python", "typescript", "registry", "min_lines"])
def test_report_resume_rejects_changed_raw_source_or_semantic_config(tmp_path, mutation):
    for name in ("a.py", "b.py", "c.py"):
        write(tmp_path, name, source())
    write(tmp_path, "tiny.ts", "let a=1;")
    report = engine.build_similarity_report(tmp_path, min_lines=3, max_pairs=1)
    resume = report["coverage"]["checkpoint"]
    kwargs = {"min_lines": 3, "resume": resume}
    if mutation == "python":
        write(tmp_path, "a.py", source() + "# source bytes changed\n")
    elif mutation == "typescript":
        write(tmp_path, "tiny.ts", "let a=2;")
    elif mutation == "registry":
        kwargs["registry"] = {"entries": [{"id": "new-context"}]}
    else:
        kwargs["min_lines"] = 4
    with pytest.raises(ValueError, match="checkpoint"):
        engine.build_similarity_report(tmp_path, **kwargs)


def test_cli_can_resume_its_own_output_and_finish_cumulative_report(tmp_path):
    for name in ("a.py", "b.py", "c.py", "d.py"):
        write(tmp_path, name, source())
    out = tmp_path / "reports"
    args = ["--scope", "similarity", "--scan-root", str(tmp_path), "--min-lines", "3",
            "--report-dir", str(out), "--similarity-max-pairs", "1"]
    output = out / "similarity-summary.json"
    assert engine.main(args) == 2
    first = json.loads(output.read_text())
    assert first["scan_status"] == "PARTIAL" and first["coverage"]["checkpoint"]
    for _ in range(10):
        code = engine.main(args + ["--similarity-resume-from", str(output)])
        report = json.loads(output.read_text())
        assert report["semantic_analysis"]["status"] == "NOT_COMPUTED"
        assert all(not c["automatic_consolidation_allowed"] for c in report["candidates"])
        if code == 0:
            assert report["scan_status"] == "COMPLETE"
            assert report["coverage"]["checkpoint"] is None
            assert len(report["candidates"]) == 6
            break
    else:
        pytest.fail("CLI cumulative scan never finished")
    # বাংলা: completed JSON কোনো resumable checkpoint নয়; stale COMPLETE output-ও মুছে।
    assert engine.main(args + ["--similarity-resume-from", str(output)]) == 2
    assert not output.exists()


@pytest.mark.parametrize("payload", ["not-json", "[]", '{"coverage": {"checkpoint": null}}'])
def test_invalid_resume_file_never_leaves_a_stale_complete_report(tmp_path, payload):
    out = tmp_path / "reports"
    output = write(out, "similarity-summary.json", '{"scan_status":"COMPLETE"}')
    checkpoint = write(tmp_path, "checkpoint.json", payload)
    assert engine.main(["--scope", "similarity", "--scan-root", str(tmp_path), "--report-dir", str(out),
                        "--similarity-resume-from", str(checkpoint)]) == 2
    assert not output.exists()


@pytest.mark.parametrize("threshold", [.2, .5, .9])
def test_paged_random_overlap_matches_one_pass_scores_and_counters(threshold):
    rng = random.Random(1746)
    sources = [" ".join(rng.choices(list("abcdef"), k=12)) for _ in range(12)]
    sources += sources[:2]
    funcs = fake_functions(sources)
    expected, full = logic.indexed_similarity_pairs(funcs, threshold)
    state = None
    for _ in range(300):
        pairs, stats = logic.indexed_similarity_pairs(funcs, threshold, max_pairs=3, max_posting_hits=7, resume=state)
        state = stats["checkpoint"]
        if state is None:
            assert pairs == expected
            assert stats["pairs_compared"] == full["pairs_compared"]
            assert stats["posting_hits"] == full["posting_hits"]
            break
    else:
        pytest.fail("overlap pagination failed to finish")


@pytest.mark.parametrize("kind", ["cursor_type", "cursor_position", "seen", "pair", "score", "duplicate", "counter", "batches"])
def test_well_checksummed_but_malformed_checkpoint_is_rejected(kind):
    """বাংলা: checksum alone schema validation নয়; local malformed state-ও fail-closed।"""
    import copy

    funcs = fake_functions(["shared code token words"] * 4)
    _, stats = logic.indexed_similarity_pairs(funcs, .9, max_pairs=1)
    state = copy.deepcopy(stats["checkpoint"])
    state.pop("checksum")
    if kind == "cursor_type":
        state["cursor"][0] = True
    elif kind == "cursor_position":
        state["cursor"][1] = 100000
    elif kind == "seen":
        state["seen"] = [state["cursor"][0]]
    elif kind == "pair":
        state["pairs"][0][0] = state["pairs"][0][1]
    elif kind == "score":
        state["pairs"][0][2] = 10 ** 400
    elif kind == "duplicate":
        state["pairs"].append(state["pairs"][0])
    elif kind == "counter":
        state["pairs_compared"] = 0
    else:
        state["batches"] = 0
    state["checksum"] = logic._similarity_state_digest(state)
    with pytest.raises(ValueError, match="checkpoint"):
        logic.indexed_similarity_pairs(funcs, .9, resume=state)


def test_checkpoint_contains_only_pair_indices_and_hashes_not_source_text():
    funcs = fake_functions(["sensitive_fixture_literal repeated tokens"] * 4)
    _, stats = logic.indexed_similarity_pairs(funcs, .9, max_pairs=1)
    assert "sensitive_fixture_literal" not in json.dumps(stats["checkpoint"])


@pytest.mark.parametrize("declaration", [
    "def compute(value, /):", "def compute(*, value):", "def compute(item):",
    "def renamed(value):", "def compute(value=1):", "def compute(value: int):",
    "def compute(value) -> int:", "async def compute(value):", "@guard\ndef compute(value):",
    "def compute(value, *items):", "def compute(value, **options):",
])
def test_interface_fingerprint_preserves_declaration_boundaries(tmp_path, declaration):
    first = write(tmp_path, "a.py", "def compute(value):\n    return value + 1\n")
    other = write(tmp_path, "b.py", declaration + "\n    return value + 1\n")
    a = logic.extract_functions_from_file(str(first))[0][0]
    b = logic.extract_functions_from_file(str(other))[0][0]
    assert a.interface_hash != b.interface_hash


def test_interface_digest_ignores_body_docstring_and_layout_but_not_method_context(tmp_path):
    a = write(tmp_path, "a.py", 'def compute(value="sensitive_fixture"):\n    "doc"\n    return value + "a"\n')
    b = write(tmp_path, "b.py", 'def compute( value = "sensitive_fixture" ):\n    return lookup(value)\n')
    c = write(tmp_path, "c.py", 'class C:\n    def compute(value="sensitive_fixture"):\n        return value\n')
    funcs = [logic.extract_functions_from_file(str(p))[0][0] for p in (a,b,c)]
    assert funcs[0].interface_hash == funcs[1].interface_hash != funcs[2].interface_hash
    assert len(funcs[0].interface_hash) == 64
    assert "sensitive_fixture" not in funcs[0].interface_hash


def test_interface_candidates_find_divergent_bodies_without_claiming_semantics(tmp_path):
    write(tmp_path, "a.py", "def compute(value):\n    return value + 1\n")
    write(tmp_path, "b.py", "def compute(value):\n    raise RuntimeError('different behavior')\n")
    body = engine.build_similarity_report(tmp_path, min_lines=1, threshold=1)
    assert body["candidates"] == []
    report = engine.build_similarity_report(tmp_path, min_lines=1, threshold=1, basis="interface")
    assert report["scan_status"] == "COMPLETE" and len(report["candidates"]) == 1
    pair = report["candidates"][0]
    assert pair["dimensions"]["python_declared_interface_equal"] is True
    assert pair["dimensions"]["ordered_shingle_weighted_jaccard"] is None
    assert pair["dimensions"]["semantic"] is None and pair["dimensions"]["behavior"] is None
    assert not pair["structural_fingerprint_equal"] and pair["action"] == "review_only"
    assert not pair["automatic_consolidation_allowed"]
    assert "same_declaration_not_runtime_compatibility" in pair["review_reasons"]
    assert report["parameters"]["basis"] == "interface"
    assert report["semantic_analysis"]["status"] == "NOT_COMPUTED"


@pytest.mark.parametrize("changed", [None, {"b.py"}])
def test_interface_mode_resumes_with_existing_join_and_counts_missing_signatures(tmp_path, changed):
    funcs = []
    for i, name in enumerate(("a.py", "b.py", "c.py", "d.py")):
        path = write(tmp_path, name, f"def compute(value):\n    return {i}\n")
        func = logic.extract_functions_from_file(str(path))[0][0]
        func.file = name
        funcs.append(func)
    funcs.append(fake_functions(["missing signature"])[0])
    expected, full = logic.indexed_similarity_pairs(funcs, .9, basis="interface", changed=changed)
    assert len(expected) == (6 if changed is None else 3)
    state = None
    for _ in range(20):
        pairs, stats = logic.indexed_similarity_pairs(funcs, .9, basis="interface", changed=changed,
                                                     max_pairs=1, max_posting_hits=1, resume=state)
        assert stats["interface_functions_missing"] == 1
        state = stats["checkpoint"]
        if state is None:
            assert pairs == expected and stats["posting_hits"] == full["posting_hits"]
            assert stats["pairs_compared"] == full["pairs_compared"]
            break
    else:
        pytest.fail("interface resume failed to finish")


def test_interface_mode_switch_invalidates_checkpoint_and_rejects_unknown_basis(tmp_path):
    funcs = []
    for name in ("a.py", "b.py", "c.py"):
        p = write(tmp_path, name, source())
        funcs.extend(logic.extract_functions_from_file(str(p))[0])
    _, stats = logic.indexed_similarity_pairs(funcs, .9, max_pairs=1, basis="interface")
    with pytest.raises(ValueError, match="checkpoint"):
        logic.indexed_similarity_pairs(funcs, .9, resume=stats["checkpoint"])
    with pytest.raises(ValueError):
        engine.build_similarity_report(tmp_path, basis="semantic")


def test_cli_interface_mode_resumes_and_body_remains_default(tmp_path):
    assert engine.parse_args([]).similarity_basis == "body"
    for i, name in enumerate(("a.py", "b.py", "c.py")):
        write(tmp_path, name, f"def compute(value):\n    return {i}\n")
    out = tmp_path / "reports"
    args = ["--scope", "similarity", "--scan-root", str(tmp_path), "--min-lines", "1",
            "--report-dir", str(out), "--similarity-basis", "interface", "--similarity-max-pairs", "1"]
    output = out / "similarity-summary.json"
    assert engine.main(args) == 2
    for _ in range(5):
        code = engine.main(args + ["--similarity-resume-from", str(output)])
        if code == 0:
            report = json.loads(output.read_text())
            assert len(report["candidates"]) == 3
            assert report["coverage"]["algorithm"] == "exact-declared-interface-prefix-join"
            break
    else:
        pytest.fail("interface CLI never finished")


def test_interface_decorator_order_and_parameter_order_are_not_normalized_away(tmp_path):
    declarations = ["@outer\n@inner\ndef compute(a, b):", "@inner\n@outer\ndef compute(a, b):",
                    "@outer\n@inner\ndef compute(b, a):"]
    hashes = []
    for i, declaration in enumerate(declarations):
        p = write(tmp_path, f"{i}.py", declaration + "\n    return 0\n")
        hashes.append(logic.extract_functions_from_file(str(p))[0][0].interface_hash)
    assert len(set(hashes)) == 3


def test_interface_missing_metadata_is_not_an_empty_signature_match():
    pairs, stats = logic.indexed_similarity_pairs(fake_functions(["same"] * 4), .1, basis="interface")
    assert pairs == [] and stats["interface_functions_missing"] == 4
    assert stats["pairs_compared"] == stats["posting_hits"] == 0
    assert not stats["budget_exhausted"]


def test_interface_hash_is_pinned_even_when_body_identity_is_unchanged(tmp_path):
    funcs = []
    for i in range(3):
        p = write(tmp_path, f"{i}.py", source())
        funcs.extend(logic.extract_functions_from_file(str(p))[0])
    _, stats = logic.indexed_similarity_pairs(funcs, .9, basis="interface", max_pairs=1)
    funcs[0].interface_hash = "f" * 64
    with pytest.raises(ValueError, match="checkpoint"):
        logic.indexed_similarity_pairs(funcs, .9, basis="interface", resume=stats["checkpoint"])


def test_cli_mode_mismatch_invalidates_stale_output(tmp_path):
    for i in range(3):
        write(tmp_path, f"{i}.py", source())
    args = ["--scope", "similarity", "--scan-root", str(tmp_path), "--min-lines", "1",
            "--report-dir", str(tmp_path / "reports"), "--similarity-max-pairs", "1"]
    output = tmp_path / "reports/similarity-summary.json"
    assert engine.main(args + ["--similarity-basis", "interface"]) == 2
    assert engine.main(args + ["--similarity-resume-from", str(output)]) == 2
    assert not output.exists()
