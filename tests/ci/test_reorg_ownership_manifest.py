"""Guard phase-1 inventory as a proposal, not authorization to move files."""
from __future__ import annotations

import json
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / 'config/ci/reorg_2297_ownership_manifest.json'


def load_manifest():
    return json.loads(MANIFEST.read_text(encoding='utf-8'))


def test_manifest_is_pinned_and_explicitly_not_an_approval():
    data = load_manifest()
    assert data['issue'] == 2297
    assert len(data['base_sha']) == 40
    assert len(data['public_reference_sha']) == 40
    assert data['status'] == 'proposal_only_no_ownership_or_surface_approval'
    assert data['sync_work'] == 'excluded'


def test_source_surfaces_and_local_evidence_exist():
    rows = load_manifest()['surfaces']
    assert len({row['id'] for row in rows}) == len(rows)
    for row in rows:
        for path in [row['current'], *row['evidence']]:
            normalized = PurePosixPath(path)
            assert not normalized.is_absolute() and '..' not in normalized.parts, (row['id'], path)
            assert (ROOT / normalized).exists(), (row['id'], path)
        assert row['responsibility'] and row['notes']
        assert row['disposition'] in {'not_approved', 'retain_review', 'required_root', 'deferred'}


def test_required_roots_and_mirror_are_not_silently_moved():
    rows = {row['id']: row for row in load_manifest()['surfaces']}
    assert rows['github']['proposed'] == '.github/'
    assert rows['github']['disposition'] == 'required_root'
    assert rows['public-mirror']['proposed'] == 'public-mirror/'
    assert rows['public-mirror']['disposition'] == 'deferred'
    for name in ('core', 'gateway', 'browser', 'tower', 'contracts', 'ci', 'ops', 'knowledge'):
        assert rows[name]['disposition'] == 'not_approved'
