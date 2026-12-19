/**
 * Shared fetch-stub & RequestContext helper for mcp-control-plane unit tests.
 */
import { RequestContextStore, type RequestContext, type UserRole } from "./src/policy/auth.context.js";

export interface RecordedRequest {
  url: string;
  method?: string;
  body?: string;
}

export type FetchResponder = (req: RecordedRequest) => {
  status: number;
  body: unknown;
  /** Optional response headers (e.g. `location` for redirect:manual tests). */
  headers?: Record<string, string>;
};

export function installFetchStub(defaultBody: unknown = {}): {
  recorded: RecordedRequest[];
  setResponder: (fn: FetchResponder) => void;
} {
  const recorded: RecordedRequest[] = [];
  let responder: FetchResponder = () => ({ status: 200, body: defaultBody });

  (globalThis as { fetch: typeof fetch }).fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const req: RecordedRequest = {
      url: String(input),
      method: init?.method ?? "GET",
      body: typeof init?.body === "string" ? init.body : undefined,
    };
    recorded.push(req);
    const res = responder(req);
    return new Response(typeof res.body === "string" ? res.body : JSON.stringify(res.body), {
      status: res.status,
      headers: { "Content-Type": "application/json", ...res.headers },
    }) as unknown as Response;
  }) as typeof fetch;

  return {
    recorded,
    setResponder: (fn: FetchResponder) => {
      responder = fn;
    },
  };
}

export const runAs = <T>(role: UserRole, fn: () => Promise<T>): Promise<T> =>
  RequestContextStore.run({ role, authenticated: true } as RequestContext, fn);
