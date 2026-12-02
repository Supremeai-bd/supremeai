import { RequestContextStore, type RequestContext } from "./src/policy/auth.context.js";

export type ToolHandler = (args: Record<string, unknown>) => Promise<{
  isError?: boolean;
  content: Array<{ type: string; text: string }>;
}>;

export function captureTools(
  registerFn: (server: unknown) => Promise<void>,
): Promise<Map<string, ToolHandler>> {
  const handlers = new Map<string, ToolHandler>();
  const fakeServer = {
    tool(name: string, ...rest: unknown[]) {
      const handler = rest[rest.length - 1] as ToolHandler;
      handlers.set(name, handler);
    },
  };
  return registerFn(fakeServer).then(() => handlers);
}

export async function withMockFetch(
  mockFetch: typeof fetch,
  run: () => Promise<void>,
): Promise<void> {
  const original = globalThis.fetch;
  globalThis.fetch = mockFetch;
  try {
    await run();
  } finally {
    globalThis.fetch = original;
  }
}

export function jsonResponse(body: unknown, status = 201): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

export const agentCtx: RequestContext = { role: "agent", authenticated: true, tenantBound: false };
export const viewerCtx: RequestContext = { role: "viewer", authenticated: true, tenantBound: false };
export { RequestContextStore };
