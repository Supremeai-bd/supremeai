# Bridge System

<cite>
**Referenced Files in This Document**
- [README.md](../../README.md)
- [core/mcp_runtime/mcp_client.py](../../apps/core/mcp_runtime/mcp_client.py)
- [core/brain/mcp_client.py](../../apps/core/brain/mcp_client.py)
- [core/api/routes/mcp_tower.py](../../apps/core/api/routes/mcp_tower.py)
- [core/mcp_runtime/mcp_policy.py](../../apps/core/mcp_runtime/mcp_policy.py)
- [core/mcp_runtime/mcp_allowlist.py](../../apps/core/mcp_runtime/mcp_allowlist.py)
- [tests/specs/tower/tool_consolidation_reference.py](../../tests/specs/tower/tool_consolidation_reference.py)
</cite>

## Introduction (MCP Bridge)
This document explains the MCP bridge system that enables external agent communication with SupremeAI’s internal orchestration and work queue. It covers:
- Bridge architecture and message translation layers
- Protocol adapters for JSON-RPC 2.0, Streamable HTTP, and SSE
- Work queue management, task coordination, and state synchronization
- Client integration patterns, connection pooling, and retry strategies
- Configuration, routing, error handling, performance, throughput, and monitoring

The bridge is a set of clients, servers, policy gates, and tower proxies that translate between external MCP tool calls and internal platform operations such as work queue inspection, work order management, and service telemetry.

**Section sources**
- [README.md:16-20](../../README.md#L16-L20)

## Project Structure
The bridge spans several modules:
- Control Tower client (Streamable HTTP/SSE/stdio)
- External MCP server client (spawned processes)
- API proxy to the Control Tower
- Worker MCP channel exposing core tools
- Policy engine and allowlist for safe execution
- Tests validating rename epochs, honesty floors, and watchdog behavior

```mermaid
graph TB
subgraph "Clients"
C1["ControlTowerClient<br/>core/mcp_runtime/mcp_client.py"]
C2["MCPClient (spawned)<br/>core/brain/mcp_client.py"]
end
subgraph "Bridge Surface"
R1["/api/mcp-tower/*<br/>core/api/routes/mcp_tower.py"]
end
subgraph "Policy & Safety"
P1["PolicyEngine<br/>core/mcp_runtime/mcp_policy.py"]
A1["MCPAllowlist<br/>core/mcp_runtime/mcp_allowlist.py"]
end
subgraph "External"
T1["MCP Control Tower<br/>Streamable HTTP /SSE"]
E1["External MCP Servers"]
end
C1 --> T1
C2 --> E1
R1 --> T1
C2 --> A1
C1 --> P1
```

**Diagram sources**
- [core/mcp_runtime/mcp_client.py:128-231](../../apps/core/mcp_runtime/mcp_client.py#L128-L231)
- [core/brain/mcp_client.py:23-162](../../apps/core/brain/mcp_client.py#L23-L162)
- [core/api/routes/mcp_tower.py:31-117](../../apps/core/api/routes/mcp_tower.py#L31-L117)
- [core/mcp_runtime/mcp_policy.py:121-218](../../apps/core/mcp_runtime/mcp_policy.py#L121-L218)
- [core/mcp_runtime/mcp_allowlist.py:216-237](../../apps/core/mcp_runtime/mcp_allowlist.py#L216-L237)

**Section sources**
- See Diagram sources above.

## Core Components
- ControlTowerClient: Connects to the MCP Control Tower using Streamable HTTP or SSE; wraps session lifecycle and tool calls; logs runs via observe_run.
- MCPClient (spawned): Manages subprocess-based MCP servers, enforces per-server allowlists at call time, and handles idle cleanup.
- MCP Tower Proxy (/api/mcp-tower): Proxies browser requests to the Tower, initializes sessions, parses SSE/JSON, maps service telemetry, and streams health updates.
- PolicyEngine and RiskEngine: Map tool names to provider/action risk levels and decide ALLOW vs REQUIRE_APPROVAL vs DENY.
- MCPAllowlist: Whitelists servers and their allowed tools; used by spawned MCPClient at runtime.

Key responsibilities:
- Translation between external MCP tool names and internal platform operations
- Safe execution through policy and allowlist checks
- Robust transport handling (HTTP, SSE, stdio)
- Telemetry exposure and streaming

**Section sources**
- See Diagram sources above.

## Architecture Overview
The bridge composes multiple layers:
- Client layer: ControlTowerClient and spawned MCPClient
- Transport layer: Streamable HTTP, SSE, stdio, and JSON-RPC 2.0 over pipes
- Policy layer: RiskEngine + PolicyEngine and MCPAllowlist
- Tower proxy: /api/mcp-tower routes bridging browser to Tower

```mermaid
sequenceDiagram
participant Browser as "Browser"
participant API as "/api/mcp-tower (FastAPI)"
participant Tower as "MCP Control Tower"
participant Client as "ControlTowerClient"
Browser->>API : GET /api/mcp-tower/services
API->>Tower : POST /mcp initialize
Tower-->>API : mcp-session-id
API->>Tower : POST /mcp notifications/initialized
API->>Tower : POST /mcp tools/call(system_health)
Tower-->>API : SSE/JSON result
API-->>Browser : {services}
```

**Diagram sources**
- [core/api/routes/mcp_tower.py:46-117](../../apps/core/api/routes/mcp_tower.py#L46-L117)
- [core/mcp_runtime/mcp_client.py:137-198](../../apps/core/mcp_runtime/mcp_client.py#L137-L198)

**Section sources**
- [core/api/routes/mcp_tower.py:31-117](../../apps/core/api/routes/mcp_tower.py#L31-L117)
- [core/mcp_runtime/mcp_client.py:128-231](../../apps/core/mcp_runtime/mcp_client.py#L128-L231)

## Detailed Component Analysis

### ControlTowerClient (Streamable HTTP/SSE/stdio)
- Establishes a session with the Control Tower using Streamable HTTP when available, falling back to SSE; supports local stdio mode.
- Wraps each tool call with observability via observe_run.
- Handles Authorization headers from environment variables.

```mermaid
classDiagram
class ControlTowerClient {
-bool use_sse
-session _session
-AsyncExitStack _exit_stack
-client_ctx _client_ctx
+connect()
+disconnect()
+call_tool(name, arguments) Any
}
```

**Diagram sources**
- [core/mcp_runtime/mcp_client.py:128-231](../../apps/core/mcp_runtime/mcp_client.py#L128-L231)

**Section sources**
- [core/mcp_runtime/mcp_client.py:128-231](../../apps/core/mcp_runtime/mcp_client.py#L128-L231)

### Spawned MCPClient (Process Pooling and Allowlist Enforcement)
- Spawns external MCP servers as subprocesses, manages lifecycle, and serializes JSON-RPC messages.
- Enforces per-server allowlist at call time; returns structured denial if tool not permitted.
- Performs idle cleanup after inactivity.

```mermaid
flowchart TD
Start(["call_tool(name, arguments)"]) --> CheckAllowlist{"Server in allowlist?"}
CheckAllowlist --> |Yes| VerifyTool["MCPAllowlist.allowed_tools(server, [name])"]
VerifyTool --> Allowed{"Allowed?"}
Allowed --> |No| ReturnDenied["Return {error, denied, allowlist_denied}"]
Allowed --> |Yes| EnsureConnected["connect()"]
CheckAllowlist --> |No| EnsureConnected
EnsureConnected --> WriteRequest["Write JSON-RPC tools/call"]
WriteRequest --> ReadResponse["Read response line"]
ReadResponse --> ParseOK{"Valid JSON?"}
ParseOK --> |No| HandleError["Log error, return {error}"]
ParseOK --> |Yes| ReturnResult["Return result"]
ReturnResult --> IdleCleanup["Idle timeout? terminate()"]
HandleError --> IdleCleanup
ReturnDenied --> End(["Exit"])
IdleCleanup --> End
```

**Diagram sources**
- [core/brain/mcp_client.py:107-158](../../apps/core/brain/mcp_client.py#L107-L158)
- [core/mcp_runtime/mcp_allowlist.py:216-237](../../apps/core/mcp_runtime/mcp_allowlist.py#L216-L237)

**Section sources**
- [core/brain/mcp_client.py:23-162](../../apps/core/brain/mcp_client.py#L23-L162)
- [core/mcp_runtime/mcp_allowlist.py:216-237](../../apps/core/mcp_runtime/mcp_allowlist.py#L216-L237)

### MCP Tower Proxy (/api/mcp-tower)
- Initializes Tower sessions, forwards tool calls, and parses both SSE and JSON responses.
- Maps Tower service telemetry into a normalized shape for the frontend.
- Streams periodic health updates via SSE.

```mermaid
sequenceDiagram
participant FE as "Frontend"
participant Router as "FastAPI Router"
participant HTTP as "httpx.AsyncClient"
participant Tower as "MCP Control Tower"
FE->>Router : GET /api/mcp-tower/services
Router->>HTTP : POST /mcp initialize
HTTP-->>Router : mcp-session-id
Router->>HTTP : POST /mcp notifications/initialized
Router->>HTTP : POST /mcp tools/call(system_health)
HTTP-->>Router : SSE/JSON payload
Router->>Router : parse content[0].text JSON
Router-->>FE : {services}
```

**Diagram sources**
- [core/api/routes/mcp_tower.py:46-117](../../apps/core/api/routes/mcp_tower.py#L46-L117)

**Section sources**
- [core/api/routes/mcp_tower.py:31-117](../../apps/core/api/routes/mcp_tower.py#L31-L117)

### Policy Engine and Risk Engine
- Maps tool names to provider/action pairs and evaluates risk levels (R0–R6).
- Decides ALLOW vs REQUIRE_APPROVAL vs DENY based on risk level.
- Provides quick allow check utilities.

```mermaid
flowchart TD
Start(["evaluate_tool(tool_name)"]) --> Lookup["Lookup TOOL_PROVIDER_ACTION"]
Lookup --> ProviderAction{"Found?"}
ProviderAction --> |No| Unknown["Use ('unknown','unknown')"]
ProviderAction --> |Yes| UsePA["Use (provider, action)"]
Unknown --> EvaluateRisk["RiskEngine.evaluate(provider, action)"]
UsePA --> EvaluateRisk
EvaluateRisk --> Decision["PolicyEngine.decide(risk_level)"]
Decision --> Return(["(decision, risk_level)"])
```

**Diagram sources**
- [core/mcp_runtime/mcp_policy.py:121-218](../../apps/core/mcp_runtime/mcp_policy.py#L121-L218)

**Section sources**
- [core/mcp_runtime/mcp_policy.py:121-218](../../apps/core/mcp_runtime/mcp_policy.py#L121-L218)

### Tool Name Epochs and Rename Waves
- The bridge must tolerate oscillating tool names across deploys (e.g., bridge.work_queue vs bridge_work_queue).
- Call sites try documented spellings in order and fail closed on the last error.
- Consolidation reference documents legacy-to-current mappings.

```mermaid
flowchart TD
Start(["Call bridge queue tool"]) --> TryFirst["Try 'bridge.work_queue'"]
TryFirst --> FirstOk{"Success?"}
FirstOk --> |Yes| ReturnFirst["Return result"]
FirstOk --> |No| TrySecond["Try 'bridge_work_queue'"]
TrySecond --> SecondOk{"Success?"}
SecondOk --> |Yes| ReturnSecond["Return result"]
SecondOk --> |No| FailClosed["Raise last error (fail-closed)"]
```

**Diagram sources**
- [tests/specs/tower/tool_consolidation_reference.py:40-62](../../tests/specs/tower/tool_consolidation_reference.py#L40-L62)

**Section sources**
- [tests/specs/tower/tool_consolidation_reference.py:40-62](../../tests/specs/tower/tool_consolidation_reference.py#L40-L62)

## Dependency Analysis
- ControlTowerClient depends on the official MCP SDK transports and httpx for Streamable HTTP fallback.
- Spawned MCPClient depends on MCPAllowlist for runtime enforcement.
- /api/mcp-tower routes depend on httpx and environment configuration for Tower URL/token.
- PolicyEngine/RiskEngine provide centralized governance for tool execution decisions.

```mermaid
graph LR
MCTC["ControlTowerClient"] --> SDK["MCP SDK transports"]
MCTC --> HTTPX["httpx"]
SMCP["Spawned MCPClient"] --> ALLOW["MCPAllowlist"]
ROUTE["/api/mcp-tower"] --> HTTPX
ROUTE --> TOWER["MCP Control Tower"]
POL["PolicyEngine/RiskEngine"] --> TOOLS["Tool → Provider/Action map"]
```

**Diagram sources**
- [core/mcp_runtime/mcp_client.py:128-231](../../apps/core/mcp_runtime/mcp_client.py#L128-L231)
- [core/brain/mcp_client.py:23-162](../../apps/core/brain/mcp_client.py#L23-L162)
- [core/api/routes/mcp_tower.py:31-117](../../apps/core/api/routes/mcp_tower.py#L31-L117)
- [core/mcp_runtime/mcp_policy.py:121-218](../../apps/core/mcp_runtime/mcp_policy.py#L121-L218)

**Section sources**
- [core/mcp_runtime/mcp_client.py:128-231](../../apps/core/mcp_runtime/mcp_client.py#L128-L231)
- [core/brain/mcp_client.py:23-162](../../apps/core/brain/mcp_client.py#L23-L162)
- [core/api/routes/mcp_tower.py:31-117](../../apps/core/api/routes/mcp_tower.py#L31-L117)
- [core/mcp_runtime/mcp_policy.py:121-218](../../apps/core/mcp_runtime/mcp_policy.py#L121-L218)

## Performance Considerations
- Connection reuse:
  - ControlTowerClient uses an AsyncExitStack to manage httpx sessions and MCP client contexts; prefer reusing sessions where possible.
  - Spawned MCPClient maintains a single process per server and performs idle cleanup to avoid resource leaks.
- Timeouts:
  - Tower proxy and ControlTowerClient set explicit timeouts for HTTP calls; tune based on expected latency.
- Throughput:
  - Stream SSE updates from /api/mcp-tower/stream to reduce polling overhead.
  - Batch tool discovery and cache results where feasible.
- Observability:
  - Wrap tool calls with observe_run to capture run metadata and traceability.

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and resolutions:
- Unreachable Tower:
  - The proxy returns 502 with details when Tower is unreachable; verify MCP_TOWER_URL/MCP_TOWER_TOKEN and network connectivity.
- Tool name epoch mismatch:
  - If a tool name changed during deploy waves, callers should try all documented spellings; tests assert first-live-wins and fail-closed behavior.
- Allowlist denial:
  - Spawned MCPClient returns structured denial when a tool is not whitelisted for the server; update MCPAllowlist or adjust requested tool list.
- Honesty floor for queue probing:
  - When Tower is reachable but returns unexpected shapes, ensure parsing of content[0].text and handle windowTruncated/nextStep fields.

Operational tips:
- Validate environment variables for Tower URL and tokens.
- Inspect SSE payloads and JSON envelope shapes for errors.
- Use tests as contracts for expected behaviors (rename epochs, honesty floor, watchdog behavior).

**Section sources**
- [core/api/routes/mcp_tower.py:46-117](../../apps/core/api/routes/mcp_tower.py#L46-L117)
- [core/brain/mcp_client.py:107-158](../../apps/core/brain/mcp_client.py#L107-L158)

## Conclusion
The MCP bridge integrates external agents with SupremeAI’s internal systems through robust clients, protocol adapters, policy enforcement, and a Tower proxy. It ensures safe execution via allowlists and risk evaluation, tolerates tool name changes across deploys, and exposes reliable telemetry. For high-throughput operations, leverage SSE streaming, session reuse, and careful timeout tuning while maintaining observability and fail-closed guarantees.

[No sources needed since this section summarizes without analyzing specific files]