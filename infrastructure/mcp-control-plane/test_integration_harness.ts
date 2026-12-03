import { RequestContextStore, type RequestContext } from "./src/policy/auth.context.js";

export type ToolHandler = (args: Record<string, unknown>) => Promise<{
  isError?: boolean;
  content: Array<{ type: string; text: string }>;
}>;

export async function captureTools(
  registerFn: (server: unknown) => Promise<void>,
): Promise<Map<string, ToolHandler>> {
  const handlers = new Map<string, ToolHandler>();
  await registerFn({
    tool(name: string, ...args: unknown[]) {
      handlers.set(name, args[args.length - 1] as ToolHandler);
    },
  });
  return handlers;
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
