"""বাংলা মন্তব্য (#1634): কেবল tmpdir backup/registry; live DB/Redis restore নয়।"""
import hashlib
import io
import json
import sqlite3
import tarfile
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts.backup import superai_backup_manager as backup


def _tar(path, members, compression=True):
    with tarfile.open(path, 'w:gz' if compression else 'w') as archive:
        for name, kind, value in members:
            member = tarfile.TarInfo(name)
            member.type = kind
            member.mode = 0o6755 if name.endswith('.sh') else 0o666
            if kind == tarfile.REGTYPE:
                member.size = len(value)
                archive.addfile(member, io.BytesIO(value))
            else:
                if kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
                    member.linkname = value
                archive.addfile(member)


@pytest.fixture
def stored(tmp_path):
    project = tmp_path / 'project'
    project.mkdir()
    manager = backup.SuperAIBackupManager(backup.BackupConfig(backup_dir=tmp_path / 'backups', project_root=project))
    payload = b'fixture bytes\n'
    manifest = backup.BackupManifest('fixture', datetime.now(), ['config'], {'config/ok.txt': hashlib.sha256(payload).hexdigest()})
    archive = tmp_path / 'backup.tar.gz'
    _tar(archive, [('fixture/config/ok.txt', tarfile.REGTYPE, payload)])
    manager._register_backup(manifest, archive)
    return manager, archive, manifest, project


def _result(manager, action):
    if action == 'verify':
        return manager.verify_backup('fixture')['valid']
    return manager.restore_backup('fixture', force=True)


@pytest.mark.parametrize('action', ['verify', 'restore'])
@pytest.mark.parametrize('name,kind,value', [
    ('../escape', tarfile.REGTYPE, b'bad'),
    ('/absolute/escape', tarfile.REGTYPE, b'bad'),
    ('fixture/../../escape', tarfile.REGTYPE, b'bad'),
    ('fixture/dir\\escape', tarfile.REGTYPE, b'bad'),
    ('fixture/C:escape', tarfile.REGTYPE, b'bad'),
    ('other/config/ok.txt', tarfile.REGTYPE, b'bad'),
    ('fixture/link', tarfile.SYMTYPE, '../../escape'),
    ('fixture/link', tarfile.LNKTYPE, '../escape'),
    ('fixture/fifo', tarfile.FIFOTYPE, ''),
    ('fixture/device', tarfile.CHRTYPE, ''),
    ('fixture/config/ok.txt', tarfile.REGTYPE, b'duplicate'),
    ('fixture/config/ok.txt/child', tarfile.REGTYPE, b'conflict'),
])
def test_rejects_archive_before_unsafe_extraction_or_restore(stored, monkeypatch, action, name, kind, value):
    manager, archive, _, project = stored
    _tar(archive, [('fixture/config/ok.txt', tarfile.REGTYPE, b'fixture bytes\n'), (name, kind, value)])
    unsafe = Mock(side_effect=AssertionError('unsafe extractor must never execute'))
    restore = Mock(side_effect=AssertionError('rejected archive must not restore'))
    monkeypatch.setattr(tarfile.TarFile, 'extractall', unsafe)
    monkeypatch.setattr(manager, '_restore_component', restore)
    assert _result(manager, action) is False
    unsafe.assert_not_called()
    restore.assert_not_called()
    assert list(project.iterdir()) == []


@pytest.mark.parametrize('compression', [True, False])
def test_valid_backup_verify_and_restore_without_extractall(stored, monkeypatch, compression):
    manager, archive, _, project = stored
    manager.config.compression = compression
    _tar(archive, [('fixture', tarfile.DIRTYPE, ''), ('fixture/config/ok.txt', tarfile.REGTYPE, b'fixture bytes\n'),
                   ('fixture/config/tool.sh', tarfile.REGTYPE, b'echo fixture\n')], compression)
    monkeypatch.setattr(tarfile.TarFile, 'extractall', Mock(side_effect=AssertionError('unsafe extraction')))
    assert manager.verify_backup('fixture')['valid'] is True
    assert manager.restore_backup('fixture', force=True) is True
    assert (project / 'ok.txt').read_bytes() == b'fixture bytes\n'
    assert (project / 'ok.txt').stat().st_mode & 0o777 == 0o600
    assert (project / 'tool.sh').stat().st_mode & 0o777 == 0o700


def test_hash_failure_always_cleans_temp_directory(stored, monkeypatch, tmp_path):
    manager, archive, _, project = stored
    _tar(archive, [('fixture/config/ok.txt', tarfile.REGTYPE, b'changed')])
    original = backup.tempfile.mkdtemp
    made = []

    def temp(**kwargs):
        result = original(dir=tmp_path, **kwargs)
        made.append(Path(result))
        return result

    monkeypatch.setattr(backup.tempfile, 'mkdtemp', temp)
    assert manager.restore_backup('fixture') is False
    assert made and not any(p.exists() for p in made)
    assert list(project.iterdir()) == []


@pytest.mark.parametrize('action', ['verify', 'restore'])
@pytest.mark.parametrize('field,value', [('files', {'../outside': '0' * 64}), ('components', ['../outside'])])
def test_registry_metadata_paths_are_not_trusted(stored, monkeypatch, action, field, value):
    manager, _, manifest, _ = stored
    data = manifest.to_dict()
    data[field] = value
    with sqlite3.connect(manager.db_path) as conn:
        conn.execute('UPDATE backups SET manifest_json = ? WHERE id = ?', (json.dumps(data), 'fixture'))
    unsafe = Mock(side_effect=AssertionError('must validate before extraction'))
    monkeypatch.setattr(tarfile.TarFile, 'extractall', unsafe)
    assert _result(manager, action) is False
    unsafe.assert_not_called()


@pytest.mark.parametrize('link_parent', [False, True])
def test_restore_rejects_existing_target_symlinks(stored, tmp_path, link_parent):
    manager, archive, manifest, project = stored
    outside = tmp_path / 'outside'
    outside.mkdir()
    sentinel = outside / 'owned.txt'
    sentinel.write_text('unchanged')
    if link_parent:
        (project / 'nested').symlink_to(outside, target_is_directory=True)
        rel = 'nested/owned.txt'
    else:
        (project / 'owned.txt').symlink_to(sentinel)
        rel = 'owned.txt'
    payload = b'new value'
    manifest.files = {f'config/{rel}': hashlib.sha256(payload).hexdigest()}
    _tar(archive, [(f'fixture/config/{rel}', tarfile.REGTYPE, payload)])
    manager._register_backup(manifest, archive)
    assert manager.restore_backup('fixture') is False
    assert sentinel.read_text() == 'unchanged'


def test_component_selection_cannot_escape(stored):
    manager, _, _, _ = stored
    assert manager.restore_backup('fixture', components=['../other']) is False


def test_unsafe_backup_id_never_enters_temp_prefix(stored, monkeypatch):
    manager, _, manifest, _ = stored
    manifest.backup_id = '../fixture'
    manager._register_backup(manifest, stored[1])
    temp = Mock(side_effect=AssertionError('unsafe temp prefix'))
    monkeypatch.setattr(backup.tempfile, 'mkdtemp', temp)
    assert manager.verify_backup('../fixture')['valid'] is False
    assert manager.restore_backup('../fixture') is False
    temp.assert_not_called()


def test_single_wrong_wrapper_is_rejected_even_with_empty_hash_map(stored):
    manager, archive, manifest, project = stored
    manifest.files = {}
    manager._register_backup(manifest, archive)
    _tar(archive, [('wrong/config/ok.txt', tarfile.REGTYPE, b'bad')])
    assert manager.verify_backup('fixture')['valid'] is False
    assert manager.restore_backup('fixture') is False
    assert list(project.iterdir()) == []


@pytest.mark.parametrize('action', ['verify', 'restore'])
@pytest.mark.parametrize('failure', ['copy', 'truncated', 'success'])
def test_all_temp_staging_is_cleaned(stored, monkeypatch, tmp_path, action, failure):
    manager, archive, manifest, project = stored
    if failure == 'truncated':
        manager.config.compression = False
        payload = b'x' * 20000
        _tar(archive, [('fixture/config/ok.txt', tarfile.REGTYPE, payload)], False)
        archive.write_bytes(archive.read_bytes()[:2048])
    if failure == 'copy':
        def broken_copy(source, output, *args, **kwargs):
            output.write(b'partial')
            raise OSError('fixture copy failure')
        monkeypatch.setattr(backup.shutil, 'copyfileobj', broken_copy)
    original = backup.tempfile.mkdtemp
    made = []

    def temp(**kwargs):
        kwargs.setdefault('dir', tmp_path)
        result = original(**kwargs)
        made.append(Path(result))
        return result

    monkeypatch.setattr(backup.tempfile, 'mkdtemp', temp)
    assert _result(manager, action) is (failure == 'success')
    assert made and not any(p.exists() for p in made)
    if failure != 'success' or action == 'verify':
        assert list(project.iterdir()) == []


@pytest.mark.parametrize('component,relative,target', [
    ('env', '.env', '.env'),
    ('source', 'uncommitted_changes/nested/hello.py', 'nested/hello.py'),
])
def test_valid_env_and_source_restore_are_private(stored, component, relative, target):
    manager, archive, manifest, project = stored
    payload = b'local fixture only\n'
    if component == 'env':
        (project / '.env').write_text('original fixture')
    manifest.components = [component]
    manifest.files = {f'{component}/{relative}': hashlib.sha256(payload).hexdigest()}
    _tar(archive, [(f'fixture/{component}/{relative}', tarfile.REGTYPE, payload)])
    manager._register_backup(manifest, archive)
    assert manager.verify_backup('fixture')['valid'] is True
    assert manager.restore_backup('fixture') is True
    assert (project / target).read_bytes() == payload
    assert (project / target).stat().st_mode & 0o777 == 0o600
    if component == 'env':
        assert (project / '.env.pre_restore_backup').read_text() == 'original fixture'


@pytest.mark.parametrize('name', ['.env', '.env.pre_restore_backup'])
def test_env_target_and_preservation_path_cannot_be_symlinks(stored, tmp_path, name):
    manager, archive, manifest, project = stored
    (project / '.env').write_text('original')
    sentinel = tmp_path / 'outside.txt'
    sentinel.write_text('unchanged')
    (project / name).unlink(missing_ok=True)
    (project / name).symlink_to(sentinel)
    payload = b'new'
    manifest.components = ['env']
    manifest.files = {'env/.env': hashlib.sha256(payload).hexdigest()}
    _tar(archive, [('fixture/env/.env', tarfile.REGTYPE, payload)])
    manager._register_backup(manifest, archive)
    assert manager.restore_backup('fixture') is False
    assert sentinel.read_text() == 'unchanged'


def test_hardlinked_destination_cannot_modify_outside_file(stored, tmp_path):
    manager, _, _, project = stored
    sentinel = tmp_path / 'outside.txt'
    sentinel.write_text('unchanged')
    (project / 'ok.txt').hardlink_to(sentinel)
    assert manager.restore_backup('fixture') is False
    assert sentinel.read_text() == 'unchanged'


def test_rejected_late_member_copies_no_archive_bytes(stored, monkeypatch):
    manager, archive, _, _ = stored
    _tar(archive, [('fixture/config/ok.txt', tarfile.REGTYPE, b'fixture bytes\n'),
                   ('fixture/bad', tarfile.SYMTYPE, '../outside')])
    read = Mock(side_effect=AssertionError('no bytes before validation'))
    monkeypatch.setattr(tarfile.TarFile, 'extractfile', read)
    assert manager.verify_backup('fixture')['valid'] is False
    read.assert_not_called()
