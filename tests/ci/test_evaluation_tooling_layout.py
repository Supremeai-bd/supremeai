"""The golden evaluator remains discoverable and scanned after relocation."""
import json
from pathlib import Path

from scripts.ci.architecture_gap_guardian import _PY_PATH_TOKEN_RE
from scripts.ci.bandit_sast_guard import in_scan_targets

ROOT = Path(__file__).resolve().parents[2]
NEW = 'tooling/evals/golden/run_eval.py'
OLD = 'evals/golden/run_eval.py'


def test_moved_evaluator_is_a_live_workflow_entrypoint():
    workflow = (ROOT / '.github/workflows/_nightly-registries.yml').read_text(encoding='utf8')
    assert (ROOT / NEW).is_file()
    assert not (ROOT / OLD).exists()
    assert NEW in workflow
    assert NEW in _PY_PATH_TOKEN_RE.findall(workflow)
    assert 'GOLDEN_EVAL_VERDICT=NOT_MEASURED' in (ROOT / NEW).read_text(encoding='utf8')


def test_moved_evaluator_and_data_are_covered():
    assert in_scan_targets(NEW)
    assert (ROOT / 'tooling/evals/golden/fixtures.json').is_file()
    assert (ROOT / 'tooling/evals/golden/suite.json').is_file()
    baseline = json.loads((ROOT / 'scripts/ci/bandit_sast_baseline.json').read_text())
    assert OLD not in baseline['findings']
    assert baseline['findings'][NEW] == {'B105': 1, 'B310': 2}
    assert any(r['from'] == OLD and r['to'] == NEW for r in baseline['meta']['relocations'])
