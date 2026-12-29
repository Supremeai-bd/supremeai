# backend/tools/headless_agent_registry.py
"""
Headless, Zero-Cost Terminal-Based AI Agent Registry
=====================================================

স্থানীয় নথিপত্র: docs/-01-admin's plan/headless,zro cost terminal base ai agent/

এই মডিউলটি SupremeAI-এর প্যারালেল এজেন্ট এক্সিকিউটরের জন্য সব ধরনের টার্মিনাল-বেইজড এআই এজেন্টের কনফিগারেশন হারhibit করে।
প্রতিটি এজেন্টের জন্য MCP (Model Context Protocol) সার্ভার কনফিগারেশন এবং CLI কমান্ড সংজ্ঞায়িত করা হয়েছে।
"""

from __future__ import annotations

from typing import Any

from core.config import settings


def get_headless_agent_configs() -> dict[str, dict[str, Any]]:
    """বাংলা মন্তব্য: সব হেডলেস এজেন্টের কনফিগারেশন রিটার্ন করে। (ডাটাবেস থেকে)"""
    try:
        from core.monitoring.logging_config import logger

        from tools.mcp.mcp_supabase import _get_connection

        conn = _get_connection()
        if conn:
            cur = conn.cursor()
            cur.execute("SELECT agent_name, config_json FROM agent_configs WHERE status = 'active'")
            rows = cur.fetchall()
            if rows:
                return {row[0]: row[1] for row in rows}
    except Exception as e:
        logger.error(f"Failed to fetch agent configs from DB, falling back to local: {e}")

    # বাংলা (owner policy, #1748): শুধু আসল, maintained terminal agent — প্রতিটির package
    # npm/PyPI-তে আর non-interactive flag upstream README/source-এ যাচাই করা। এরা MCP server নয়;
    # এক-শট CLI হিসেবে চলে (prompt শেষে যোগ হয়)। cline ও aider-এর এক-শট mode auto-approve করে,
    # তাই শুধু sandbox (E2B) workspace-এ চালানো চলবে।
    # বাদ গেছে (phantom package / বন্ধ প্রকল্প / runtime-এ চলে না): openhands, swe-agent (Docker-per-run,
    # PyPI-তে শুধু 0.0.1 placeholder), plandex ও devika (২০২৫ থেকে commit নেই), gpt-pilot (headless
    # CLI নেই), codeium (headless coding CLI নেই, Windsurf-এ rebrand)।
    agent_settings: dict[str, dict[str, Any]] = {
        # bangla: গুগলের official CLI (@google/gemini-cli), ফ্রি tier; `gemini -p` = non-interactive
        "gemini-cli": {
            "description": "Google Gemini CLI - official terminal AI agent (headless: -p)",
            "command": "npx",
            "args": ["-y", "@google/gemini-cli", "--output-format", "json", "-p"],
            "env": {
                "GEMINI_API_KEY": getattr(settings, "gemini_api_key", ""),
                "GOOGLE_API_KEY": getattr(settings, "google_api_key", ""),
            },
            "startup_timeout": 30,
            "allowed_tools": [
                "read_file",
                "write_file",
                "run_command",
                "search_web",
            ],
            "mcp_servers": ["filesystem"],
        },
        # bangla: Cline-এর official CLI (npm `cline`); এক-শট `cline --json "<prompt>"` NDJSON দেয়
        "cline-cli": {
            "description": "Cline CLI - autonomous coding agent (headless one-shot, NDJSON)",
            "command": "npx",
            "args": ["-y", "cline", "--json"],
            "env": {
                "ANTHROPIC_API_KEY": getattr(settings, "anthropic_api_key", ""),
                "CLINE_API_KEY": getattr(settings, "cline_api_key", ""),
            },
            "startup_timeout": 30,
            "allowed_tools": [
                "edit_file",
                "run_terminal_command",
                "search_replace",
                "read_file",
            ],
            "mcp_servers": ["filesystem", "github"],
            "supported_providers": [
                "DeepSeek",
                "Groq",
                "Ollama",
                "Anthropic",
                "OpenAI",
            ],
        },
        # bangla: Continue-এর official CLI (npm `@continuedev/cli`, bin `cn`); `cn -p` = headless
        "continue-dev": {
            "description": "Continue CLI (cn) - customizable AI coding agent (headless: -p)",
            "command": "npx",
            "args": ["-y", "@continuedev/cli", "--format", "json", "-p"],
            "env": {
                "CONTINUE_API_KEY": getattr(settings, "continue_api_key", ""),
            },
            "startup_timeout": 30,
            "allowed_tools": [
                "chat",
                "edit",
                "generate_code",
                "refactor",
            ],
            "mcp_servers": ["filesystem", "github"],
            "self_hosted_models": True,
        },
        # bangla: টার্মিনাল পেয়ার প্রোগ্রামার (PyPI `aider-chat`); `--message` এক-শট, git-aware
        "aider": {
            "description": "Aider - terminal AI pair programmer (headless: --message)",
            "command": "uvx",
            "args": ["--from", "aider-chat", "aider", "--yes-always", "--message"],
            "env": {
                "OPENROUTER_API_KEY": getattr(settings, "openrouter_api_key", ""),
            },
            "startup_timeout": 30,
            "allowed_tools": [
                "git_commit",
                "edit_file",
                "lint_code",
                "run_tests",
            ],
            "mcp_servers": ["filesystem", "github"],
            "cli_fallback": "aider",
        },
    }
    return agent_settings


def get_headless_agent_registry() -> dict[str, Any]:
    """
    বাংলা মন্তব্য: MCP রেজিস্ট্রির জন্য সব হেডলেস এজেন্টের কনফিগারেশন রিটার্ন করে।
    এই ফাংশনটি parallel_agent_executor.py-এর সাথে ইন্টিগ্রেট করতে ব্যবহৃত হবে।
    """
    configs = get_headless_agent_configs()
    registry = {}
    for name, cfg in configs.items():
        registry[name] = {
            "command": cfg.get("command", "uvx"),
            "args": cfg.get("args", []),
            "env": cfg.get("env", {}),
            "startup_timeout": cfg.get("startup_timeout", 10),
            "allowed_tools": cfg.get("allowed_tools", []),
        }
    return registry


def get_agent_mcp_servers(agent_name: str) -> list[str]:
    """বাংলা মন্তব্য: নির্দিষ্ট এজেন্টের জন্য প্রয়োজনীয় MCP সার্ভারLisTS রিটার্ন করে।"""
    configs = get_headless_agent_configs()
    agent = configs.get(agent_name)
    if not agent:
        return []
    return agent.get("mcp_servers", [])
