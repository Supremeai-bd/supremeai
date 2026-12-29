"""Layered profiles (thin surfaces) + plugin catalog।

DeepSeek Harness-এর `dsh --profile web/cli/sdk` ও layered `cordis.patch.yml`
ধারণার Python রূপ: base profile-এর ওপর override layer বসে, effective config
একটাই জায়গা থেকে resolve হয়। Public-Thin Core-Private নীতির (#1282) সাথে মিলে:
surface যত পাতলা, তত কম capability উন্মুক্ত।

Plugin catalog: Marketplace MVP-এর template ধারণা (Tower-এর marketplace_list_plugins-এর
local analogue) — credential field শুধু SPEC (নাম/label), আসল secret কখনো এখানে নেই।

SupremeAI-এ বাস্তব জায়গা: infra/mcp-control-plane-এর profile/config layer ও
marketplace plugin catalog (SSOT: control-plane policy store)।
"""

from __future__ import annotations

# --- SupremeAI feature-flag pattern (agent_tool_policy-এর মতো: surface-এ flag চেক। ২০২৬-১২-২৯ audit P1 triage: default ON — শুধু explicit "0/false/no/off" বন্ধ করে) ---
import os as _os

FEATURE_FLAG = "SUPREMEAI_PROFILES_ENABLED"


def _feature_enabled() -> bool:
    return _os.environ.get(FEATURE_FLAG, "").strip().lower() not in ("0", "false", "no", "off")

import copy
from dataclasses import dataclass, field


def deep_merge(base: dict, override: dict) -> dict:
    """Override জেতে; nested dict হলে গভীর merge।"""
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


@dataclass
class Profile:
    name: str
    config: dict = field(default_factory=dict)
    capabilities: list[str] = field(default_factory=list)  # এই surface-এ অনুমোদিত capability নাম


class ProfileRegistry:
    def __init__(self):
        self._profiles: dict[str, Profile] = {}

    def register(self, profile: Profile) -> None:
        self._profiles[profile.name] = profile

    def resolve(self, chain: list[str]) -> tuple[dict, list[str]]:
        """chain-এর শেষের profile সবচেয়ে বেশি জেতে (layered override)।"""
        config: dict = {}
        caps: list[str] = []
        for name in chain:
            p = self._profiles.get(name)
            if p is None:
                raise KeyError(f"profile '{name}' নেই। আছে: {sorted(self._profiles)}")
            config = deep_merge(config, p.config)
            for c in p.capabilities:
                if c not in caps:
                    caps.append(c)
        return config, caps

    def surface_capabilities(self, chain: list[str], risk_filter: dict[str, str] | None = None) -> list[str]:
        _, caps = self.resolve(chain)
        if not risk_filter:
            return caps
        # risk_filter: capability নাম -> সর্বোচ্চ risk অনুমোদিত (R0 viewer surface ইত্যাদি)
        return [c for c in caps if risk_filter.get(c, "R0") == "R0"]


# ---------------------------------------------------------------- plugin catalog
@dataclass(frozen=True)
class PluginTemplate:
    plugin_id: str
    display_name: str
    credential_fields: tuple[str, ...] = ()  # শুধু field-এর নাম/SPEC — মান নয়
    capabilities: tuple[str, ...] = ()


class PluginCatalog:
    """Templates only — credential মান কখনো catalog-এ থাকে না (লেখার সময়ই বারণ)।"""

    def __init__(self, templates: list[PluginTemplate] | None = None):
        self._templates: dict[str, PluginTemplate] = {}
        for t in templates or []:
            self.register(t)

    def register(self, template: PluginTemplate) -> None:
        self._templates[template.plugin_id] = template

    def list_plugins(self) -> list[dict]:
        return [
            {"id": t.plugin_id, "name": t.display_name,
             "credentialFields": list(t.credential_fields), "capabilities": list(t.capabilities)}
            for t in sorted(self._templates.values(), key=lambda x: x.plugin_id)
        ]

    def template(self, plugin_id: str) -> PluginTemplate:
        return self._templates[plugin_id]


def default_catalog() -> PluginCatalog:
    """Phase-1 marketplace-এর সাথে মিলিয়ে পাঁচটি template (Tower doc অনুযায়ী)।"""
    return PluginCatalog([
        PluginTemplate("github", "GitHub", ("token_env_ref",), ("repo_read", "issues")),
        PluginTemplate("telegram", "Telegram", ("bot_token_env_ref",), ("notify",)),
        PluginTemplate("web-search", "Web Search", ("api_key_env_ref",), ("search", "fetch")),
        PluginTemplate("google-drive", "Google Drive", ("oauth_env_ref",), ("files_read",)),
        PluginTemplate("notion", "Notion", ("api_key_env_ref",), ("pages_read",)),
    ])
