/**
 * বাংলা (P1): save-এর পাশে Workers AI embedding ও search-এ query embedding
 * চুক্তি লক করে। কনফিগ/ফেলবল হলে save-এও vector থাকে, নাহলে FTS পথে
 * পরিণত হয় — কিন্তু save বা search ভাঙে না।
 */
import { describe, expect, it, vi } from 'vitest';

import { createEdgeGatewayApp } from '../app';

const USER_ID = '22222222-3333-4444-8555-666666666666';
const TOKEN = 'smcp_testtoken1234567890';
const CONTENT = 'User prefers Bengali architecture summaries';
const ROWS = [
  {
    id: '33333333-4444-4555-8666-777777777777',
    content: 'User prefers Bengali architecture summaries',
    kind: 'preference',
    source_type: 'chatgpt',
    source_ref: null,
    created_by: 'user',
    status: 'confirmed',
    created_at: '2026-11-29T00:00:00Z',
    updated_at: '2026-11-29T00:00:00Z',
  },
];

interface Capture {
  workerTexts: string[][];
  insertBodies: Array<Array<Record<string, unknown>>>;
  rpcBodies: Array<Record<string, unknown>>;
}

function makeFetch(opts: { cf: boolean; failWorkers?: boolean }): {
  fetchImpl: typeof fetch;
  capture: Capture;
} {
  const capture: Capture = { workerTexts: [], insertBodies: [], rpcBodies: [] };
  const mockFetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.includes('/ai/run/')) {
      const body = JSON.parse(String(init?.body || '{}')) as { text: string[] };
      capture.workerTexts.push(body.text);
      if (opts.failWorkers) return new Response('workers ai unavailable', { status: 502 });
      const vectors = body.text.map(() => new Array(384).fill(0.1));
      return Response.json({ result: { data: vectors } });
    }
    if (url.includes('/api/v1/auth/me')) {
      return new Response(
        JSON.stringify({ email: 'dev@supremeai.bd', user_id: USER_ID, is_guest: false }),
        { status: 200 }
      );
    }
    if (url.includes('/rest/v1/rpc/match_memories')) {
      capture.rpcBodies.push(JSON.parse(String(init?.body || '{}')) as Record<string, unknown>);
      return new Response(JSON.stringify(ROWS), { status: 200 });
    }
    if (url.includes('/rest/v1/memories')) {
      if (init?.method === 'POST') {
        capture.insertBodies.push(JSON.parse(String(init?.body || '[]')) as Array<
          Record<string, unknown>
        >);
        return new Response(JSON.stringify(ROWS), { status: 201 });
      }
      if (url.includes('select=content')) {
        // dedupe pre-check: empty set so the fixture content is not skipped
        return new Response('[]', { status: 200 });
      }
      return new Response(JSON.stringify(ROWS), { status: 200 });
    }
    if (url.includes('/rest/v1/mcp_clients')) {
      if (url.includes('token_hash=')) {
        return new Response(
          JSON.stringify([
            {
              id: '44444444-5555-4666-8777-888888888888',
              tenant_id: USER_ID,
              name: 'Test Client',
              provider: 'chatgpt',
              status: 'active',
            },
          ]),
          { status: 200 }
        );
      }
      return new Response(JSON.stringify([]), { status: 200 });
    }
    if (url.includes('/rest/v1/mcp_tenants')) {
      return new Response(JSON.stringify([]), { status: 200 });
    }
    return new Response('[]', { status: 200 });
  });
  return { fetchImpl: mockFetch as unknown as typeof fetch, capture };
}

const BASE_ENV = {
  SUPABASE_URL: 'https://mock-proj.supabase.co',
  SUPABASE_SERVICE_ROLE_KEY: 'mock-srv-role',
};

function envWith(cf: boolean): Record<string, string> {
  return {
    ...BASE_ENV,
    ...(cf ? { CF_ACCOUNT_ID: 'mock-account', CF_API_TOKEN: 'mock-token' } : {}),
  };
}

async function callTool(
  fetchImpl: typeof fetch,
  method: 'save_memory' | 'search_memories',
  args: Record<string, unknown>,
  env: Record<string, string>
) {
  const app = createEdgeGatewayApp({ fetch: fetchImpl });
  return app.request(
    'https://edge.supremeai.bd/api/mcp/memory',
    {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Mcp-Session-Id': 'test-session',
        Authorization: `Bearer ${TOKEN}`,
      },
      body: JSON.stringify({
        jsonrpc: '2.0',
        id: 7,
        method: 'tools/call',
        params: { name: method, arguments: args },
      }),
    },
    env
  );
}

describe('mcpMemory save-path embedding (P1)', () => {
  it('stores a 384-d embedding on save and sends the query embedding to match_memories', async () => {
    const { fetchImpl, capture } = makeFetch({ cf: true });
    const saved = await callTool(fetchImpl, 'save_memory', { content: CONTENT, kind: 'preference' }, envWith(true));
    expect(saved.status).toBe(200);
    expect(capture.insertBodies).toHaveLength(1);
    const row = capture.insertBodies[0][0];
    expect(row.content).toBe(CONTENT);
    expect(Array.isArray(row.embedding)).toBe(true);
    expect(row.embedding).toHaveLength(384);
    expect(capture.workerTexts.flat()).toContain(CONTENT);

    const searched = await callTool(
      fetchImpl,
      'search_memories',
      { query: 'Bengali preferences' },
      envWith(true)
    );
    expect(searched.status).toBe(200);
    expect(capture.rpcBodies).toHaveLength(1);
    expect(Array.isArray(capture.rpcBodies[0].query_embedding)).toBe(true);
    expect(capture.rpcBodies[0].query_embedding).toHaveLength(384);
    expect(capture.rpcBodies[0].query_text).toBe('bengali preferences');
  });

  it('falls back to FTS-only when Workers AI is not configured', async () => {
    const { fetchImpl, capture } = makeFetch({ cf: false });
    const saved = await callTool(
      fetchImpl,
      'save_memory',
      { content: CONTENT, kind: 'preference' },
      envWith(false)
    );
    expect(saved.status).toBe(200);
    expect(capture.insertBodies).toHaveLength(1);
    expect(capture.insertBodies[0][0].embedding).toBeUndefined();

    const searched = await callTool(
      fetchImpl,
      'search_memories',
      { query: 'Bengali preferences' },
      envWith(false)
    );
    expect(searched.status).toBe(200);
    expect(capture.rpcBodies).toHaveLength(1);
    expect(capture.rpcBodies[0].query_embedding).toBeNull();
  });

  it('still saves without embeddings when Workers AI fails', async () => {
    const { fetchImpl, capture } = makeFetch({ cf: true, failWorkers: true });
    const saved = await callTool(
      fetchImpl,
      'save_memory',
      { content: CONTENT, kind: 'preference' },
      envWith(true)
    );
    expect(saved.status).toBe(200);
    expect(capture.insertBodies).toHaveLength(1);
    expect(capture.insertBodies[0][0].embedding).toBeUndefined();

    const searched = await callTool(
      fetchImpl,
      'search_memories',
      { query: 'Bengali preferences' },
      envWith(true)
    );
    expect(searched.status).toBe(200);
    expect(capture.rpcBodies[0].query_embedding).toBeNull();
  });
});