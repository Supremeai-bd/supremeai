/**
 * বাংলা মন্তব্য (#2164): এজ এজেন্ট রুটের চুক্তি-সীমা (studio-runtime-spec.json /
 * agentToolContracts.ts) server-side-এ আসলেই প্রয়োগ হয় কি না — সরাসরি API টেস্ট:
 * অতিরিক্ত ইনপুট প্রত্যাখ্যান (413), per-identity rate exhaustion (429 + Retry-After),
 * অননুমোদিত এক্সিকিউশন (401), আর সীমার ভেতরে ইনপুট অক্ষুণ্ণভাবে মডেলে যাওয়া।
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { handleAgentExecuteRequest } from './agentExecute';
import { resetSessionVerifyCache } from '../lib/edgeRuntime';
import { resetAgentExecutionRateLimits } from '../lib/agentRateLimit';
import { AGENT_TOOL_LIMITS } from '../lib/agentToolContracts';

const UPSTREAM = 'https://backend.test';
const ROUTE_URL = 'https://edge.test/api/agent/execute';

interface SessionShape {
  user_id?: string;
  email?: string;
  is_guest?: boolean;
}

function jsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function makeContext(body: unknown, token = 'tok-user-1', envOverride: Record<string, string> = {}) {
  // বাংলা: প্রতিটি কলে নতুন Request — একই Request-এর body দ্বিতীয়বার পড়া যায় না
  const request = new Request(ROUTE_URL, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
    body: JSON.stringify(body),
  });
  return {
    request,
    env: { SUPREMEAI_BACKEND_URL: UPSTREAM, GEMINI_API_KEY: 'test-gemini-key', ...envOverride },
  };
}

/** সেশন যাচাই + Gemini কল — দুটোই global fetch-এ যায়, তাই এক জায়গায় স্টাব। */
function installFetch(session: SessionShape | null, byToken: Record<string, SessionShape> = {}) {
  const geminiBodies: string[] = [];
  const mock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    // বাংলা: স্টাব-রাউটিং URL-এর সাবস্ট্রিং দিয়ে নয়, পার্স করা path/host দিয়ে — ভিন্ন হোস্টের
    // রিকোয়েস্ট এখন আর স্টাবে ঢুকবে না (CodeQL js/incomplete-url-substring-sanitization)
    const target = new URL(url);
    if (target.pathname === '/api/v1/auth/me') {
      // টোকেনভিত্তিক আলাদা পরিচয় (per-identity rate limit যাচাইয়ের জন্য)
      const auth = String((init?.headers as Record<string, string> | undefined)?.Authorization || '');
      const token = auth.replace(/^Bearer\s+/, '');
      const resolved = byToken[token] ?? session;
      return resolved ? jsonResponse(resolved) : jsonResponse({ detail: 'unauthorized' }, 401);
    }
    if (target.hostname === 'generativelanguage.googleapis.com') {
      geminiBodies.push(String(init?.body || ''));
      return jsonResponse({
        candidates: [{ content: { role: 'model', parts: [{ text: 'done' }] } }],
      });
    }
    throw new Error(`unexpected fetch: ${url}`);
  });
  vi.stubGlobal('fetch', mock);
  return { geminiBodies };
}

const VALID_BODY = { prompt: 'summarize the workspace' };
// বাংলা: email ছাড়া সেশন verifyUpstreamSession-এ guest গণ্য হয় (isGuest = !email && role !== 'admin')
const USER_1: SessionShape = { user_id: 'user-1', email: 'user-1@example.com' };
const USER_2: SessionShape = { user_id: 'user-2', email: 'user-2@example.com' };

beforeEach(() => {
  resetSessionVerifyCache();
  resetAgentExecutionRateLimits();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('agent execute — contract limits (#2164)', () => {
  it('rejects an unauthenticated caller with 401 and never reaches the model', async () => {
    const { geminiBodies } = installFetch(null);
    const res = await handleAgentExecuteRequest(makeContext(VALID_BODY));
    expect(res.status).toBe(401);
    expect(geminiBodies).toHaveLength(0);
  });

  it('rejects a guest session with 401', async () => {
    const { geminiBodies } = installFetch({ email: 'guest', is_guest: true });
    const res = await handleAgentExecuteRequest(makeContext(VALID_BODY));
    expect(res.status).toBe(401);
    expect(geminiBodies).toHaveLength(0);
  });

  it('rejects a prompt longer than MAX_PROMPT_CHARS', async () => {
    const { geminiBodies } = installFetch(USER_1);
    const res = await handleAgentExecuteRequest(
      makeContext({ prompt: 'x'.repeat(AGENT_TOOL_LIMITS.MAX_PROMPT_CHARS + 1) })
    );
    expect(res.status).toBe(413);
    expect((await res.json()).error).toContain('prompt exceeds');
    expect(geminiBodies).toHaveLength(0);
  });

  it('rejects more than MAX_WORKSPACE_FILES files instead of silently slicing', async () => {
    const { geminiBodies } = installFetch(USER_1);
    const workspaceFiles = Array.from({ length: AGENT_TOOL_LIMITS.MAX_WORKSPACE_FILES + 1 }, (_, i) => ({
      path: `src/file-${i}.ts`,
      content: 'ok',
    }));
    const res = await handleAgentExecuteRequest(makeContext({ ...VALID_BODY, workspaceFiles }));
    expect(res.status).toBe(413);
    expect((await res.json()).error).toContain('workspaceFiles exceeds');
    expect(geminiBodies).toHaveLength(0);
  });

  it('rejects a workspace file larger than MAX_WORKSPACE_FILE_CHARS', async () => {
    const { geminiBodies } = installFetch(USER_1);
    const res = await handleAgentExecuteRequest(
      makeContext({
        ...VALID_BODY,
        workspaceFiles: [
          { path: 'src/small.ts', content: 'ok' },
          { path: 'src/huge.ts', content: 'y'.repeat(AGENT_TOOL_LIMITS.MAX_WORKSPACE_FILE_CHARS + 1) },
        ],
      })
    );
    expect(res.status).toBe(413);
    expect((await res.json()).error).toContain('src/huge.ts');
    expect(geminiBodies).toHaveLength(0);
  });

  it('rejects more than MAX_RECENT_TURNS turns instead of keeping only the last four', async () => {
    const { geminiBodies } = installFetch(USER_1);
    const recentTurns = Array.from({ length: AGENT_TOOL_LIMITS.MAX_RECENT_TURNS + 1 }, (_, i) => ({
      role: i % 2 === 0 ? 'user' : 'assistant',
      content: `turn-${i}`,
    }));
    const res = await handleAgentExecuteRequest(makeContext({ ...VALID_BODY, recentTurns }));
    expect(res.status).toBe(413);
    expect((await res.json()).error).toContain('recentTurns exceeds');
    expect(geminiBodies).toHaveLength(0);
  });

  it('passes input at the exact contract limits through untouched', async () => {
    const { geminiBodies } = installFetch(USER_1);
    const workspaceFiles = Array.from({ length: AGENT_TOOL_LIMITS.MAX_WORKSPACE_FILES }, (_, i) => ({
      path: `src/file-${i}.ts`,
      content: 'z'.repeat(AGENT_TOOL_LIMITS.MAX_WORKSPACE_FILE_CHARS),
    }));
    const recentTurns = Array.from({ length: AGENT_TOOL_LIMITS.MAX_RECENT_TURNS }, (_, i) => ({
      role: 'user',
      content: `turn-${i}`,
    }));
    const res = await handleAgentExecuteRequest(
      makeContext({
        prompt: 'p'.repeat(AGENT_TOOL_LIMITS.MAX_PROMPT_CHARS),
        workspaceFiles,
        recentTurns,
      })
    );
    expect(res.status).toBe(200);
    expect((await res.json()).status).toBe('completed');
    expect(geminiBodies).toHaveLength(1);
    const sent = geminiBodies[0];
    // ১২টি ফাইলের পথই যায় (আগে ২০-এ কাটা হতো), ৮টি টার্নই যায় (আগে শেষ ৪)
    for (const file of workspaceFiles) expect(sent).toContain(file.path);
    for (const turn of recentTurns) expect(sent).toContain(turn.content);
  });
});

describe('agent execute — per-identity rate limit (#2164)', () => {
  it('allows AGENT_EXECUTIONS_PER_5MIN runs, then answers 429 with Retry-After', async () => {
    const { geminiBodies } = installFetch(USER_1);
    const limit = AGENT_TOOL_LIMITS.AGENT_EXECUTIONS_PER_5MIN;
    for (let i = 0; i < limit; i += 1) {
      const ok = await handleAgentExecuteRequest(makeContext(VALID_BODY));
      expect(ok.status).toBe(200);
    }
    const blocked = await handleAgentExecuteRequest(makeContext(VALID_BODY));
    expect(blocked.status).toBe(429);
    expect(Number(blocked.headers.get('Retry-After'))).toBeGreaterThan(0);
    expect((await blocked.json()).error).toContain('Rate limit exceeded');
    expect(geminiBodies).toHaveLength(limit);
  });

  it('keeps the budget per identity — another user is not blocked', async () => {
    installFetch(USER_1, { 'tok-user-2': USER_2 });
    const limit = AGENT_TOOL_LIMITS.AGENT_EXECUTIONS_PER_5MIN;
    for (let i = 0; i < limit; i += 1) {
      expect((await handleAgentExecuteRequest(makeContext(VALID_BODY))).status).toBe(200);
    }
    expect((await handleAgentExecuteRequest(makeContext(VALID_BODY))).status).toBe(429);

    const other = await handleAgentExecuteRequest(makeContext(VALID_BODY, 'tok-user-2'));
    expect(other.status).toBe(200);
  });

  it('does not spend the budget on rejected (413) or unauthenticated (401) requests', async () => {
    const { geminiBodies } = installFetch(USER_1);
    const limit = AGENT_TOOL_LIMITS.AGENT_EXECUTIONS_PER_5MIN;
    const oversized = { prompt: 'x'.repeat(AGENT_TOOL_LIMITS.MAX_PROMPT_CHARS + 1) };
    for (let i = 0; i < limit + 2; i += 1) {
      expect((await handleAgentExecuteRequest(makeContext(oversized))).status).toBe(413);
    }
    const firstReal = await handleAgentExecuteRequest(makeContext(VALID_BODY));
    expect(firstReal.status).toBe(200);
    expect(geminiBodies).toHaveLength(1);
  });

  it('does not spend the budget when no model key is configured (fallback, no execution)', async () => {
    const { geminiBodies } = installFetch(USER_1);
    const limit = AGENT_TOOL_LIMITS.AGENT_EXECUTIONS_PER_5MIN;
    for (let i = 0; i < limit + 2; i += 1) {
      const res = await handleAgentExecuteRequest(makeContext(VALID_BODY, 'tok-user-1', { GEMINI_API_KEY: '' }));
      expect(res.status).toBe(200);
      expect((await res.json()).reason).toBe('no_gemini_key');
    }
    expect(geminiBodies).toHaveLength(0);
    // বাজেট অক্ষুণ্ণ — কী থাকা অবস্থায় প্রথম আসল এক্সিকিউশনই চলে
    const withKey = await handleAgentExecuteRequest(makeContext(VALID_BODY));
    expect(withKey.status).toBe(200);
  });
});
