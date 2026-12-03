"""বাংলা মন্তব্য: #1495 — exact ./ prefix বাদ যাবে, dot-directory identity নয়।"""
from __future__ import annotations

import ast
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.agents.scope_gate import _restricted_internal_files, evaluate_claim
from scripts.ci import ai_pr_evaluator, architecture_gap_guardian, bandit_sast_guard


def _load_gates():
    spec = importlib.util.spec_from_file_location(
        "dot_path_constitution_gates", ROOT / ".github/scripts/constitution/gates.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("prefix", ["", "./"])
def test_constitution_files_remain_restricted(prefix):
    path = ".github/scripts/constitution/template_gate.py"
    assert _restricted_internal_files([prefix + path, "scripts/ci/foo.py"]) == [
        path, "scripts/ci/foo.py"
    ]
    decision = evaluate_claim("customer_facing", "combined_ecosystem", [prefix + path])
    assert decision["allowed"]
    assert decision["marker"] == "combined_ecosystem:internal-touch-restricted"
    assert decision["restricted_internal_files"] == [path]


def test_claim_boundary_and_deduplication_still_hold():
    assert not evaluate_claim("customer_facing", "supremeai_internal")["allowed"]
    path = ".github/scripts/constitution/template_gate.py"
    assert _restricted_internal_files([path, "./" + path, "src/chat.ts"]) == [path]


@pytest.mark.parametrize("path", [".github/workflows/ci.yml", ".env.example"])
@pytest.mark.parametrize("prefix", ["", "./"])
def test_constitution_matcher_preserves_dot_identity(path, prefix):
    gates = _load_gates()
    assert gates.path_matches(prefix + path, path)
    assert gates.path_matches(path, "./" + path)
    # বাংলা মন্তব্য: সাধারণ github/ বা env.example কখনো hidden path-এর alias নয়।
    assert not gates.path_matches(path[1:], path)
    assert not gates.path_matches(path, path[1:])


@pytest.mark.parametrize("prefix", ["", "./"])
def test_evaluator_alignment_returns_real_dot_paths(prefix):
    path = ".github/workflows/ci.yml"
    body = "### Touching Files\n- `" + prefix + path + "`\n- " + prefix + ".env.example\n"
    assert ai_pr_evaluator._extract_touching_files(body) == {path, ".env.example"}
    signals = ai_pr_evaluator._diff_value_signals(
        [{"path": prefix + path, "patch": "+security gate", "additions": 1}],
        [{"number": 1495, "body": body}],
    )
    assert signals["file_alignment"]
    assert path in signals["changed_files"]


def test_bandit_classification_receives_real_dot_paths(monkeypatch):
    path = ".github/scripts/check.py"
    seen = []
    original = bandit_sast_guard.in_scan_targets

    def classify(value):
        seen.append(value)
        return original(value)

    monkeypatch.setattr(bandit_sast_guard, "in_scan_targets", classify)
    aggregates, raw, skipped = bandit_sast_guard.aggregate({"results": [
        {"filename": "./" + path, "test_id": "B101"},
        {"filename": path, "test_id": "B101"},
    ]})
    assert seen == [path, path]
    # বাংলা মন্তব্য: বর্তমান scanner scope-এ .github নেই; scope বাড়ানো এই fix নয়।
    assert aggregates == {}
    assert (raw, skipped) == (2, 2)


@pytest.mark.parametrize("uri", [".github/workflows/ci.yml", "./.github/workflows/ci.yml"])
def test_sarif_hidden_file_finding_blocks_cli(tmp_path, uri):
    path = ".github/workflows/ci.yml"
    sarif = tmp_path / "codeql.sarif"
    changed = tmp_path / "changed.txt"
    output = tmp_path / "report.json"
    changed.write_text(path + "\n", encoding="utf-8")
    sarif.write_text(json.dumps({
        "version": "2.1.0",
        "runs": [{
            "tool": {"driver": {"name": "CodeQL", "rules": [{
                "id": "py/unsafe", "properties": {"security-severity": "9.0"}
            }]}},
            "results": [{"ruleId": "py/unsafe", "ruleIndex": 0, "locations": [{
                "physicalLocation": {"artifactLocation": {"uri": uri}, "region": {"startLine": 1}}
            }]}],
        }],
    }), encoding="utf-8")
    proc = subprocess.run([
        sys.executable, str(ROOT / "scripts/ci/security_gate.py"),
        "--sarif", str(sarif), "--changed-files-file", str(changed), "--output", str(output),
    ], capture_output=True, text=True, check=False)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["status"] == "fail"
    assert len(report["blocking_findings"]) == 1
    assert report["errors"] == []


def test_architecture_dispatch_retains_real_module_identity(monkeypatch, tmp_path):
    seen = []

    def resolve(token, modules):
        seen.append(token)
        return None

    monkeypatch.setattr(architecture_gap_guardian, "resolve_module", resolve)
    architecture_gap_guardian._module_from_path_token("./.github/tool.py", {})
    assert seen == [".github.tool"]
    workflow = tmp_path / ".github/workflows/ci.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text("run: python ./.github/scripts/check.py\n", encoding="utf-8")
    seen.clear()
    monkeypatch.setattr(architecture_gap_guardian, "_module_from_path_token", lambda t, m: seen.append(t))
    architecture_gap_guardian.extract_dispatcher_edges(tmp_path, {})
    assert ".github/scripts/check.py" in seen


@pytest.mark.parametrize("prefix", ["./", "../", "../../../"])
def test_graph_parent_relative_script_hints_preserve_reachability(prefix):
    # বাংলা মন্তব্য: service cwd graph hints অক্ষত; runtime success দাবি নয়।
    modules = {"scripts.ci.target": Path("scripts/ci/target.py")}
    assert architecture_gap_guardian._module_from_path_token(
        prefix + "scripts/ci/target.py", modules
    ) == "scripts.ci.target"


@pytest.mark.parametrize("relative", [
    "scripts/agents/scope_gate.py",
    "scripts/ci/ai_pr_evaluator.py",
    "scripts/ci/security_gate.py",
    "scripts/ci/sprawl_guard.py",
    "scripts/ci/audit_suite.py",
    "scripts/ci/architecture_gap_guardian.py",
    "scripts/ci/bandit_sast_guard.py",
    ".github/scripts/constitution/gates.py",
])
def test_path_consumers_do_not_use_character_set_prefix_removal(relative):
    # বাংলা মন্তব্য: comments/docstrings নয়, executable AST call-ই regression।
    tree = ast.parse((ROOT / relative).read_text(encoding="utf-8"))
    bad = [node.lineno for node in ast.walk(tree)
           if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
           and node.func.attr == "lstrip" and node.args
           and isinstance(node.args[0], ast.Constant) and node.args[0].value == "./"]
    assert bad == [], (relative, bad)
