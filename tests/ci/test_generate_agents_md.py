"""Tests for ops/ci/generate_agents_md.py (SSOT -> AGENTS.md renderer + compact pointers)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import yaml

_SPEC = importlib.util.spec_from_file_location(
    "generate_agents_md_under_test", Path("ops/ci/generate_agents_md.py")
)
gen = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = gen
_SPEC.loader.exec_module(gen)

MINIMAL_RULES = {
    "constitution": {
        "name": "Test Constitution",
        "rules_version": "9.9",
        "philosophy_quote": "quote",
        "philosophy_line": "line",
        "operator_creed": ["never guess", "fail closed"],
    },
    "bootstrap": [],
    "gates": {"tier1": {"title": "Tier 1", "blocks_when": "bad syntax", "wired": True, "workflow": "ci.yml"}},
    "hard_rules": {"rule_1": "be safe", "rule_2": "stay atomic"},
    "freedoms": ["refactor freely"],
}


def test_render_is_deterministic_and_has_generated_header():
    a = gen.render(MINIMAL_RULES)
    b = gen.render(MINIMAL_RULES)
    assert a == b
    assert a.startswith("<!-- GENERATED FILE — DO NOT EDIT BY HAND -->")
    assert "rules_version: `9.9`" in a
    assert "be safe" in a and "never guess" in a


def test_render_covers_hard_rules_and_freedoms():
    text = gen.render(MINIMAL_RULES)
    assert "be safe" in text and "stay atomic" in text
    assert "refactor freely" in text
    assert ".github/constitution/rules.yml" in text


def test_hard_rules_heading_count_tracks_registry():
    """# বাংলা মন্তব্য: হেডিং-এর সংখ্যা আগে "৩টা" hardcoded ছিল অথচ নিয়ম ২০+ — এখন registry-র len থেকে, বাংলা অঙ্কে"""
    text = gen.render(MINIMAL_RULES)
    assert "## একমাত্র কঠিন নিয়ম (মোট ২টা," in text
    many = dict(MINIMAL_RULES, hard_rules={f"r{i}": f"rule {i}" for i in range(12)})
    assert "## একমাত্র কঠিন নিয়ম (মোট ১২টা," in gen.render(many)

def test_committee_rules_render_and_current_ssot_passes_check():
    """# বাংলা মন্তব্য: রুট AGENTS.md ক্যানোনিকাল LF বাইটে অভিন্ন এবং core/vscode পয়েন্টার ১ KB-এর নিচে থাকবে"""
    rules = yaml.safe_load(gen.RULES_PATH.read_text(encoding="utf-8"))
    rendered = gen.render(rules)
    committed_bytes = gen.AGENTS_PATH.read_bytes()
    assert committed_bytes == rendered.encode("utf-8"), (
        "AGENTS.md is drifted or has CRLF noise — run: python3 ops/ci/generate_agents_md.py"
    )
    for ptr in gen.POINTER_PATHS:
        depth = len(ptr.parent.relative_to(gen.REPO_ROOT).parts)
        expected_ptr = gen.render_pointer(ptr.parent.name, depth=depth).encode("utf-8")
        assert ptr.read_bytes() == expected_ptr
        assert len(expected_ptr) < 1024


def test_check_mode_exit_code(monkeypatch, tmp_path):
    rules = yaml.safe_load(gen.RULES_PATH.read_text(encoding="utf-8"))
    clean = tmp_path / "AGENTS.md"
    with open(clean, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(gen.render(rules))
    monkeypatch.setattr(sys, "argv", ["generate_agents_md.py", "--check", "--out", str(clean)])
    assert gen.main() == 0
    with open(clean, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(gen.render(rules) + "\n<!-- drift -->")
    assert gen.main() == 1


def test_gate_status_renders_honest_enforcement_column():
    """বাংলা (#1580 rules-reorg): status → Enforcement কলাম; শুধু `enforced` হলেই "CI (...)"।"""
    rules = dict(MINIMAL_RULES)
    rules["gates"] = {
        "a": {"title": "A", "blocks_when": "x", "status": "enforced", "wired": True,
              "workflow": "unified-pipeline.yml", "job": "guardian-preflight"},
        "b": {"title": "B", "blocks_when": "x", "status": "superseded", "wired": False,
              "workflow": "unified-pipeline.yml", "superseded_by": "Rank-1 queue"},
        "c": {"title": "C", "blocks_when": "x", "status": "public_only", "wired": False,
              "workflow": "pr-claim-gate.yml", "repo": "Supremeai-bd/supremeai-public"},
        "d": {"title": "D", "blocks_when": "x", "status": "planned", "wired": False,
              "workflow": "unified-pipeline.yml", "planned": "later"},
        "e": {"title": "E", "blocks_when": "x", "status": "advisory", "wired": False,
              "workflow": "unified-pipeline.yml", "job": "guardian-preflight"},
    }
    text = gen.render(rules)
    assert "| A | x | CI (unified-pipeline.yml → guardian-preflight) |" in text
    assert "| B | x | Superseded → Rank-1 queue |" in text
    assert "| C | x | শুধু public repo (Supremeai-bd/supremeai-public: pr-claim-gate.yml) |" in text
    assert "| D | x | Planned — later |" in text
    assert "| E | x | Advisory — warning only (unified-pipeline.yml → guardian-preflight) |" in text
    assert text.count("| CI (") == 1
