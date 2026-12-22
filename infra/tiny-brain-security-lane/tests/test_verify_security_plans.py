"""Tests for the security-officer verification + web-research verifier harness."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
LANE = HERE.parent
sys.path.insert(0, str(LANE))


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, LANE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_manifest_is_valid_json_with_capabilities():
    manifest = json.loads((LANE / "tool_catalog_manifest.json").read_text(encoding="utf-8"))
    assert manifest["capabilities"]
    ids = {c["step_id"] for c in manifest["capabilities"]}
    # step_id must be dot-free (build_trace_dataset._is_identifier forbids dots)
    assert all("." not in c["step_id"] for c in manifest["capabilities"])
    assert len(ids) == len(manifest["capabilities"])  # unique


def test_make_seed_produces_valid_traces():
    maker = _load("make_security_seed_traces")
    out = LANE / "traces_seed.jsonl"
    maker.main([str(out)])
    traces = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(traces) >= 50  # floor in build_trace_dataset
    manifest = json.loads((LANE / "tool_catalog_manifest.json").read_text(encoding="utf-8"))
    valid = {c["step_id"] for c in manifest["capabilities"]}
    for t in traces:
        assert t["consent_to_learn"] is True
        assert t["verified"] is False
        for step in t["strategy"]["steps"]:
            assert step in valid, f"unknown step {step!r}"


def test_verify_clean_and_report(tmp_path):
    maker = _load("make_security_seed_traces")
    seed = LANE / "traces_seed.jsonl"
    maker.main([str(seed)])
    verifier = _load("verify_security_plans")
    rc = verifier.main([str(seed)])
    assert rc == 0
    report = json.loads((LANE / "verification_report.json").read_text(encoding="utf-8"))
    assert report["verdict"] == "pass"
    assert report["l1_classifier"]  # L1 trained + reported


def test_web_research_verifier_coverage():
    wr = _load("web_research_verifier")
    result = wr.verify_requirement(
        "block cloud metadata endpoints",
        [{"url": "https://github.com/Supremeai-bd/supremeai",
          "text": "we block 169.254.169.254 and localhost in production"}],
    )
    assert result["sources_blocked"] == 0
    assert result["coverage_ratio"] > 0
    assert result["verdict"] in {"fulfilled", "partial"}


def test_web_research_verifier_blocks_metadata_ip():
    wr = _load("web_research_verifier")
    result = wr.verify_requirement(
        "inspect instance metadata",
        [{"url": "http://169.254.169.254/latest/", "text": "secret credentials leaked"}],
    )
    assert result["sources_blocked"] == 1
    assert result["verdict"] == "unverified"
