/**
 * Unit tests for Blue-Green slot resolver and standby-aware health aggregation.
 */
import assert from "node:assert/strict";
import { resolveSlotStatesFromPointers } from "./src/registry/slot.resolver.js";
import { computeOverallHealthStatus } from "./src/health/engine.js";
import type { ProviderAccount } from "./src/registry/account.registry.js";

const MOCK_ACCOUNTS: ProviderAccount[] = [
  {
    id: "render-api",
    provider: "render",
    displayName: "Render API Blue",
    role: "gateway-api-blue",
    environment: "production",
    capabilities: ["health"],
    apiKeyRef: "RENDER_API_KEY_5",
    url: "https://supremeai-api-ulw0.onrender.com",
    available: true,
    slotGroup: "api",
    slotColor: "blue",
  },
  {
    id: "render-primary",
    provider: "render",
    displayName: "Render API Green",
    role: "core-api-green",
    environment: "production",
    capabilities: ["health"],
    apiKeyRef: "RENDER_API_KEY_1",
    url: "https://supremeai-primary-node-5xso.onrender.com",
    available: true,
    slotGroup: "api",
    slotColor: "green",
  },
  {
    id: "render-worker",
    provider: "render",
    displayName: "Render Worker Blue",
    role: "async-worker-blue",
    environment: "production",
    capabilities: ["health"],
    apiKeyRef: "RENDER_API_KEY_2",
    url: "https://supremeai-worker-node.onrender.com",
    available: true,
    slotGroup: "worker",
    slotColor: "blue",
  },
  {
    id: "render-scraper",
    provider: "render",
    displayName: "Render Worker Green",
    role: "async-worker-green",
    environment: "production",
    capabilities: ["health"],
    apiKeyRef: "RENDER_API_KEY_3",
    url: "https://supremeai-scraper-node.onrender.com",
    available: true,
    slotGroup: "worker",
    slotColor: "green",
  },
  {
    id: "render-mcp",
    provider: "render",
    displayName: "Render MCP Blue",
    role: "mcp-control-blue",
    environment: "production",
    capabilities: ["health"],
    apiKeyRef: "RENDER_API_KEY_PAYKARI",
    url: "https://supremeai-mcp-tower-live.onrender.com",
    available: true,
    slotGroup: "mcp",
    slotColor: "blue",
  },
  {
    id: "render-mcp-green",
    provider: "render",
    displayName: "Render MCP Green",
    role: "mcp-control-green",
    environment: "production",
    capabilities: ["health"],
    apiKeyRef: "RENDER_API_KEY_4",
    url: "https://mcp-green-standby.example.com",
    available: true,
    slotGroup: "mcp",
    slotColor: "green",
  },
  {
    id: "render-brain",
    provider: "render",
    displayName: "Render Brain",
    role: "micro-ai-brain",
    environment: "production",
    capabilities: ["health"],
    apiKeyRef: "RENDER_API_KEY_6",
    url: "https://supremeai-tiny-brain.onrender.com",
    available: true,
    slotGroup: "standalone",
    slotColor: "standalone",
  },
  {
    id: "render-browser",
    provider: "render",
    displayName: "Render Browser",
    role: "live-browser-node",
    environment: "production",
    capabilities: ["health"],
    apiKeyRef: "RENDER_API_KEY_7",
    url: "https://supremeai-browser-live-4wp8.onrender.com",
    available: true,
    slotGroup: "standalone",
    slotColor: "standalone",
  },
];

// 1. Blue pointer -> blue active, green standby
{
  const r = resolveSlotStatesFromPointers(MOCK_ACCOUNTS, {
    ACTIVE_API_BACKEND: "https://supremeai-api-ulw0.onrender.com/",
    ACTIVE_WORKER_BACKEND: "https://supremeai-worker-node.onrender.com",
    ACTIVE_MCP_BACKEND: "https://supremeai-mcp-tower-live.onrender.com",
  });
  assert.equal(r.states["render-api"], "active");
  assert.equal(r.states["render-primary"], "standby");
  assert.equal(r.states["render-brain"], "standalone");
  assert.equal(r.states["render-browser"], "standalone");
}

// 2. Green pointer -> green active, blue standby
{
  const r = resolveSlotStatesFromPointers(MOCK_ACCOUNTS, {
    ACTIVE_API_BACKEND: "https://supremeai-primary-node-5xso.onrender.com",
    ACTIVE_WORKER_BACKEND: "https://supremeai-scraper-node.onrender.com",
    ACTIVE_MCP_BACKEND: "https://mcp-green-standby.example.com",
  });
  assert.equal(r.states["render-primary"], "active");
  assert.equal(r.states["render-api"], "standby");
  assert.equal(r.states["render-scraper"], "active");
  assert.equal(r.states["render-worker"], "standby");
}

// 3. Missing pointer (null) -> default blue active
{
  const r = resolveSlotStatesFromPointers(MOCK_ACCOUNTS, {
    ACTIVE_API_BACKEND: null,
    ACTIVE_WORKER_BACKEND: null,
    ACTIVE_MCP_BACKEND: null,
  });
  assert.equal(r.states["render-api"], "active");
  assert.equal(r.states["render-primary"], "standby");
}

// 4. Unknown pointer URL -> fail-closed unknown
{
  const r = resolveSlotStatesFromPointers(MOCK_ACCOUNTS, {
    ACTIVE_API_BACKEND: "https://evil-or-stale.onrender.com",
    ACTIVE_WORKER_BACKEND: undefined,
    ACTIVE_MCP_BACKEND: undefined,
  });
  assert.equal(r.states["render-api"], "unknown");
  assert.equal(r.states["render-primary"], "unknown");
  assert.equal(r.states["render-worker"], "unknown");
  assert.equal(r.states["render-scraper"], "unknown");
}

// 5. Health policy: standby down stays healthy; active down -> down
{
  const states = { "render-api": "active", "render-primary": "standby", "render-brain": "standalone" } as const;
  assert.equal(
    computeOverallHealthStatus(
      { "render-api": { status: "healthy" }, "render-primary": { status: "down" }, "render-brain": { status: "healthy" } },
      states,
    ),
    "healthy",
  );
  assert.equal(
    computeOverallHealthStatus(
      { "render-api": { status: "down" }, "render-primary": { status: "healthy" }, "render-brain": { status: "healthy" } },
      states,
    ),
    "down",
  );
}

console.log("test_slot_resolver: ALL 5 ASSERTION GROUPS PASSED");
