"""Tests for Infisical key-name syncing in ops/ci/generate_env_example.py."""

# বাংলা (#2596 E1 fix): generator `apps.core.security.infisical_loader` থেকে
# import করে — patch সেই module-এ না করলে monkeypatch নিভৃতে বাইপাস হয়ে যেত
# (পুরনো `core.` reorg-পূর্ববর্তী path; ফলে "sync skipped" দেখিয়ে assertion fail হত)।
import apps.core.security.infisical_loader as infisical_loader
import ops.ci.generate_env_example as gen_env


def test_sync_infisical_key_names_adds_placeholders_never_values(monkeypatch):
    monkeypatch.setattr(
        infisical_loader,
        "fetch_raw_infisical_secrets",
        lambda environment=None: {
            "NEW_TEST_VAULT_KEY": "super-secret-value-do-not-leak",
            "routeme_api_key": "lower-val",
            "ROUTEME_API_KEY": "upper-val",
        },
    )
    base = "ROUTEME_API_KEY=\n"
    updated = gen_env.sync_infisical_key_names(base)

    assert "NEW_TEST_VAULT_KEY=" in updated
    assert "super-secret-value-do-not-leak" not in updated
    assert "lower-val" not in updated
    assert "upper-val" not in updated
    assert "routeme_api_key=" not in updated
