"""Provides the MCPRegistryClient for connecting to external MCP servers using the Official SDK (V2.1)."""

from typing import Any

from core.config import settings
from core.monitoring.logging_config import logger
from core.plugins.mcp_security import MCPSecurityGuard


def _tool_to_dict(tool: Any) -> dict[str, Any]:
    """SDK Tool object → plain dict (name/description/inputSchema/tags)।"""
    d: dict[str, Any] = {
        "name": getattr(tool, "name", ""),
        "description": getattr(tool, "description", None),
        "inputSchema": getattr(tool, "inputSchema", None) or {},
    }
    annotations = getattr(tool, "annotations", None)
    tags = getattr(annotations, "tags", None) if annotations else None
    if tags:
        d["tags"] = list(tags)
    # dict আকারে এলে (test fake/traversal) name/tags সরাসরি নেওয়া হয়।
    if isinstance(tool, dict):
        d.update({k: tool[k] for k in ("name", "description", "inputSchema", "tags") if k in tool})
    return d


class MCPRegistryClient:
    """
    MCP-Hub: The Real-World Connector.
    Connects to external MCP servers securely.
    """

    def __init__(self):
        # We would typically initialize the official mcp sdk client here
        self.enforce_https = getattr(settings, "env", "development") == "production"

    async def connect_and_discover(self, mcp_url: str) -> list[dict[str, Any]]:
        """
        Connects to an MCP server URL, validates it for SSRF, and discovers tools.

        বাংলা (২০২৬-১২-২৯ audit Cat7 P1 — "Mocking" মন্তব্যের সত্যতা যাচাই):
        আগের বাস্তবায়ন guessed ``GET {url}/mcp/tools`` REST endpoint-এ httpx
        মেরে ``{"tools": [...]}`` আশা করত — কোনো আসল MCP server এটা দেয়
        না, ফলে discovery সবসময় ব্যর্থ/খালি হয়ে fallback-এ পড়ত। এখন
        official MCP SDK (``mcp>=1.30.0``, ControlTowerClient-এর একই
        transport) দিয়ে সত্যিকারের ``list_tools()`` করা হয়: streamable
        HTTP-এ ``/mcp`` path যুক্ত করে, ব্যর্থ হলে SSE fallback-এর চেষ্টা।
        URL-সমাপনী ``/mcp`` (বা ``/sse``) ইতিমধ্যে থাকলে দ্বিগুণ করা হয় না।
        """
        logger.info(f"MCP Client: Attempting to connect to {mcp_url}")

        if not MCPSecurityGuard.is_safe_url(mcp_url, enforce_https=self.enforce_https):
            logger.error(f"MCP Security blocked connection to {mcp_url}")
            raise ValueError("URL blocked by SSRF / Security policy")

        from mcp.client.session import ClientSession

        base = mcp_url.rstrip("/")
        http_url = base if base.endswith("/mcp") else f"{base}/mcp"
        tools: list[dict[str, Any]] | None = None
        last_error: Exception | None = None
        for transport in ("streamable_http", "sse"):
            try:
                if transport == "streamable_http":
                    from mcp.client.streamable_http import streamable_http_client

                    ctx = streamable_http_client(http_url)
                else:
                    from mcp.client.sse import sse_client

                    ctx = sse_client(base if base.endswith("/sse") else f"{base}/sse")
                async with ctx as (read, write):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        result = await session.list_tools()
                        tools = [_tool_to_dict(t) for t in result.tools]
                break
            except Exception as e:  # noqa: BLE001 - পরের transport চেষ্টা করা হবে
                last_error = e
                logger.warning(
                    f"MCP {transport} discovery failed for {mcp_url}: {type(e).__name__}: {e}"
                )
        if tools is None:
            logger.error(f"MCP connection error to {mcp_url}: {last_error}")
            raise last_error  # type: ignore[misc]
        return tools

    async def execute_tool(
        self,
        mcp_url: str,
        tool_name: str,
        params: dict[str, Any],
        user: dict[str, Any] | None = None,
    ) -> Any:
        """
        Executes a tool on a remote MCP server.

        AUD-3.2/3.4 (P0): MCP tool invocations now pass the canonical tool
        policy gateway (identity/tenant/role/risk + audit), and ``params``
        must be a JSON-serializable mapping of scalar/list/dict values
        (validated before the network call).
        """
        if not MCPSecurityGuard.is_safe_url(mcp_url, enforce_https=self.enforce_https):
            raise ValueError("URL blocked by SSRF / Security policy")

        # AUD-3.4: basic argument validation — reject non-mapping payloads and
        # values that cannot be serialized (prevents ambiguous/abusive calls).
        if not isinstance(params, dict):
            raise ValueError("MCP tool params must be a JSON object (dict)")
        try:
            import json as _json

            _json.dumps(params)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"MCP tool params are not JSON-serializable: {exc}") from exc

        # AUD-3.2/3.3: canonical policy decision before any side effect.
        from core.security.tool_gateway import tool_policy_gateway

        await tool_policy_gateway.enforce(
            tool_name=f"mcp.{tool_name}",
            user=user,
            risk="medium",  # remote tools default to medium; unregistered callers require identity
        )

        # বাংলা (audit Cat7 P1): guessed REST ``POST /mcp/tools/{name}/execute``
        # বাদ — official SDK দিয়ে সত্যিকারের session.call_tool()। ফলাফলের
        # structured content থাকলে সেটাই ফেরত, নইলে text content list।
        from mcp.client.session import ClientSession

        base = mcp_url.rstrip("/")
        http_url = base if base.endswith("/mcp") else f"{base}/mcp"
        try:
            from mcp.client.streamable_http import streamable_http_client

            async with streamable_http_client(http_url) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    result = await session.call_tool(tool_name, params)
            structured = getattr(result, "structuredContent", None)
            if structured is not None:
                return structured
            return [
                {"type": getattr(c, "type", type(c).__name__), "text": getattr(c, "text", str(c))}
                for c in (getattr(result, "content", None) or [])
            ]
        except Exception as e:
            logger.error(f"Failed to execute MCP tool {tool_name} at {mcp_url}: {e}")
            raise

    async def discover_tools(self, domain: str) -> list[str]:
        """
        Discovers tools across all configured MCP servers that match the given domain (tag).
        Falls back to default tools if discovery fails.
        """
        discovered = []
        for url in getattr(settings, "mcp_server_urls", []):
            try:
                tools = await self.connect_and_discover(url)
                for t in tools:
                    if domain in t.get("tags", []):
                        discovered.append(t.get("name"))
            except Exception as e:
                logger.warning(f"Error discovering tools from {url}: {e}")

        if not discovered:
            if domain == "research_analysis":
                discovered = ["web_search"]
            elif domain == "code_generation":
                discovered = ["code_generator"]

        return discovered


class ControlTowerClient:
    """Client for the SupremeAI MCP Control Tower (Native MCP SDK)."""

    def __init__(self, use_sse: bool = False):
        self.use_sse = use_sse
        self._session = None
        self._exit_stack = None
        self._client_ctx = None

    async def connect(self):
        """Connect to the MCP Control Tower."""
        import contextlib
        import os

        from mcp import StdioServerParameters
        from mcp.client.session import ClientSession
        from mcp.client.stdio import stdio_client

        self._exit_stack = contextlib.AsyncExitStack()

        if self.use_sse:
            url = os.environ.get("RENDER_MCP_URL") or os.environ.get("MCP_TOWER_URL", "")
            if not url:
                from core.config import settings

                if settings.env == "local":
                    url = "http://localhost:3771"  # is_local()
                else:
                    raise ValueError("RENDER_MCP_URL must be set in production environments.")
            tower_url = url.rstrip("/")
            if not tower_url.endswith("/mcp"):
                tower_url = tower_url + "/mcp"
            # Optional API Key if control tower is secured
            api_key = os.environ.get("MCP_API_KEY", "") or os.environ.get("MCP_TOWER_TOKEN", "")
            headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}

            # Prefer Streamable HTTP (Tower's native transport); fall back to SSE.
            try:
                import httpx
                from mcp.client.streamable_http import streamable_http_client

                http_client = httpx.AsyncClient(headers=headers, timeout=30.0)
                await self._exit_stack.enter_async_context(http_client)

                logger.info(f"Connecting to MCP Control Tower (Streamable HTTP) at {tower_url}")
                self._client_ctx = streamable_http_client(tower_url, http_client=http_client)
            except Exception as exc:
                logger.warning(f"Streamable HTTP unavailable ({type(exc).__name__}); falling back to SSE")
                from mcp.client.sse import sse_client

                logger.info(f"Connecting to MCP Control Tower (SSE) at {tower_url}")
                self._client_ctx = sse_client(tower_url, headers=headers)
        else:
            # Local Stdio Connection (Assumes running in the same codebase)
            script_path = os.path.join(
                os.path.dirname(__file__), "../../infrastructure/mcp-control-plane/src/index.ts"
            )
            logger.info(f"Connecting to MCP Control Tower (STDIO) via tsx {script_path}")

            server_params = StdioServerParameters(
                command="npx", args=["tsx", script_path], env=os.environ.copy()
            )
            self._client_ctx = stdio_client(server_params)

        # Enter the client context and initialize session
        read, write = await self._exit_stack.enter_async_context(self._client_ctx)
        self._session = await self._exit_stack.enter_async_context(ClientSession(read, write))

        await self._session.initialize()
        logger.info("✅ MCP Control Tower Connected & Initialized")

    async def disconnect(self):
        """Disconnect from the MCP Control Tower."""
        if self._exit_stack:
            await self._exit_stack.aclose()
            logger.info("🔌 MCP Control Tower Disconnected")

    async def call_tool(self, name: str, arguments: dict) -> Any:
        """Call a specific tool on the Control Tower.

        বাংলা (M06 P-A ৮/৮ RunType adoption): প্রতিটি MCP কল ক্যানোনিকাল
        ``run_type="mcp"`` রান হিসেবেও পর্যবেক্ষিত (flag-gated, best-effort)।
        connection-অনুপস্থিতির RuntimeError আগের মতোই ছড়ায় — রান সেটাকেই
        FAILED-হিসেবে রেকর্ড করে (সত্য প্রতিফলন)।
        """
        from core.runs.run_scope import observe_run

        async with observe_run(
            run_type="mcp",
            title=f"mcp:{name}",
            source_type="mcp",
            source_ref=name,
        ):
            if not self._session:
                raise RuntimeError("Not connected to MCP Control Tower")

            logger.info(f"Calling MCP Tool '{name}' with args: {arguments}")
            result = await self._session.call_tool(name, arguments)
            return result


# Global singleton instance (can be used throughout the backend)
control_tower = ControlTowerClient(use_sse=True)  # Use SSE by default for cross-service
