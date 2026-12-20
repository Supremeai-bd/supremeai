"""The golden evaluator remains discoverable and scanned after relocation."""
import json
from pathlib import Path

from scripts.ci.architecture_gap_guardian import (
    Edge,
    _PY_PATH_TOKEN_RE,
    discover_modules,
    extract_dispatcher_edges,
)
from scripts.ci.bandit_sast_guard import in_scan_targets

ROOT = Path(__file__).resolve().parents[2]
NEW = 'ops/tooling/evals/golden/run_eval.py'
OLD = 'evals/golden/run_eval.py'


def test_moved_evaluator_is_a_live_workflow_entrypoint():
    workflow = (ROOT / '.github/workflows/_nightly-registries.yml').read_text(encoding='utf8')
    assert (ROOT / NEW).is_file()
    assert not (ROOT / OLD).exists()
    assert NEW in workflow
    assert NEW in _PY_PATH_TOKEN_RE.findall(workflow)
    assert 'GOLDEN_EVAL_VERDICT=NOT_MEASURED' in (ROOT / NEW).read_text(encoding='utf8')


def test_python_module_workflow_invocation_is_a_live_dispatch_edge():
    modules = discover_modules(ROOT)
    edges = extract_dispatcher_edges(ROOT, modules)
    assert Edge(
        src="@.github/workflows/ci-pr.yml",
        dst="scripts.ci.pr_auto_merge_freshness",
        kind="dispatch",
    ) in edges


def test_moved_evaluator_and_data_are_covered():
    assert in_scan_targets(NEW)
    assert (ROOT / 'ops/tooling/evals/golden/fixtures.json').is_file()
    assert (ROOT / 'ops/tooling/evals/golden/suite.json').is_file()
    baseline = json.loads((ROOT / 'scripts/ci/bandit_sast_baseline.json').read_text())
    assert OLD not in baseline['findings']
    assert baseline['findings'][NEW] == {'B105': 1, 'B310': 2}
    assert any(r['from'] == OLD and r['to'] == NEW for r in baseline['meta']['relocations'])


def test_cli_uses_relocated_data_from_any_working_directory(tmp_path):
    """Fixture run is mechanical evidence, not live model quality."""
    import os
    import subprocess
    import sys

    env = {k: v for k, v in os.environ.items() if not k.startswith('SUPREME_EVAL_')}
    result = subprocess.run([sys.executable, str(ROOT / NEW), '--json'], cwd=tmp_path,
                            env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    report_text, verdict = result.stdout.rsplit('\n', 2)[:2]
    report = json.loads(report_text)
    assert verdict == 'GOLDEN_EVAL_VERDICT=PASS'
    assert report['provider'] == 'fixture'
    assert report['coverage'] == '10/100'
    assert 'NOT a model-quality measurement' in report['provider_note']


def test_http_without_endpoint_fails_as_configuration_error(tmp_path):
    import os
    import subprocess
    import sys

    env = {k: v for k, v in os.environ.items() if not k.startswith('SUPREME_EVAL_')}
    result = subprocess.run([sys.executable, str(ROOT / NEW), '--provider', 'http'],
                            cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 2
    assert 'requires SUPREME_EVAL_ENDPOINT' in result.stderr
    assert 'GOLDEN_EVAL_VERDICT=PASS' not in result.stdout
