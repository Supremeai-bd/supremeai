"""#1998 persistent profile — encrypted per-user storage_state (plan item 1).

Runs anywhere: stdlib + cryptography (in the satellite CI install surface),
no browser, no core. The vault is a REAL CredentialVault with a fixed key so
the at-rest encryption contract is proven, not mocked.
"""

from __future__ import annotations

import pytest

import persistent_profile as pp
from ghost_tower.credential_vault import CredentialVault

from cryptography.fernet import Fernet

SECRET_COOKIE = "session=top-secret-login-cookie"


@pytest.fixture(autouse=True)
def _isolated_root(tmp_path, monkeypatch):
    monkeypatch.setenv("BROWSER_PROFILE_ROOT", str(tmp_path / "profiles"))
    yield


@pytest.fixture()
def vault():
    return CredentialVault(master_key=Fernet.generate_key())


def test_safe_user_id_passes_valid_ids_through():
    assert pp.safe_user_id("usr-abc-123") == "usr-abc-123"
    assert pp.safe_user_id("user_42") == "user_42"


def test_safe_user_id_blocks_traversal_and_separates_users():
    evil = pp.safe_user_id("../../etc/passwd")
    assert "/" not in evil and ".." not in evil
    assert evil.startswith("u-")
    # whitespace normalizes (same identity), but distinct identities never collide
    assert pp.safe_user_id("a@b.com") == pp.safe_user_id("a@b.com  ")
    assert pp.safe_user_id("a@b.com") != pp.safe_user_id("a@b.co")
    assert pp.safe_user_id("a@b.com") != pp.safe_user_id("user-2")
    # deterministic for the same input
    assert pp.safe_user_id("a@b.com") == pp.safe_user_id("a@b.com")


def test_state_file_lives_under_per_user_dir(tmp_path):
    path = pp.state_path("alice")
    assert str(path).startswith(str(tmp_path / "profiles"))
    assert "alice" in str(path)
    assert pp.state_path("alice") != pp.state_path("bob")


def test_save_load_roundtrip_is_encrypted_at_rest(vault):
    state = {"cookies": [{"name": "sid", "value": SECRET_COOKIE, "domain": ".x.test"}]}
    path = pp.save_storage_state("alice", state, vault=vault)

    on_disk = path.read_text(encoding="utf-8")
    assert SECRET_COOKIE not in on_disk  # no plaintext on disk
    assert "sid" not in on_disk

    loaded = pp.load_storage_state("alice", vault=vault)
    assert loaded == state


def test_load_fails_closed_on_tamper_wrong_key_and_missing(vault):
    state = {"cookies": []}
    path = pp.save_storage_state("alice", state, vault=vault)

    # tampered ciphertext
    path.write_text("gAAAAA-not-a-valid-token", encoding="utf-8")
    assert pp.load_storage_state("alice", vault=vault) is None

    # right file, wrong key
    pp.save_storage_state("alice", state, vault=vault)
    other = CredentialVault(master_key=Fernet.generate_key())
    assert pp.load_storage_state("alice", vault=other) is None

    # never saved
    assert pp.load_storage_state("nobody", vault=vault) is None


async def test_hydrate_and_persist_roundtrip_through_context(vault):
    class FakeContext:
        def __init__(self):
            self.added = []

        def add_cookies(self, cookies):
            self.added.extend(cookies)

        async def storage_state(self):
            return {
                "cookies": [{"name": "sid", "value": SECRET_COOKIE, "domain": ".x.test"}],
                "origins": [],
            }

    ctx = FakeContext()
    # nothing on disk yet → honest False, no cookies applied
    assert await pp.hydrate_context(ctx, "carol", vault=vault) is False
    assert ctx.added == []

    # persist what the context has, then a FRESH context hydrates it back
    saved = await pp.persist_context(ctx, "carol", vault=vault)
    assert saved is not None and saved.is_file()

    fresh = FakeContext()
    assert await pp.hydrate_context(fresh, "carol", vault=vault) is True
    assert fresh.added[0]["value"] == SECRET_COOKIE
