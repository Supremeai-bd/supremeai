from pathlib import Path

from ops.ci.ci_basic_autofix import ALLOWLIST, _is_protected, run_action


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


def test_allowlist_has_core_generators_and_no_protected_paths():
    expected = {
        'generate_env_example',
        'generate_agents_md',
        'generate_label_policy',
        'generate_mcp_policy',
        'openapi_spec_parity',
        'hoppscotch_parity',
        'sync_deployment_config',
        'secret_graph_regen',
    }
    assert expected.issubset(ALLOWLIST.keys())
    for name, spec in ALLOWLIST.items():
        assert 'check_cmd' in spec, f'{name} missing check_cmd'
        for path in spec['allowed_paths']:
            assert not _is_protected(path), f'{name} allowed_path {path} is protected'


def test_allowlist_scripts_exist_on_disk():
    repo_root = Path(__file__).resolve().parents[2]
    for name, spec in ALLOWLIST.items():
        for key in ('check_cmd', 'cmd'):
            argv = spec[key]
            assert len(argv) >= 2, f'{name}.{key} missing script path'
            script = repo_root / argv[1]
            assert script.is_file(), f'{name}.{key} script not found: {argv[1]}'
