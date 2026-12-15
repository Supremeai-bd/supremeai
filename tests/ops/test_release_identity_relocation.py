"""Release identity keeps one implementation and old import compatibility."""
from core import release_info
from core.deployment import release_identity


def test_facade_preserves_identity_and_process_start():
    assert release_info.build_release_payload is release_identity.build_release_payload
    assert release_info.resolve_commit is release_identity.resolve_commit
    assert release_info.COMMIT_ENV_KEYS == release_identity.COMMIT_ENV_KEYS
    assert release_info._PROCESS_STARTED_AT == release_identity._PROCESS_STARTED_AT
    assert release_info.build_release_payload()['started_at'] == release_identity.build_release_payload()['started_at']


def test_commit_env_precedence_remains_unchanged(monkeypatch):
    for key in release_identity.COMMIT_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('COMMIT_SHA', 'b' * 40)
    monkeypatch.setenv('RENDER_GIT_COMMIT', 'a' * 40)
    assert release_info.resolve_commit() == 'a' * 40
    assert release_identity.resolve_commit() == 'a' * 40
