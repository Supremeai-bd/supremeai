"""HeadlessAgentRegistry (tools/headless_agent_registry.py) এর ইউনিট টেস্ট।

বাংলা: get_headless_agent_configs()-এর লোকাল ফলব্যাক পাথ কভার করা হয়েছে
(ডেটাবেজ কানেকশন ব্যর্থ হলে ডিফল্ট এজেন্ট কনফিগ রিটার্ন করে)। settings মক করা হয়েছে।
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from core.tools import headless_agent_registry


def test_get_configs_fallback_returns_dict():
    # বাংলা: DB কানেকশন None রিটার্ন করলে লোকাল ডিফল্ট কনফিগ ফেরত দেয়
    # _get_connection একটি লোকাল import, তাই সোর্স মডিউলে প্যাচ করা হয়েছে
    with (
        patch.object(headless_agent_registry, "settings", MagicMock()),
        patch("tools.mcp.mcp_supabase._get_connection", return_value=None),
    ):
        configs = headless_agent_registry.get_headless_agent_configs()
        assert isinstance(configs, dict)
        assert "gemini-cli" in configs
        # OpenHands retired (#1748): phantom `openhands-mcp-server` package — absence is the contract
        assert "openhands" not in configs


def test_get_configs_db_error_falls_back():
    # বাংলা: DB কোয়েরি এক্সেপশন দিলেও graceful ফলব্যাক
    with (
        patch.object(headless_agent_registry, "settings", MagicMock()),
        patch("tools.mcp.mcp_supabase._get_connection", side_effect=Exception("db down")),
    ):
        configs = headless_agent_registry.get_headless_agent_configs()
        assert "gemini-cli" in configs


def test_get_configs_has_required_keys():
    with (
        patch.object(headless_agent_registry, "settings", MagicMock()),
        patch("tools.mcp.mcp_supabase._get_connection", return_value=None),
    ):
        configs = headless_agent_registry.get_headless_agent_configs()
        for name, cfg in configs.items():
            assert "command" in cfg
            assert "args" in cfg
            assert "allowed_tools" in cfg
            assert "mcp_servers" in cfg


def test_only_verified_terminal_agents_remain():
    """#1748: phantom package / বন্ধ প্রকল্প বাদ; বাকিরা official package চালায়।"""
    with (
        patch.object(headless_agent_registry, "settings", MagicMock()),
        patch("tools.mcp.mcp_supabase._get_connection", return_value=None),
    ):
        configs = headless_agent_registry.get_headless_agent_configs()
    assert set(configs) == {"gemini-cli", "cline-cli", "continue-dev", "aider"}
    official = {
        "gemini-cli": "@google/gemini-cli",
        "cline-cli": "cline",
        "continue-dev": "@continuedev/cli",
        "aider": "aider-chat",
    }
    for name, package in official.items():
        assert package in configs[name]["args"], name
