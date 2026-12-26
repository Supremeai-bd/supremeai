"""Env-injected vault adapter (Infisical agent pattern)।

Production-এ Infisical agent secret-গুলোকে process env হিসেবে inject করে —
এই adapter শুধু সেই env পড়ে, কখনো secret print/log করে না, descriptor ছাড়া
বাইরে কিছুই পাঠায় না। CredentialStore.save()-এর সঙ্গে জোড়া লাগিয়ে ব্যবহার:
  vault = EnvVaultAdapter()          # Infisical-injected env
  secret = vault.resolve("openai")   # প্রতি request-এ resolve
Infisical API client বসলে একই resolve() interface থাকবে।
"""

from __future__ import annotations

import os
from collections.abc import Mapping

from core.security.write_only_vault import MaskedDescriptor, _fingerprint


class EnvVaultAdapter:
    def __init__(self, environ: Mapping[str, str] | None = None):
        self._env = environ if environ is not None else os.environ

    def resolve(self, name: str) -> str:
        key = name.upper()
        value = self._env.get(key, "")
        if not value:
            raise KeyError(f"vault-এ '{name}' নেই (env ref '{key}' খালি) — secret log করা হবে না")
        return value

    def describe(self, name: str) -> MaskedDescriptor:
        return MaskedDescriptor(name=name, api_key_env=name.upper(), fingerprint=_fingerprint(self.resolve(name)))
