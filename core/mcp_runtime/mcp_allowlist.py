"""This module defines and manages a centralized allowlist for various "Master Control Program" (MCP) servers and their associated tools within the SupremeAI ecosystem. It provides comprehensive configuration details for launching and interacting with a diverse set of external AI agents and tools (official GitHub MCP server, official filesystem server), including their execution commands, required environment variables, and explicitly whitelisted API paths and functionalities. The module also offers utility functions to validate server access and precisely determine which specific tools are permitted for each server, thereby ensuring secure, controlled, and auditable interaction with external capabilities across the SupremeAI platform.

Key Components:
- `get_mcp_servers()`: Provides a comprehensive dictionary of all whitelisted MCP servers, including their execution commands, environment variables, and explicitly allowed API paths and tools.
- `MCPAllowlist`: A utility class for validating MCP server access and determining the permissibility of specific tools requested by or for a given server.
- `MCPAllowlist.validate_server()`: Checks if a specified MCP server is recognized and whitelisted, returning its configuration if found.
- `MCPAllowlist.allowed_tools()`: Compares a list of requested tools against the officially allowed tools for a given MCP server, identifying any unauthorized requests.

Dependencies:
- `os`: For accessing environment variables to configure MCP servers.
- `typing`: For type hinting to improve code readability and maintainability."""

from __future__ import annotations

import os
from typing import Any

from core.utils.api_key_resolver import resolve_numbered_key


def get_mcp_servers() -> dict[str, Any]:
    # বাংলা (owner policy, #1748): "উপকারী হলে ব্যবহার করো, ভালো বিকল্প থাকলে বাদ দাও"।
    # প্রতিটি entry একটা আসল, maintained MCP server — package/image registry-তে যাচাই করা।
    # যে নাম registry-তে নেই সেটা কখনো চালু হয় না, আর যে-কেউ নামটা register করে আমাদের
    # secret-সহ চালিয়ে নিতে পারে (slopsquatting) — তাই এখানে phantom package নিষেধ।
    # বাদ গেছে: slack (official package "no longer supported"; native core/skills/integrations.py
    # + webhook bot আছে), আর coding-agent CLI-রা (gemini-cli, cline, aider …) — এরা MCP server
    # নয়; terminal agent হিসেবে core/tools/headless_agent_registry.py-তে থাকে।
    github_image = (
        "ghcr.io/github/github-mcp-server"  # GitHub-এর official server (mcp.json-এর সাথে মিল)
    )
    settings: dict[str, Any] = {
        "github-reader": {
            "command": "docker",
            "args": [
                "run",
                "-i",
                "--rm",
                "-e",
                "GITHUB_PERSONAL_ACCESS_TOKEN",
                "-e",
                "GITHUB_READ_ONLY",
                github_image,
            ],
            "env": {
                "GITHUB_PERSONAL_ACCESS_TOKEN": os.getenv("GITHUB_READONLY_TOKEN", ""),
                "GITHUB_READ_ONLY": "1",  # write tool server-side-ই বন্ধ
            },
            "allowed_paths": ["/api/v1/gateway"],
            "allowed_tools": [
                "issue_read",
                "get_file_contents",
                "search_repositories",
            ],
        },
        "github": {
            "command": "docker",
            "args": ["run", "-i", "--rm", "-e", "GITHUB_PERSONAL_ACCESS_TOKEN", github_image],
            "env": {"GITHUB_PERSONAL_ACCESS_TOKEN": os.getenv("GITHUB_TOKEN", "")},
            "allowed_paths": ["/api/v1/gateway"],
            "allowed_tools": [
                "search_repositories",
                "get_file_contents",
                "issue_write",  # পুরনো create_issue-এর official উত্তরসূরি
            ],
        },
        "filesystem": {
            "command": "npx",
            "args": [
                "-y",
                "@modelcontextprotocol/server-filesystem",
                os.getenv("MCP_ALLOWED_DIR", os.getcwd()),
            ],
            "allowed_paths": ["/api/v1/gateway"],
            # read_file = পুরনো server version-এর alias; নতুন নাম read_text_file
            "allowed_tools": ["read_text_file", "read_file", "write_file", "list_directory"],
        },
    }
    return settings


class MCPAllowlist:
    @staticmethod
    def validate_server(name: str) -> dict[str, Any]:
        servers = get_mcp_servers()
        server = servers.get(name)
        if not server:
            return {"allowed": False, "reason": "unknown mcp server"}
        return {
            "allowed": True,
            "server": name,
            "tools": server.get("allowed_tools", []),
        }

    @staticmethod
    def allowed_tools(server_name: str, requested: list[str]) -> dict[str, Any]:
        info = MCPAllowlist.validate_server(server_name)
        if not info["allowed"]:
            return {"allowed": False, "denied": requested}
        allowed = list(info.get("tools", []))
        denied = [tool for tool in requested if tool not in allowed]
        return {"allowed": not bool(denied), "allowed_tools": allowed, "denied": denied}
