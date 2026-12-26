"""Slice 9 tests: env vault + bwrap provider loud-failure/argv (real repo)।"""
import tempfile
import unittest
from unittest import mock


class TestEnvVaultAndSandboxProviders(unittest.TestCase):
    def test_env_vault_resolve_and_describe_no_secret(self):
        from core.security.env_vault import EnvVaultAdapter

        vault = EnvVaultAdapter({"OPENAI": "sk-env-secret-999"})
        self.assertEqual(vault.resolve("openai"), "sk-env-secret-999")
        self.assertNotIn("sk-env-secret", str(vault.describe("openai").to_public_dict()))

    def test_bwrap_unavailable_raises_loudly(self):
        from core.policy.capability_seam import SandboxTier
        from core.sandbox.providers import BwrapProvider, SandboxEnforcementUnavailable

        with mock.patch("core.sandbox.providers.shutil.which", return_value=None):
            with self.assertRaises(SandboxEnforcementUnavailable):
                BwrapProvider("/tmp").run(["ls"], SandboxTier.READ_ONLY, "/tmp")

    def test_bwrap_available_builds_unshare_argv(self):
        from core.policy.capability_seam import SandboxTier
        from core.sandbox.providers import BwrapProvider

        fake_completed = mock.Mock(returncode=0, stdout="hi", stderr="")
        with tempfile.TemporaryDirectory() as td, \
                mock.patch("core.sandbox.providers.shutil.which", return_value="/usr/bin/bwrap"), \
                mock.patch("core.sandbox.providers.subprocess.run", return_value=fake_completed) as run_mock:
            BwrapProvider(td).run(["ls", "."], SandboxTier.READ_ONLY, td)
            argv = run_mock.call_args[0][0]
            self.assertEqual(argv[0], "bwrap")
            self.assertIn("--unshare-all", argv)
            self.assertIn(td, argv)
