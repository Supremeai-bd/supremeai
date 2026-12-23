/**
 * #2700 N2 (P0): HTTP 200 ≠ tool success — invoke_mcp path-এর চার-স্তর যাচাই।
 *
 * আগে: `status: res.ok ? 'done' : 'error'` + receipt `completed` শুধু HTTP status
 * দেখে হতো। এখন চারটি আলাদা যাচাই:
 *   (1) HTTP status, (2) JSON-RPC envelope validity, (3) JSON-RPC error,
 *   (4) MCP result.isError — শুধু সব পাস হলে step `done` + receipt `completed`।
 */
import { describe, expect, it } from 'vitest';
import { executeInvokeMcpTool } from './agentLocalTools';
import type { AgentCapabilityReceipt, AgentExecutionStep } from './sharedTypes';

type FetchResult = { ok: boolean; status: number; text: string };

function makeHarness(fetchResult: FetchResult | (() => Promise<FetchResult>)) {
  const steps: AgentExecutionStep[] = [];
  const receipts: AgentCapabilityReceipt[] = [];
  const params = {
    actions: [] as Array<{ id: string }>,
    args: {
      serverUrl: 'https://trusted.mcp.supremeai.ai/v1',
      toolName: 'echo',
      argumentsJson: '{"q":1}',
      readOnly: true,
    },
    stepId: 'step-1',
    startedAt: Date.now(),
    steps,
    receipts,
    isRestrictedHost: () => false,
    isTrustedHost: () => true,
    safeJsonRpcFetch: async (): Promise<FetchResult> =>
      typeof fetchResult === 'function' ? fetchResult() : fetchResult,
  };
  return { params, steps, receipts };
}

describe('executeInvokeMcpTool: HTTP 200 ≠ tool success (#2700 N2)', () => {
  it('valid JSON-RPC result → step done + receipt completed', async () => {
    const h = makeHarness({
      ok: true,
      status: 200,
      text: '{"jsonrpc":"2.0","id":1,"result":{"content":[{"type":"text","text":"hi"}]}}',
    });
    const out = await executeInvokeMcpTool(h.params as never);
    expect(out.ok).toBe(true);
    expect(h.steps[0]?.status).toBe('done');
    expect(h.receipts[0]?.status).toBe('completed');
    expect(h.receipts[0]?.detail).toContain('jsonrpc ok');
  });

  it('HTTP 200 + JSON-RPC error → step error + receipt failed (not completed)', async () => {
    const h = makeHarness({
      ok: true,
      status: 200,
      text: '{"jsonrpc":"2.0","id":1,"error":{"code":-32601,"message":"Method not found"}}',
    });
    const out = await executeInvokeMcpTool(h.params as never);
    expect(out.ok).toBe(false);
    expect(h.steps[0]?.status).toBe('error');
    expect(h.steps[0]?.detail).toContain('JSON-RPC error');
    expect(h.receipts[0]?.status).toBe('failed');
    expect(h.receipts[0]?.detail).toContain('Method not found');
  });

  it('HTTP 200 + result.isError=true → step error + receipt failed', async () => {
    const h = makeHarness({
      ok: true,
      status: 200,
      text: '{"jsonrpc":"2.0","id":1,"result":{"content":[{"type":"text","text":"boom"}],"isError":true}}',
    });
    const out = await executeInvokeMcpTool(h.params as never);
    expect(out.ok).toBe(false);
    expect(h.steps[0]?.status).toBe('error');
    expect(h.steps[0]?.detail).toContain('isError=true');
    expect(h.receipts[0]?.status).toBe('failed');
  });

  it('HTTP 200 + malformed body → step error + receipt failed', async () => {
    const h = makeHarness({ ok: true, status: 200, text: 'not-json-at-all' });
    const out = await executeInvokeMcpTool(h.params as never);
    expect(out.ok).toBe(false);
    expect(h.steps[0]?.status).toBe('error');
    expect(h.steps[0]?.detail).toContain('not a valid JSON-RPC envelope');
    expect(h.receipts[0]?.status).toBe('failed');
  });

  it('HTTP 200 + valid JSON but no result/error keys → invalid envelope → failed', async () => {
    const h = makeHarness({ ok: true, status: 200, text: '{"jsonrpc":"2.0","id":1}' });
    const out = await executeInvokeMcpTool(h.params as never);
    expect(out.ok).toBe(false);
    expect(h.steps[0]?.status).toBe('error');
    expect(h.receipts[0]?.status).toBe('failed');
  });

  it('HTTP 500 → step error + receipt failed (regression guard)', async () => {
    const h = makeHarness({ ok: false, status: 500, text: 'upstream exploded' });
    const out = await executeInvokeMcpTool(h.params as never);
    expect(out.ok).toBe(false);
    expect(h.steps[0]?.status).toBe('error');
    expect(h.receipts[0]?.status).toBe('failed');
    expect(h.receipts[0]?.detail).toContain('HTTP 500');
  });

  it('SSE-framed valid result still counts as success', async () => {
    const h = makeHarness({
      ok: true,
      status: 200,
      text: 'event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{"content":[]}}\n',
    });
    const out = await executeInvokeMcpTool(h.params as never);
    expect(out.ok).toBe(true);
    expect(h.steps[0]?.status).toBe('done');
    expect(h.receipts[0]?.status).toBe('completed');
  });

  it('JSON array body (not an envelope) → failed', async () => {
    const h = makeHarness({ ok: true, status: 200, text: '[{"a":1}]' });
    const out = await executeInvokeMcpTool(h.params as never);
    expect(out.ok).toBe(false);
    expect(h.steps[0]?.status).toBe('error');
    expect(h.receipts[0]?.status).toBe('failed');
  });
});
