/**
 * বাংলা মন্তব্য (#2165): সক্ষমতার রসিদের parity ও রুট-পর্যায়ের সততা পরীক্ষা।
 * শব্দভাণ্ডারের SSOT `public-mirror/packages/contracts/agent-capability-receipts.json`;
 * এই টেস্ট (ক) TS কনস্ট্যান্ট/নিয়ম JSON-এর সাথে মেলায়, (খ) JSON-এর `examples`
 * দিয়ে সমষ্টি যাচাই করে, (গ) রুটে ক্লায়েন্ট-ডিসপ্যাচকৃত কাজ কখনো `done`/`completed`
 * না বলে — `queued`/`needs_approval`/`partial` বলে — তা পিন করে।
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import contract from '../../../../public-mirror/packages/contracts/agent-capability-receipts.json';
import {
  AGENT_CAPABILITY_AGGREGATE_ONLY_STATUSES,
  AGENT_CAPABILITY_AGGREGATION,
  AGENT_CAPABILITY_EXECUTORS,
  AGENT_CAPABILITY_LIFECYCLE,
  AGENT_CAPABILITY_STAGE_BY_STATUS,
  AGENT_CAPABILITY_STATUSES,
  aggregateCapabilityStatus,
  makeCapabilityReceipt,
} from './agentCapabilityReceipts';
import { handleAgentExecuteRequest } from '../routes/agentExecute';
import { resetSessionVerifyCache } from './edgeRuntime';
import { resetAgentExecutionRateLimits } from './agentRateLimit';
import type { AgentCapabilityReceipt, AgentCapabilityStatus } from './sharedTypes';

describe('capability receipt vocabulary — parity with the JSON contract', () => {
  it('exposes exactly the contract lifecycle, statuses, executors and aggregate-only statuses', () => {
    expect([...AGENT_CAPABILITY_LIFECYCLE]).toEqual(contract.lifecycle);
    expect([...AGENT_CAPABILITY_STATUSES]).toEqual(contract.statuses);
    expect([...AGENT_CAPABILITY_EXECUTORS]).toEqual(contract.executors);
    expect([...AGENT_CAPABILITY_AGGREGATE_ONLY_STATUSES]).toEqual(contract.aggregateOnlyStatuses);
  });

  it('maps every non-aggregate status to the contract stages', () => {
    const statuses = contract.statuses.filter(
      (s) => !(contract.aggregateOnlyStatuses as string[]).includes(s)
    );
    expect(Object.keys(AGENT_CAPABILITY_STAGE_BY_STATUS).sort()).toEqual([...statuses].sort());
    for (const status of statuses) {
      const expected = (contract.stageByStatus as Record<string, { allowed: string[]; default: string }>)[
        status
      ];
      expect([...AGENT_CAPABILITY_STAGE_BY_STATUS[status as Exclude<AgentCapabilityStatus, 'partial'>].allowed]).toEqual(
        expected.allowed
      );
      expect(AGENT_CAPABILITY_STAGE_BY_STATUS[status as Exclude<AgentCapabilityStatus, 'partial'>].default).toBe(
        expected.default
      );
    }
  });

  it('uses the contract aggregation settings', () => {
    expect(AGENT_CAPABILITY_AGGREGATION.noReceipts).toBe(contract.aggregation.noReceipts);
    expect(AGENT_CAPABILITY_AGGREGATION.firstMatch).toBe(contract.aggregation.firstMatch);
    expect([...AGENT_CAPABILITY_AGGREGATION.uniform]).toEqual(contract.aggregation.uniform);
    expect(AGENT_CAPABILITY_AGGREGATION.mixed).toBe(contract.aggregation.mixed);
  });

  it.each(contract.examples)('aggregates example "$name" to $status', (example) => {
    const receipts = example.receipts.map((status) =>
      makeCapabilityReceipt('probe', status as Exclude<AgentCapabilityStatus, 'partial'>, {
        executor: 'edge',
      })
    );
    expect(aggregateCapabilityStatus(receipts)).toBe(example.status);
  });

  it('refuses receipts that would be dishonest or malformed (fail-closed)', () => {
    expect(() => makeCapabilityReceipt('x', 'partial' as never, { executor: 'edge' })).toThrow();
    expect(() => makeCapabilityReceipt('x', 'completed', { executor: 'edge', stage: 'queued' as never })).toThrow();
    expect(() => makeCapabilityReceipt('x', 'blocked', { executor: 'edge', stage: 'executed' })).toThrow();
    expect(() => makeCapabilityReceipt('x', 'completed', { executor: 'nobody' as never })).toThrow();
    expect(() => makeCapabilityReceipt('  ', 'completed', { executor: 'edge' })).toThrow();
  });

  it('defaults the stage to the contract default and keeps optional fields', () => {
    expect(makeCapabilityReceipt('web_browse', 'completed', { executor: 'edge' })).toEqual({
      capability: 'web_browse',
      executor: 'edge',
      stage: 'completed',
      status: 'completed',
    });
    expect(
      makeCapabilityReceipt('open_virtual_browser', 'queued', {
        executor: 'client',
        stage: 'requested',
        actionId: 'act_browser_1',
        detail: 'budget exhausted',
      })
    ).toEqual({
      capability: 'open_virtual_browser',
      executor: 'client',
      stage: 'requested',
      status: 'queued',
      actionId: 'act_browser_1',
      detail: 'budget exhausted',
    });
  });
});

// --------------------------------------------------------------------------- //
// রুট-পর্যায়: ক্লায়েন্টের হাতে যাওয়া কাজ কখনো `done`/`completed` নয়
// --------------------------------------------------------------------------- //

const UPSTREAM = 'https://backend.test';
const USER = { user_id: 'user-1', email: 'user-1@example.com' };

interface ToolCall {
  name: string;
  args: Record<string, unknown>;
}

/** সেশন যাচাই + স্ক্রিপ্টেড Gemini (প্রথম কলে tool calls, পরের কলে চূড়ান্ত টেক্সট)। */
function installScriptedFetch(toolCalls: ToolCall[], finalText = 'All set.') {
  const geminiBodies: string[] = [];
  const finalTurn = { candidates: [{ content: { role: 'model', parts: [{ text: finalText }] } }] };
  const toolTurn = {
    candidates: [
      {
        content: {
          role: 'model',
          parts: toolCalls.map((call, index) => ({
            functionCall: { id: `call_${index + 1}`, name: call.name, args: call.args },
          })),
        },
      },
    ],
  };
  // টুল-কল না থাকলে মডেল সরাসরি টেক্সট দেয় (খালি parts = empty_agent_output fallback)
  const queue: unknown[] = toolCalls.length > 0 ? [toolTurn, finalTurn] : [finalTurn];
  const mock = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    // বাংলা: স্টাব-রাউটিং URL-এর সাবস্ট্রিং দিয়ে নয়, পার্স করা path/host দিয়ে — ভিন্ন হোস্টের
    // রিকোয়েস্ট এখন আর স্টাবে ঢুকবে না (CodeQL js/incomplete-url-substring-sanitization)
    const target = new URL(url);
    if (target.pathname === '/api/v1/auth/me') {
      return new Response(JSON.stringify(USER), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }
    if (target.hostname === 'generativelanguage.googleapis.com') {
      geminiBodies.push(url);
      return new Response(JSON.stringify(queue.shift() ?? queue[0]), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }
    throw new Error(`unexpected fetch: ${url}`);
  });
  vi.stubGlobal('fetch', mock);
  return { geminiBodies };
}

async function runAgent(body: Record<string, unknown>) {
  const request = new Request('https://edge.test/api/agent/execute', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: 'Bearer tok-user-1' },
    body: JSON.stringify({ prompt: 'do the thing', ...body }),
  });
  const res = await handleAgentExecuteRequest({
    request,
    env: { SUPREMEAI_BACKEND_URL: UPSTREAM, GEMINI_API_KEY: 'test-gemini-key' },
  });
  expect(res.status).toBe(200);
  return res.json();
}

function receiptFor(receipts: AgentCapabilityReceipt[], capability: string): AgentCapabilityReceipt {
  const found = receipts.filter((r) => r.capability === capability);
  expect(found).toHaveLength(1);
  return found[0];
}

beforeEach(() => {
  resetSessionVerifyCache();
  resetAgentExecutionRateLimits();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('agent execute — honest capability receipts (#2165)', () => {
  it('stays `completed` when nothing was requested and nothing is outstanding', async () => {
    installScriptedFetch([]);
    const body = await runAgent({});
    expect(body.status).toBe('completed');
    expect(body.receipts).toEqual([]);
    expect(body.pendingVerification).toBeUndefined();
  });

  it('is `completed` when the edge itself ran and verified the capability', async () => {
    installScriptedFetch([{ name: 'list_workspace_files', args: {} }]);
    const body = await runAgent({
      workspaceFiles: [{ path: 'src/app.ts', content: 'export const a = 1;' }],
    });
    expect(body.status).toBe('completed');
    expect(body.steps[0].status).toBe('done');
    expect(receiptFor(body.receipts, 'list_workspace_files')).toMatchObject({
      executor: 'edge',
      stage: 'completed',
      status: 'completed',
    });
    expect(body.pendingVerification).toBeUndefined();
  });

  it('is `queued` — never `completed` — for work handed to the client', async () => {
    installScriptedFetch([{ name: 'open_virtual_browser', args: { url: 'https://example.com' } }]);
    const body = await runAgent({});
    expect(body.status).toBe('queued');
    expect(body.status).not.toBe('completed');
    expect(body.answer).toContain('Status: queued');
    expect(body.answer).not.toContain('Completed requested actions.');
    expect(body.steps[0].status).toBe('queued');
    expect(body.steps[0].status).not.toBe('done');
    expect(body.actions).toHaveLength(1);
    expect(receiptFor(body.receipts, 'open_virtual_browser')).toMatchObject({
      executor: 'client',
      stage: 'authorized',
      status: 'queued',
      actionId: body.actions[0].id,
    });
    expect(body.pendingVerification).toHaveLength(1);
    expect(body.pendingVerification[0].item).toBe(body.actions[0].label);
    expect(Number.isNaN(Date.parse(body.pendingVerification[0].verifyAt))).toBe(false);
    expect(body.summary).toBe('1 queued');
  });

  it('is `needs_approval` while approval is pending, `queued` once the client approves', async () => {
    installScriptedFetch([
      {
        name: 'create_scheduled_task',
        args: { title: 'Watch', targetUrl: 'https://example.com', cadence: 'daily' },
      },
    ]);
    const pending = await runAgent({});
    expect(pending.status).toBe('needs_approval');
    expect(receiptFor(pending.receipts, 'create_scheduled_task')).toMatchObject({
      executor: 'client',
      stage: 'requested',
      status: 'needs_approval',
    });
    expect(pending.steps[0].status).toBe('queued');
    expect(pending.pendingVerification).toBeUndefined();

    installScriptedFetch([
      {
        name: 'create_scheduled_task',
        args: { title: 'Watch', targetUrl: 'https://example.com', cadence: 'daily' },
      },
    ]);
    const approved = await runAgent({ approvedActionIds: ['act_sched_1'] });
    expect(approved.status).toBe('queued');
    expect(receiptFor(approved.receipts, 'create_scheduled_task')).toMatchObject({
      stage: 'authorized',
      status: 'queued',
      actionId: 'act_sched_1',
    });
    expect(approved.pendingVerification).toHaveLength(1);
  });

  it('is `partial` when an edge-verified step and a client-queued action are mixed', async () => {
    installScriptedFetch([
      { name: 'read_workspace_file', args: { path: 'src/app.ts' } },
      { name: 'open_virtual_browser', args: { url: 'https://example.com' } },
    ]);
    const body = await runAgent({
      workspaceFiles: [{ path: 'src/app.ts', content: 'export const a = 1;' }],
    });
    expect(body.status).toBe('partial');
    expect(body.receipts.map((r: AgentCapabilityReceipt) => r.status)).toEqual(['completed', 'queued']);
    expect(body.pendingVerification).toHaveLength(1);
    expect(body.summary).toBe('1 completed · 1 queued');
  });

  it('is `blocked` when the gate refused before anything was attempted', async () => {
    installScriptedFetch([{ name: 'read_workspace_file', args: { path: '.env' } }]);
    const body = await runAgent({ workspaceFiles: [{ path: '.env', content: 'SECRET=1' }] });
    expect(body.status).toBe('blocked');
    expect(receiptFor(body.receipts, 'read_workspace_file')).toMatchObject({
      executor: 'edge',
      stage: 'requested',
      status: 'blocked',
    });
    expect(body.steps[0].status).toBe('error');
  });

  it('is `failed` when the edge tried and got no verified outcome', async () => {
    installScriptedFetch([{ name: 'read_workspace_file', args: { path: 'src/missing.ts' } }]);
    const body = await runAgent({ workspaceFiles: [{ path: 'src/app.ts', content: 'x' }] });
    expect(body.status).toBe('failed');
    expect(receiptFor(body.receipts, 'read_workspace_file')).toMatchObject({
      stage: 'executed',
      status: 'failed',
    });
  });

  it('blocks a restricted browse target before any fetch', async () => {
    const { geminiBodies } = installScriptedFetch([
      { name: 'web_browse', args: { url: 'http://localhost/admin' } },
    ]);
    const body = await runAgent({});
    expect(body.status).toBe('blocked');
    expect(receiptFor(body.receipts, 'web_browse')).toMatchObject({ status: 'blocked' });
    expect(geminiBodies).toHaveLength(2); // শুধু মডেল কল; ব্রাউজ ফেচ হয়নি
  });

  it('never claims a memory was saved — it was only queued for sync', async () => {
    installScriptedFetch([{ name: 'save_user_memory', args: { content: 'Prefers dark mode', kind: 'preference' } }]);
    const body = await runAgent({});
    expect(body.status).toBe('queued');
    expect(body.steps[0].status).toBe('queued');
    expect(body.steps[0].label).not.toMatch(/^Saved/);
    expect(body.summary).not.toContain('completed');
  });

  it('gives every client action exactly one receipt and no receipt without an action', async () => {
    installScriptedFetch([
      { name: 'run_dashboard_action', args: { action: 'open_usage' } },
      { name: 'update_workspace_project', args: { files: [{ path: 'index.html', lang: 'html', content: '<h1>hi</h1>' }] } },
    ]);
    const body = await runAgent({});
    expect(body.actions).toHaveLength(2);
    const actionReceipts = body.receipts.filter((r: AgentCapabilityReceipt) => r.actionId);
    expect(actionReceipts.map((r: AgentCapabilityReceipt) => r.actionId).sort()).toEqual(
      body.actions.map((a: { id: string }) => a.id).sort()
    );
    expect(body.receipts).toHaveLength(body.actions.length);
    expect(body.pendingVerification).toHaveLength(2);
  });

  it('appends the server status note to a model answer that overclaims', async () => {
    installScriptedFetch(
      [{ name: 'open_virtual_browser', args: { url: 'https://example.com' } }],
      'Done! I opened the page for you.'
    );
    const body = await runAgent({});
    expect(body.status).toBe('queued');
    expect(body.answer).toContain('Done! I opened the page for you.');
    expect(body.answer).toContain('Status: queued');
  });
});
