/**
 * বাংলা (২০২৬-১২-২৯ audit Cat9 P2): ``search_memories`` এখন Supabase
 * ``match_memories`` hybrid RPC (vector + FTS + recency) ডাকে — আগে শুধু
 * substring গুনত। এই টেস্ট RPC-প্রথম পথ ও ব্যর্থতায় substring fallback
 * দুটোই লক করে।
 */
import { describe, expect, it, vi } from 'vitest';

import { createEdgeGatewayApp } from '../app';

const USER_ID = '22222222-3333-4444-8555-666666666666';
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

function makeFetch(rpcShouldFail: boolean) {
  const rpcBodies: Array<Record<string, unknown>> = [];
  const mockFetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.endsWith('/api/v1/auth/me')) {
      return new Response(
        JSON.stringify({ email: 'dev@supremeai.bd', user_id: USER_ID, is_guest: false }),
        { status: 200 }
      );
    }
    if (url.includes('/rest/v1/rpc/match_memories')) {
      rpcBodies.push(JSON.parse(String(init?.body || '{}')) as Record<string, unknown>);
      if (rpcShouldFail) return new Response('boom', { status: 500 });
      return new Response(JSON.stringify(ROWS), { status: 200 });
    }
    if (url.includes('/rest/v1/memories')) {
      return new Response(JSON.stringify(ROWS), { status: 200 });
    }
    if (url.includes('/rest/v1/mcp_clients')) {
      // authenticateMcpBearerToken: token_hash মিললে tenant ফেরত দেয়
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
    return new Response('[]', { status: 200 });
  });
  return { mockFetch, rpcBodies };
}

const ENV = {
  SUPABASE_URL: 'https://mock-proj.supabase.co',
  SUPABASE_SERVICE_ROLE_KEY: 'mock-srv-role',
};

async function callSearch(rpcShouldFail: boolean) {
  const { mockFetch, rpcBodies } = makeFetch(rpcShouldFail);
  const app = createEdgeGatewayApp({ fetch: mockFetch as unknown as typeof fetch });
  const res = await app.request(
    'https://edge.supremeai.bd/api/mcp/memory',
    {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Mcp-Session-Id': 'test-session',
        Authorization: 'Bearer smcp_testtoken1234567890',
      },
      body: JSON.stringify({
        jsonrpc: '2.0',
        id: 7,
        method: 'tools/call',
        params: { name: 'search_memories', arguments: { query: 'Bengali summaries' } },
      }),
    },
    ENV
  );
  return { res, rpcBodies };
}

describe('search_memories hybrid RPC (audit Cat9 P2)', () => {
  it('calls match_memories RPC first and returns its ranked rows', async () => {
    const { res, rpcBodies } = await callSearch(false);
    expect(res.status).toBe(200);
    const body = (await res.json()) as {
      result: { structuredContent?: { count: number; memories: Array<{ content: string; id: string }> } };
    };
    expect(rpcBodies).toHaveLength(1);
    expect(rpcBodies[0].query_text).toBe('bengali summaries'); // handler lowercase করে পাঠায়
    expect(rpcBodies[0].owner).toBe(USER_ID);
    expect(rpcBodies[0].query_embedding).toBeNull();
    const sc = body.result.structuredContent;
    expect(sc?.count).toBe(1);
    expect(sc?.memories[0].content).toContain('Bengali');
  });

  it('falls back to substring search when the RPC fails', async () => {
    const { res, rpcBodies } = await callSearch(true);
    expect(res.status).toBe(200);
    const body = (await res.json()) as {
      result: { structuredContent?: { count: number; memories: Array<{ content: string }> } };
    };
    expect(rpcBodies).toHaveLength(1); // RPC চেষ্টা করা হয়েছিল
    const sc = body.result.structuredContent;
    expect(sc?.count).toBe(1); // substring fallback-এও ফল পাওয়া গেছে
    expect(sc?.memories[0].content).toContain('Bengali');
  });
});
