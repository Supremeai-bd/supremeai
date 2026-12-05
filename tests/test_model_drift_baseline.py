"""বাংলা মন্তব্য (#1642): numeric baseline data কখনো executable pickle নয়; local fixtures only।"""
import io
import os
import pickle
import zipfile
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest

from scripts.ai import model_drift_detector as drift


@pytest.fixture
def detector(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return drift.ModelDriftDetector(db_path=str(tmp_path / 'metrics.db'))


def _payload(**changes):
    data = {'schema_version': np.array(1), 'features': np.arange(12).reshape(4, 3),
            'predictions': np.arange(4, dtype=np.float32), 'timestamp': np.array('2026-12-04T00:00:00')}
    data.update(changes)
    return data


def _write(data):
    Path('baselines').mkdir(exist_ok=True)
    np.savez('baselines/model_baseline.npz', **data)


@pytest.mark.parametrize('dtype', ['float32', 'float64', 'int16', 'uint64', 'bool', 'complex128'])
def test_numeric_roundtrip_preserves_dtype_shape_and_datetime(detector, dtype):
    features = np.arange(12).reshape(4, 3).astype(dtype)
    predictions = np.array([0, 1, 0, 1], dtype=dtype)
    detector.save_baseline('model', features, predictions)
    assert Path('baselines/model_baseline.npz').is_file()
    assert not Path('baselines/model_baseline.pkl').exists()
    with np.load('baselines/model_baseline.npz', allow_pickle=False) as stored:
        assert set(stored.files) == {'schema_version', 'features', 'predictions', 'timestamp'}
    fresh = drift.ModelDriftDetector(db_path=detector.db_path)
    loaded = fresh.load_baseline('model')
    np.testing.assert_array_equal(loaded['features'], features)
    np.testing.assert_array_equal(loaded['predictions'], predictions)
    assert loaded['features'].dtype == features.dtype
    assert loaded['predictions'].dtype == predictions.dtype
    assert loaded['timestamp'] == detector.baseline_stats['model']['timestamp']
    assert isinstance(loaded['timestamp'], datetime)


def test_no_baseline_retains_missing_contract(detector):
    assert detector.load_baseline('missing') is None


def test_legacy_pickle_is_rejected_without_decoding(detector, monkeypatch):
    Path('baselines').mkdir()
    legacy = Path('baselines/model_baseline.pkl')
    legacy.write_bytes(b'legacy fixture, never decode')
    decode = Mock(side_effect=AssertionError('pickle decoding is forbidden'))
    monkeypatch.setattr(pickle, 'load', decode)
    with pytest.raises(ValueError, match='(?i)regenerat|update-baseline'):
        detector.load_baseline('model')
    decode.assert_not_called()
    assert legacy.read_bytes() == b'legacy fixture, never decode'


def test_new_format_takes_precedence_over_legacy_without_executing_it(detector, monkeypatch):
    Path('baselines').mkdir()
    legacy = Path('baselines/model_baseline.pkl')
    legacy.write_bytes(b'old fixture')
    detector.save_baseline('model', np.ones((2, 2)), np.zeros(2))
    decode = Mock(side_effect=AssertionError('no fallback decoding'))
    monkeypatch.setattr(pickle, 'load', decode)
    assert detector.load_baseline('model')['features'].shape == (2, 2)
    decode.assert_not_called()
    assert legacy.read_bytes() == b'old fixture'


@pytest.mark.parametrize('model_id', ['', '.', '..', '../outside', '/absolute', 'nested/name', 'C:drive', 'nested\\file', 'a\x00b'])
@pytest.mark.parametrize('action', ['save', 'load'])
def test_model_ids_cannot_escape_baseline_directory(detector, model_id, action):
    with pytest.raises(ValueError):
        if action == 'save':
            detector.save_baseline(model_id, np.ones(2), np.zeros(2))
        else:
            detector.load_baseline(model_id)
    assert not Path('baselines').exists()
    assert detector.baseline_stats == {}


@pytest.mark.parametrize('changes', [
    {'schema_version': np.array(99)}, {'schema_version': np.array([1])},
    {'schema_version': np.array(True)}, {'timestamp': np.array('not-a-date')},
    {'timestamp': np.array(['2026-12-04'])}, {'timestamp': np.array(1)},
    {'features': np.array([{'unsafe': 'object'}], dtype=object)},
    {'predictions': np.array(['text'])}, {'features': np.zeros(2, dtype=[('field', 'i4')])},
    {'extra': np.array(1)},
])
def test_invalid_npz_schema_or_data_is_rejected(detector, monkeypatch, changes):
    _write(_payload(**changes))
    decode = Mock(side_effect=AssertionError('never decode object arrays'))
    monkeypatch.setattr(pickle, 'load', decode)
    with pytest.raises(ValueError):
        detector.load_baseline('model')
    decode.assert_not_called()


def test_missing_field_and_duplicate_npz_members_are_rejected(detector):
    data = _payload()
    del data['predictions']
    _write(data)
    with pytest.raises(ValueError):
        detector.load_baseline('model')
    _write(_payload())
    raw = io.BytesIO()
    np.save(raw, np.zeros(2), allow_pickle=False)
    with zipfile.ZipFile('baselines/model_baseline.npz', 'a') as archive, pytest.warns(UserWarning):
        archive.writestr('features.npy', raw.getvalue())
    with pytest.raises(ValueError):
        detector.load_baseline('model')


@pytest.mark.parametrize('data', [b'not a numpy archive', b'PK\x03\x04broken', b'\x80\x04N.'])
def test_corrupt_or_disguised_pickle_is_not_decoded(detector, monkeypatch, data):
    Path('baselines').mkdir()
    Path('baselines/model_baseline.npz').write_bytes(data)
    decode = Mock(side_effect=AssertionError('must not unpickle'))
    monkeypatch.setattr(pickle, 'load', decode)
    with pytest.raises(ValueError):
        detector.load_baseline('model')
    decode.assert_not_called()


@pytest.mark.parametrize('field', ['features', 'predictions'])
def test_save_rejects_object_arrays_before_creating_files(detector, field):
    values = {'features': np.ones(2), 'predictions': np.zeros(2)}
    values[field] = np.array([object()], dtype=object)
    with pytest.raises(ValueError):
        detector.save_baseline('model', **values)
    assert not Path('baselines').exists()
    assert detector.baseline_stats == {}


@pytest.mark.parametrize('failure', ['serialize', 'replace'])
def test_failed_save_preserves_previous_disk_and_memory(detector, monkeypatch, failure):
    detector.save_baseline('model', np.ones((2, 3)), np.ones(2))
    target = Path('baselines/model_baseline.npz')
    before = target.read_bytes()
    memory = detector.baseline_stats['model']

    def fail(*args, **kwargs):
        if failure == 'serialize':
            args[0].write(b'partial')
        raise OSError('fixture interrupted write')

    monkeypatch.setattr(np, 'savez', fail) if failure == 'serialize' else monkeypatch.setattr(os, 'replace', fail)
    with pytest.raises(OSError):
        detector.save_baseline('model', np.zeros((2, 3)), np.zeros(2))
    assert target.read_bytes() == before
    assert detector.baseline_stats['model'] is memory
    assert set(Path('baselines').iterdir()) == {target}


@pytest.mark.parametrize('kind', ['directory', 'file'])
@pytest.mark.parametrize('action', ['save', 'load'])
def test_symlinked_baseline_locations_are_rejected(detector, tmp_path, kind, action):
    outside = tmp_path / 'outside'
    outside.mkdir()
    if kind == 'directory':
        Path('baselines').symlink_to(outside, target_is_directory=True)
    else:
        Path('baselines').mkdir()
        sentinel = outside / 'sentinel'
        sentinel.write_bytes(b'unchanged')
        Path('baselines/model_baseline.npz').symlink_to(sentinel)
    with pytest.raises(ValueError, match='(?i)symlink'):
        if action == 'save':
            detector.save_baseline('model', np.ones(2), np.zeros(2))
        else:
            detector.load_baseline('model')
    if kind == 'file':
        assert sentinel.read_bytes() == b'unchanged'
    else:
        assert list(outside.iterdir()) == []


def test_load_always_explicitly_disables_pickle(detector, monkeypatch):
    _write(_payload())
    real_load = np.load
    calls = []

    def checked_load(*args, **kwargs):
        calls.append(kwargs)
        assert kwargs.get('allow_pickle') is False
        return real_load(*args, **kwargs)

    monkeypatch.setattr(np, 'load', checked_load)
    assert detector.load_baseline('model')['features'].shape == (4, 3)
    assert len(calls) == 1


def test_plain_npy_disguised_as_npz_is_rejected(detector):
    Path('baselines').mkdir()
    with Path('baselines/model_baseline.npz').open('wb') as file:
        np.save(file, np.arange(3), allow_pickle=False)
    with pytest.raises(ValueError):
        detector.load_baseline('model')


def test_first_failed_write_leaves_no_partial_file_or_cached_success(detector, monkeypatch):
    def fail(file, **kwargs):
        file.write(b'partial')
        raise OSError('fixture disk failure')

    monkeypatch.setattr(np, 'savez', fail)
    with pytest.raises(OSError):
        detector.save_baseline('model', np.ones(2), np.zeros(2))
    assert list(Path('baselines').iterdir()) == []
    assert detector.baseline_stats == {}


def test_atomic_replacement_does_not_write_through_existing_hardlink(detector, tmp_path):
    _write(_payload())
    sentinel = tmp_path / 'outside.npz'
    sentinel.hardlink_to('baselines/model_baseline.npz')
    before = sentinel.read_bytes()
    detector.save_baseline('model', np.zeros((4, 3)), np.zeros(4))
    assert sentinel.read_bytes() == before
    assert Path('baselines/model_baseline.npz').read_bytes() != before
    assert Path('baselines/model_baseline.npz').stat().st_mode & 0o777 == 0o600


def test_loaded_baseline_still_drives_real_drift_workflow(detector):
    features = np.arange(120, dtype=np.float64).reshape(40, 3)
    predictions = np.linspace(0, 1, 40)
    detector.save_baseline('model', features, predictions)
    fresh = drift.ModelDriftDetector(db_path=detector.db_path)
    results = fresh.run_full_drift_check('model', features, predictions, current_accuracy=0.9)
    assert [r.drift_type for r in results] == [drift.DriftType.FEATURE_DRIFT,
                                           drift.DriftType.PREDICTION_DRIFT, drift.DriftType.CONCEPT_DRIFT]
    assert not any(r.detected for r in results)
