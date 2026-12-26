"""Write-only credential seam + workspace .env isolation।

DeepSeek Harness-এর credential প্যাটার্নের Python রূপ:
  - config-এ কখনো আসল secret নয়, শুধু `apiKeyEnv` রেফারেন্স
  - UI/response-এ শুধু masked descriptor (secret কখনো ফেরত আসে না)
  - untrusted workspace .env থেকে process-control variable ব্লক

SupremeAI-তে Infisical Vault-ই SSOT থাকবে; এই module BYOK/admin API-র
front-end seam হিসেবে বসবে (secret vault-এ, descriptor-ই একমাত্র বাইরে)।
"""

from __future__ import annotations

# --- SupremeAI feature-flag pattern (agent_tool_policy-এর মতো: surface-এ flag চেক, default OFF) ---
import os as _os

FEATURE_FLAG = "SUPREMEAI_CREDENTIAL_SEAM_ENABLED"


def _feature_enabled() -> bool:
    return _os.environ.get(FEATURE_FLAG, "").lower() in ("1", "true", "yes")

import hashlib
import os
from collections.abc import Mapping
from dataclasses import dataclass


def _fingerprint(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()[:8]


@dataclass(frozen=True)
class MaskedDescriptor:
    """বাইরে পাঠানো যায় এমন একমাত্র রূপ — secret এখানে থাকে না।"""

    name: str
    api_key_env: str
    fingerprint: str  # secret-এর hash-এর প্রথম ৮ অক্ষর — চেনা যায়, উদ্ধার করা যায় না

    def to_public_dict(self) -> dict[str, str]:
        return {
            "name": self.name,
            "apiKeyEnv": self.api_key_env,
            "masked": f"•••••••• [{self.fingerprint}]",
            "writeOnly": "true",
        }


class CredentialStore:
    """Vault-এর local analogue: secret ভেতরে, বাইরে শুধু descriptor।"""

    def __init__(self):
        self._vault: dict[str, str] = {}

    def save(self, name: str, secret: str, api_key_env: str | None = None) -> MaskedDescriptor:
        if not secret:
            raise ValueError("খালি secret save করা যাবে না")
        self._vault[name] = secret
        return MaskedDescriptor(name=name, api_key_env=api_key_env or name.upper(), fingerprint=_fingerprint(secret))

    def resolve_for_request(self, name: str, environ: Mapping[str, str] | None = None) -> str:
        """প্রতি request-এ resolve — config ফাইলে secret থাকে না।"""
        env = environ if environ is not None else os.environ
        env_ref = name.upper()
        if env_ref in env and env[env_ref]:
            return env[env_ref]
        if name in self._vault:
            return self._vault[name]
        raise KeyError(f"credential '{name}' কোথাও পাওয়া যায়নি (env ref '{env_ref}' ও vault দুটোই খালি)")

    def describe(self, name: str) -> MaskedDescriptor:
        secret = self._vault[name]
        return MaskedDescriptor(name=name, api_key_env=name.upper(), fingerprint=_fingerprint(secret))


# ---------------------------------------------------------------- .env isolation
# প্রসেস-নিয়ন্ত্রণকারী variable যেগুলো untrusted workspace কখনো সেট করতে পারবে না।
BLOCKED_ENV_KEYS = {
    "ENV", "PATH", "LD_PRELOAD", "LD_LIBRARY_PATH", "DYLD_INSERT_LIBRARIES",
    "DYLD_LIBRARY_PATH", "PYTHONPATH", "PYTHONHOME", "NODE_OPTIONS",
    "NODE_PATH", "BASH_ENV", "ZDOTDIR", "SHELLOPTS", "PS4",
}
_BLOCKED_PREFIXES = ("LD_", "DYLD_", "PYTHON")


def load_workspace_env(content: str, allowlist: set[str] | None = None) -> tuple[dict[str, str], list[str]]:
    """Untrusted .env content parse করে নিরাপদ subset ফেরত দেয়; blocked তালিকাও জানায়।"""
    allowed: dict[str, str] = {}
    blocked: list[str] = []
    for raw in content.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip().removeprefix("export ").strip()
        value = value.strip().strip('"').strip("'")
        if key in BLOCKED_ENV_KEYS or key.startswith(_BLOCKED_PREFIXES):
            blocked.append(key)
            continue
        if allowlist is not None and key not in allowlist:
            blocked.append(key)  # allowlist-এর বাইরে = blocked হিসেবে গণ্য
            continue
        allowed[key] = value
    return allowed, blocked
