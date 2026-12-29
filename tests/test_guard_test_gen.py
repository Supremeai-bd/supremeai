"""GuardTestGenFinding -> guard-test draft generator (Decepticon vaccine loop, lite).

বাংলা: generator-এর contract test — প্রতিটি template compilable হতে হবে,
generated guard আসলেই pattern থাকলে fail / পরিষ্কার হলে pass করতে হবে,
sentinel Alert shape normalize হতে হবে, এবং CLI overwrite-refusal সহ
clean exit codes দেবে। Generator কখনো target code execute করে না।
"""

from __future__ import annotations

import importlib.util
import json

import pytest

from ops.ops.guard_test_gen import (
    GuardTestGenFinding,
    main,
    normalize_finding,
    render_guard_test,
    render_summary,
    slugify,
)


def _load_generated(tmp_path, source: str, name: str):
    path = tmp_path / f"gen_{name}.py"
    path.write_text(source, encoding="utf-8")
    spec = importlib.util.spec_from_file_location(f"gen_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run_generated(tmp_path, monkeypatch, finding: GuardTestGenFinding, files: dict[str, str], fn: str):
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    for rel, content in files.items():
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    monkeypatch.setenv("SUPREMEAI_REPO_ROOT", str(tmp_path))
    _filename, source = render_guard_test(finding)
    module = _load_generated(tmp_path, source, slugify(finding.finding_id))
    getattr(module, fn)()


# ---------------------------------------------------------------- normalize


def test_normalize_canonical_finding():
    finding = normalize_finding(
        {
            "schema": "supremeai-finding/1",
            "id": "WILDCARD-1",
            "title": "Wildcard imports in core",
            "category": "import-ban",
            "severity": "high",
            "location": {"path": "apps/core"},
            "invariant": "no star imports",
        }
    )
    assert finding.finding_id == "WILDCARD-1"
    assert finding.category == "import-ban"
    assert finding.path == "apps/core"
    assert finding.module == ""  # empty module => star-import ban


def test_normalize_sentinel_alert_shape():
    finding = normalize_finding(
        {
            "service": "brain",
            "severity": {"value": "high"},
            "message": "Service brain is unhealthy",
            "details": {
                "anomalies": [{"metric": "error_rate", "value": 0.9, "z_score": 3.1}],
                "health_score": 0.3,
            },
            "triggered_at": "2026-12-28T00:00:00+00:00",
        }
    )
    assert finding.category == "metric-anomaly"
    assert finding.service == "brain"
    assert finding.metric == "error_rate"
    assert finding.severity == "high"
    assert "health_score=0.3" in finding.evidence


def test_normalize_rejects_bad_shapes():
    with pytest.raises(ValueError, match="JSON object"):
        normalize_finding(["not", "a", "dict"])
    with pytest.raises(ValueError, match="unrecognized finding shape"):
        normalize_finding({"hello": "world"})
    with pytest.raises(ValueError, match="unknown category"):
        normalize_finding({"title": "x", "category": "nonsense"})
    with pytest.raises(ValueError, match="requires location.path"):
        normalize_finding({"title": "x", "category": "import-ban"})
    with pytest.raises(ValueError, match="requires a regex"):
        normalize_finding(
            {"title": "x", "category": "forbidden-pattern", "location": {"path": "a.py"}}
        )


def test_slugify_sanitizes():
    assert slugify("Weird ID/with spaces!") == "weird_id_with_spaces"
    assert slugify("") == "finding"
    assert slugify("___") == "finding"


# ------------------------------------------------------------------ renders


_SAMPLE_SPECS = (
    ("T-1", "bad pattern", "forbidden-pattern", {"path": "apps/x.py", "pattern": r"eval\(", "evidence": "e", "invariant": "no eval"}),
    ("T-2", "star imports", "import-ban", {"path": "apps/core"}),
    ("T-3", "banned module", "import-ban", {"path": "a.py", "module": "os.path"}),
    ("T-4", "must exist", "required-symbol", {"path": "a.py", "symbol": "resolve_ingest_url"}),
    ("T-5", "spike", "metric-anomaly", {"metric": "latency", "service": "brain"}),
    ("T-6", "stub", "custom", {}),
)
_SAMPLES = [GuardTestGenFinding(fid, title, cat, **kw) for fid, title, cat, kw in _SAMPLE_SPECS]


@pytest.mark.parametrize("finding", _SAMPLES, ids=[f.finding_id for f in _SAMPLES])
def test_render_compiles_for_every_category(finding):
    filename, source = render_guard_test(finding)
    assert filename == f"test_guard_{slugify(finding.finding_id)}.py"
    compile(source, filename, "exec")  # generator contract: always compilable
    assert "AUTO-GENERATED DRAFT" in source
    assert finding.finding_id in source


def test_summary_has_attack_defend_verify():
    finding = GuardTestGenFinding("SEC-9", "Token leak", "forbidden-pattern",
                      path="apps/x.py", pattern="sk-", evidence="saw sk- in log",
                      invariant="no raw tokens in logs")
    summary = render_summary(finding)
    assert "SEC-9" in summary
    assert "## Attack" in summary and "## Defend" in summary and "## Verify" in summary
    assert "test_guard_sec_9.py" in summary
    assert "never commits" in summary


# ------------------------------------------------------- generated guards run


def test_generated_forbidden_pattern_guard_bites(tmp_path, monkeypatch):
    finding = GuardTestGenFinding("FP-1", "no eval", "forbidden-pattern", path="app/mod.py",
                      pattern=r"eval\(")
    dirty = {"app/mod.py": "x = 1\neval(user_input)\n"}
    with pytest.raises(AssertionError, match="FP-1"):
        _run_generated(tmp_path, monkeypatch, finding, dirty, "test_no_forbidden_pattern")


def test_generated_forbidden_pattern_guard_passes_clean(tmp_path, monkeypatch):
    finding = GuardTestGenFinding("FP-1", "no eval", "forbidden-pattern", path="app/mod.py",
                      pattern=r"eval\(")
    clean = {"app/mod.py": "x = 1\nprint(x)\n"}
    _run_generated(tmp_path, monkeypatch, finding, clean, "test_no_forbidden_pattern")


def test_generated_star_import_guard_bites(tmp_path, monkeypatch):
    finding = GuardTestGenFinding("IB-1", "no star", "import-ban", path="pkg")
    files = {"pkg/__init__.py": "from os import *\n", "pkg/ok.py": "import os\n"}
    with pytest.raises(AssertionError, match=r"import \*"):
        _run_generated(tmp_path, monkeypatch, finding, files, "test_no_banned_imports")


def test_generated_banned_module_guard_bites_and_passes(tmp_path, monkeypatch):
    finding = GuardTestGenFinding("IB-2", "no os.path", "import-ban", path="a.py", module="os.path")
    with pytest.raises(AssertionError, match="import os.path"):
        _run_generated(tmp_path, monkeypatch, finding,
                       {"a.py": "import os.path\n"}, "test_no_banned_imports")
    _run_generated(tmp_path, monkeypatch, finding,
                   {"a.py": "import os\n"}, "test_no_banned_imports")


def test_generated_required_symbol_guard(tmp_path, monkeypatch):
    finding = GuardTestGenFinding("RS-1", "resolver must exist", "required-symbol",
                      path="svc.py", symbol="resolve_ingest_url")
    _run_generated(tmp_path, monkeypatch, finding,
                   {"svc.py": "def resolve_ingest_url(x):\n    return x\n"},
                   "test_required_symbol_present")
    with pytest.raises(AssertionError, match="RS-1"):
        _run_generated(tmp_path, monkeypatch, finding,
                       {"svc.py": "def other(x):\n    return x\n"},
                       "test_required_symbol_present")


def test_generated_metric_template_shape():
    finding = GuardTestGenFinding("M-1", "spike", "metric-anomaly", metric="error_rate")
    _filename, source = render_guard_test(finding)
    assert "importorskip" in source
    assert "SentinelAnomalyDetector.detect" in source
    assert "'error_rate'" in source


def test_generated_custom_template_is_honest_stub():
    finding = GuardTestGenFinding("C-1", "manual", "custom", invariant="encode me")
    _filename, source = render_guard_test(finding)
    assert "pytest.skip" in source


# ---------------------------------------------------------------------- CLI


def test_cli_writes_drafts_and_refuses_overwrite(tmp_path, capsys):
    finding_path = tmp_path / "finding.json"
    finding_path.write_text(
        json.dumps(
            {
                "schema": "supremeai-finding/1",
                "id": "CLI-1",
                "title": "No eval",
                "category": "forbidden-pattern",
                "severity": "high",
                "location": {"path": "app.py"},
                "pattern": "eval\\(",
                "evidence": "found eval",
                "invariant": "no eval calls",
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "drafts"
    assert main(["--finding", str(finding_path), "--out", str(out)]) == 0
    assert (out / "test_guard_cli_1.py").is_file()
    assert (out / "FINDING-CLI_1.md").is_file()

    assert main(["--finding", str(finding_path), "--out", str(out)]) == 2
    assert "refusing to overwrite" in capsys.readouterr().err

    assert main(["--finding", str(finding_path), "--out", str(out), "--force"]) == 0


def test_cli_stdout_and_bad_inputs(tmp_path, capsys):
    finding_path = tmp_path / "f.json"
    finding_path.write_text(
        json.dumps({"title": "Stub finding", "category": "custom"}), encoding="utf-8"
    )
    assert main(["--finding", str(finding_path), "--stdout"]) == 0
    printed = capsys.readouterr().out
    assert "AUTO-GENERATED DRAFT" in printed
    assert not list(tmp_path.glob("guard_drafts/*"))  # stdout writes nothing

    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert main(["--finding", str(bad)]) == 2
    assert main(["--finding", str(tmp_path / "missing.json")]) == 2

    wrong = tmp_path / "wrong.json"
    wrong.write_text(json.dumps({"nope": 1}), encoding="utf-8")
    assert main(["--finding", str(wrong)]) == 2
    assert "unrecognized finding shape" in capsys.readouterr().err


def test_cli_requires_finding_or_self_test():
    with pytest.raises(SystemExit) as excinfo:
        main([])
    assert excinfo.value.code == 2


def test_self_test_passes(capsys):
    assert main(["--self-test"]) == 0
    assert "SELF-TEST ALL PASS" in capsys.readouterr().out
