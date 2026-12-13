from pathlib import Path

from scripts.ci.ci_basic_autofix import _is_protected, run_action


def test_protected_paths():
    assert _is_protected('.github/workflows/unified-pipeline.yml')
    assert _is_protected('render.yaml')
    assert not _is_protected('docs/architecture/MODULE_MAP.md')


def test_unknown_action_fails_closed(tmp_path: Path):
    r = run_action('rm_rf', root=tmp_path, apply=True)
    assert r.applied is False
    assert r.reason == 'not_allowlisted'


def test_dry_run_does_not_apply(tmp_path: Path):
    r = run_action('module_layout_guard', root=tmp_path, apply=False)
    assert r.applied is False
    assert r.reason == 'dry_run'
