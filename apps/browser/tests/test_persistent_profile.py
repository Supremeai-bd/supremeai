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
            self.scripts = []

        def add_cookies(self, cookies):
            self.added.extend(cookies)

        def add_init_script(self, script):
            self.scripts.append(script)

        async def storage_state(self):
            return {
                "cookies": [{"name": "sid", "value": SECRET_COOKIE, "domain": ".x.test"}],
                "origins": [{
                    "origin": "https://example.test",
                    "localStorage": [{"name": "theme", "value": "dark"}],
                }],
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
    assert len(fresh.scripts) == 1
    assert "https://example.test" in fresh.scripts[0]
    assert "localStorage.setItem" in fresh.scripts[0]


async def test_hydrate_restores_origin_scoped_storage_without_cookies(vault):
    class FakeContext:
        def __init__(self):
            self.scripts = []

        def add_init_script(self, script):
            self.scripts.append(script)

    pp.save_storage_state(
        "dana",
        {
            "cookies": [],
            "origins": [
                {"origin": "https://app.example.test", "localStorage": [{"name": "theme", "value": "dark"}]},
                {"origin": "https://user:secret@example.test", "localStorage": [{"name": "bad", "value": "x"}]},
                {"origin": "https://example.test/path", "localStorage": [{"name": "bad-path", "value": "x"}]},
            ],
        },
        vault=vault,
    )
    context = FakeContext()
    assert await pp.hydrate_context(context, "dana", vault=vault) is True
    assert len(context.scripts) == 1
    script = context.scripts[0]
    assert "https://app.example.test" in script
    assert "https://user:secret@example.test" not in script
    assert "https://example.test/path" not in script
    assert "sessionStorage.getItem" in script  # imported state is not replayed over later edits
