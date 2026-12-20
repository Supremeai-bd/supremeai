from core.mcp_runtime.mcp_allowlist import MCPAllowlist, get_mcp_servers


def test_get_mcp_servers_shape():
    servers = get_mcp_servers()
    assert "github" in servers
    # #1748 owner policy: official Slack MCP package "no longer supported", native
    # core/skills/integrations.py বিকল্প আছে — retirement-ই contract
    assert "slack" not in servers
    assert "filesystem" in servers
    for _name, config in servers.items():
        assert "command" in config
        assert "allowed_tools" in config
        assert "allowed_paths" in config


def test_validate_server_allowed():
    result = MCPAllowlist.validate_server("github")
    assert result["allowed"] is True
    assert result["server"] == "github"
    assert "search_repositories" in result["tools"]


def test_validate_server_denied():
    result = MCPAllowlist.validate_server("nonexistent")
    assert result["allowed"] is False
    assert result["reason"] == "unknown mcp server"


def test_allowed_tools_all_granted():
    result = MCPAllowlist.allowed_tools("github", ["search_repositories", "get_file_contents"])
    assert result["allowed"] is True
    assert result["denied"] == []


def test_allowed_tools_partial_denied():
    result = MCPAllowlist.allowed_tools("github", ["search_repositories", "evil_tool"])
    assert result["allowed"] is False
    assert "evil_tool" in result["denied"]
    assert "search_repositories" in result["allowed_tools"]


def test_allowed_tools_server_denied():
    result = MCPAllowlist.allowed_tools("nonexistent", ["any_tool"])
    assert result["allowed"] is False
    assert result["denied"] == ["any_tool"]


def test_no_phantom_or_deprecated_packages():
    """#1748: allowlist-এ শুধু যাচাই করা official server — phantom/deprecated নাম ফিরে এলে লাল।"""
    retired = {
        "@modelcontextprotocol/server-github",  # npm: deprecated, "archived and unmaintained"
        "mcp-server-github",
        "mcp-server-slack",
        "mcp-server-filesystem",
        "openhands-mcp-server",
        "gemini-cli-mcp",
    }
    for name, config in get_mcp_servers().items():
        assert not retired.intersection(config["args"]), name


def test_github_reader_is_read_only_server_side():
    reader = get_mcp_servers()["github-reader"]
    assert reader["env"]["GITHUB_READ_ONLY"] == "1"
    assert "GITHUB_READ_ONLY" in reader["args"]
    assert not {"issue_write", "create_issue"}.intersection(reader["allowed_tools"])
