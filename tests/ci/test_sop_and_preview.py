"""sop_checklist (structure/probe registry) + artifact_preview (capped previews)."""

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


sop = _load("sop_under_test", "ops/ci/sop_checklist.py")
preview = _load("artifact_preview_under_test", "ops/ci/artifact_preview.py")


# ── artifact_preview ────────────────────────────────────────────────────────

def test_preview_json_markdown_mermaid(tmp_path):
    (tmp_path / "a.json").write_text(json.dumps({"k": [1, 2, 3], "name": "x"}), encoding="utf-8")
    (tmp_path / "b.md").write_text("# Title\n\nbody\n## Sub\nmore\n", encoding="utf-8")
    (tmp_path / "c.mmd").write_text("graph TD\n A[Node1] --> B[Node2]\n", encoding="utf-8")
    report = preview.build_preview(tmp_path, [tmp_path / n for n in ("a.json", "b.md", "c.mmd")])
    by_path = {p["path"]: p for p in report["artifacts"]}
    assert by_path["a.json"]["summary"]["type"] == "object"
    assert by_path["a.json"]["summary"]["keys"] == ["k", "name"]
    assert by_path["b.md"]["summary"]["headings"] == ["# Title", "## Sub"]
    assert by_path["b.md"]["summary"]["lines"] == 5
    assert by_path["c.mmd"]["summary"]["node_labels"] == ["Node1", "Node2"]
    assert report["summary"] == {"total": 3, "ok": 3, "skipped": 0}


def test_preview_missing_and_large(tmp_path):
    (tmp_path / "big.json").write_text("x" * (2 * 1024 * 1024 + 1), encoding="utf-8")
    report = preview.build_preview(
        tmp_path, [tmp_path / "big.json", tmp_path / "nope.json"])
    statuses = {p["path"]: p["status"] for p in report["artifacts"]}
    assert statuses == {"big.json": "skipped-large", "nope.json": "missing"}


def test_preview_invalid_json_reported(tmp_path):
    (tmp_path / "bad.json").write_text("{not json", encoding="utf-8")
    entry = preview.preview_file(tmp_path / "bad.json", tmp_path)
    assert entry["status"] == "invalid-json"


# ── sop_checklist ───────────────────────────────────────────────────────────

def test_sop_probe_registry_shape():
    ids = [p[0] for p in sop.PROBES]
    assert ids == ["agent-catalog-fresh", "surface-manifest", "cli-registry",
                   "triage-gate-demo", "guardian-json-purity", "labs-json-contract"]
    for _id, title, probe in sop.PROBES:
        assert title and callable(probe)


def test_run_sop_never_raises_on_empty_root(tmp_path):
    # কোনো tool script ছাড়া root-এও runner exception তুলবে না;
    # প্রতিটি ভাঙা probe fail হিসেবে রিপোর্ট হবে।
    report = sop.run_sop(tmp_path)
    assert report["summary"]["total"] == 6
    assert report["summary"]["fail"] == 6
    assert all(s["status"] == "fail" and s["evidence"] for s in report["steps"])
    md = sop.render_markdown(report)
    assert "0/6 pass" in md


def test_sop_main_json_stdout(tmp_path, capsys):
    assert sop.main(["--root", str(tmp_path), "--json"]) == 0
    parsed = json.loads(capsys.readouterr().out)
    assert [s["id"] for s in parsed["steps"]][:1] == ["agent-catalog-fresh"]
