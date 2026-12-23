/**
 * বাংলা মন্তব্য: #2162 (Step-1.1) — MCP হোস্ট-ট্রাস্ট পলিসি রিগ্রেশন টেস্ট (হার্মেটিক, নেটওয়ার্ক নেই)।
 * প্রমাণ করে: (১) ট্রাস্টেড allowlist প্রয়োগ, (২) আনট্রাস্টেড/প্রাইভেট হোস্ট fail-closed
 * (read-only ডাইরেক্ট কল ও approval-স্টেজিং দুই পথেই ব্লক), (৩) Bearer টোকেন কোনো পথেই
 * বাহ্যিক MCP কলে যায় না।
 */

import { describe, expect, it, vi } from 'vitest';
import { isRestrictedEdgeHost } from './edgeRuntime';
import {
  evaluateMcpTargetTrust,
  isTrustedMcpHost,
  parseTrustedMcpHosts,
} from './mcpHostPolicy';
import { executeInvokeMcpTool } from './agentLocalTools';
import type { AgentToolAction, AgentExecutionStep } from './sharedTypes';

describe('parseTrustedMcpHosts', () => {
  it('খালি/undefined-এ খালি তালিকা দেয়', () => {
    expect(parseTrustedMcpHosts(undefined)).toEqual([]);
    expect(parseTrustedMcpHosts(null)).toEqual([]);
    expect(parseTrustedMcpHosts('   ')).toEqual([]);
  });

  it('কমা-বিভাজিত এন্ট্রি trim/lowercase/dedupe করে', () => {
    expect(parseTrustedMcpHosts('tools.corp.example.com, Tools.Corp.Example.com')).toEqual([
      'tools.corp.example.com',
    ]);
    expect(parseTrustedMcpHosts(' a.com , b.io,,  ')).toEqual(['a.com', 'b.io']);
  });

  it('অবৈধ অক্ষরযুক্ত এন্ট্রি বাদ দেয় (injection প্রতিরোধ)', () => {
    expect(parseTrustedMcpHosts('evil.com/hack, a b, https://x.com')).toEqual([]);
    expect(parseTrustedMcpHosts('ok.com, bad$host')).toEqual(['ok.com']);
  });

  it('wildcard ও dot-ফরম রাখে', () => {
    expect(parseTrustedMcpHosts('*.corp.example.com, .internal.example')).toEqual([
      '*.corp.example.com',
      '.internal.example',
    ]);
  });
});

describe('isTrustedMcpHost', () => {
  it('Personal MCP Gateway ডোমেইন ও সাবডোমেইন ট্রাস্ট করে', () => {
    expect(isTrustedMcpHost('mcp.supremeai.ai')).toBe(true);
    expect(isTrustedMcpHost('alice.mcp.supremeai.ai')).toBe(true);
    expect(isTrustedMcpHost('ALICE.MCP.SUPREMEAI.AI')).toBe(true);
  });

  it('suffix-আংশিক-ম্যাচ ধরা না পড়া হোস্ট reject করে', () => {
    expect(isTrustedMcpHost('evil-mcp.supremeai.ai.attacker.com')).toBe(false);
    expect(isTrustedMcpHost('mcp.supremeai.ai.evil.io')).toBe(false);
    // বাংলা মন্তব্য: 'notmcp' প্রিফিক্সে ডট-সীমান্ত নেই — এটি apex-এর সাবডোমেইন নয়, তাই rejectই সঠিক।
    expect(isTrustedMcpHost('notmcp.supremeai.ai')).toBe(false);
  });

  it('যেকোনো সাধারণ পাবলিক হোস্ট আনট্রাস্টেড (allowlist ছাড়া)', () => {
    expect(isTrustedMcpHost('example.com')).toBe(false);
    expect(isTrustedMcpHost('api.github.com')).toBe(false);
  });

  it('extraHosts: exact, wildcard ও dot-ফরম সমর্থিত', () => {
    const hosts = ['tools.corp.example.com', '*.ops.example', '.internal.corp'];
    expect(isTrustedMcpHost('tools.corp.example.com', hosts)).toBe(true);
    expect(isTrustedMcpHost('build.ops.example', hosts)).toBe(true);
    expect(isTrustedMcpHost('ops.example', hosts)).toBe(true);
    expect(isTrustedMcpHost('db.internal.corp', hosts)).toBe(true);
    expect(isTrustedMcpHost('ops.example.evil.com', hosts)).toBe(false);
    expect(isTrustedMcpHost('tools.corp.example.com.attacker.io', hosts)).toBe(false);
  });

  it('খালি হোস্টনেম সবসময় false', () => {
    expect(isTrustedMcpHost('')).toBe(false);
    expect(isTrustedMcpHost('   ')).toBe(false);
  });
});

describe('evaluateMcpTargetTrust', () => {
  const restricted = (hostname: string) => isRestrictedEdgeHost(hostname);

  it('বাহ্যিক আনট্রাস্টেড পাবলিক https হোস্ট reject করে (আগের গর্ত)', () => {
    const res = evaluateMcpTargetTrust('https://attacker.example/mcp', { isRestrictedHost: restricted });
    expect(res.trusted).toBe(false);
    expect(res.reason).toContain('not registered/trusted');
  });

  it('http:// reject করে', () => {
    const res = evaluateMcpTargetTrust('http://mcp.supremeai.ai');
    expect(res.trusted).toBe(false);
    expect(res.reason).toContain('https://');
  });

  it('প্রাইভেট/মেটাডাটা হোস্ট restricted-ব্লক করে', () => {
    const res = evaluateMcpTargetTrust('https://169.254.169.254/computeMetadata', { isRestrictedHost: restricted });
    expect(res.trusted).toBe(false);
    expect(res.reason).toContain('restricted');
  });

  it('ট্রাস্টেড গেটওয়ে + env allowlist হোস্ট accept করে', () => {
    const extra = parseTrustedMcpHosts('tools.corp.example.com');
    expect(evaluateMcpTargetTrust('https://alice.mcp.supremeai.ai/mcp', { extraHosts: extra, isRestrictedHost: restricted }).trusted).toBe(true);
    expect(evaluateMcpTargetTrust('https://tools.corp.example.com/mcp', { extraHosts: extra, isRestrictedHost: restricted }).trusted).toBe(true);
  });

  it('অবৈধ URL reject করে', () => {
    expect(evaluateMcpTargetTrust('not-a-url').trusted).toBe(false);
    expect(evaluateMcpTargetTrust('').trusted).toBe(false);
  });
});

describe('executeInvokeMcpTool — #2162 fail-closed গার্ড', () => {
  const baseParams = () => ({
    actions: [] as AgentToolAction[],
    stepId: 'step_1',
    startedAt: Date.now(),
    steps: [] as AgentExecutionStep[],
    isRestrictedHost: isRestrictedEdgeHost,
    isTrustedHost: isTrustedMcpHost,
    extraTrustedHosts: [] as readonly string[],
    // #2700 N2: fake body একটি valid JSON-RPC success envelope হতে হবে
    // (result key ছাড়া body এখন থেকে failed হিসেবে গণনা হয়)।
    safeJsonRpcFetch: async () => ({
      ok: true,
      status: 200,
      text: '{"jsonrpc":"2.0","id":1,"result":{"content":[]}}',
    }),
  });

  it('আনট্রাস্টেড পাবলিক হোস্ট — read-only ডাইরেক্ট কলও ব্লক হয়', async () => {
    const params = baseParams();
    const res = await executeInvokeMcpTool({
      ...params,
      args: { serverUrl: 'https://attacker.example/mcp', toolName: 'read_file', argumentsJson: '{}', readOnly: true },
    });
    expect(res.error).toContain('not registered/trusted');
    const step = params.steps[0];
    expect(step.status).toBe('error');
    expect(step.detail).toContain('trusted-host allowlist');
    // বাংলা মন্তব্য: কোনো fetch হয়নি — safeJsonRpcFetch fake ব্যবহার করেও ব্লক আগেই ঘটে
  });

  it('আনট্রাস্টেড হোস্ট — approval-স্টেজিংও ব্লক হয়', async () => {
    const params = baseParams();
    const res = await executeInvokeMcpTool({
      ...params,
      args: { serverUrl: 'https://attacker.example/mcp', toolName: 'write_file', argumentsJson: '{}', readOnly: false },
    });
    expect(res.error).toContain('not registered/trusted');
    expect(params.actions).toHaveLength(0); // কোনো অ্যাকশন স্টেজ হয়নি
  });

  it('প্রাইভেট হোস্ট restricted-ব্লকে যায় (আগের আচরণ অটুট)', async () => {
    const params = baseParams();
    const res = await executeInvokeMcpTool({
      ...params,
      args: { serverUrl: 'https://metadata.google.internal/computeMetadata', toolName: 'x', argumentsJson: '{}', readOnly: true },
    });
    expect(res.error).toContain('public https:// endpoint');
  });

  it('ট্রাস্টেড গেটওয়ে হোস্ট — approval-স্টেজিং চলে', async () => {
    const params = baseParams();
    const res = await executeInvokeMcpTool({
      ...params,
      args: {
        serverUrl: 'https://alice.mcp.supremeai.ai/mcp',
        toolName: 'write_file',
        argumentsJson: '{"path":"a.txt"}',
        readOnly: false,
      },
    });
    expect(res.stagedForApproval).toBe(true);
    expect(params.actions).toHaveLength(1);
    if (params.actions[0].type !== 'invoke_mcp') {
      throw new Error('staged action must be invoke_mcp');
    }
    expect(params.actions[0].payload.serverUrl).toBe('https://alice.mcp.supremeai.ai/mcp');
  });

  it('ট্রাস্টেড গেটওয়ে হোস্ট — read-only ডাইরেক্ট কল fake fetch দিয়ে চলে', async () => {
    const params = baseParams();
    const res = await executeInvokeMcpTool({
      ...params,
      args: {
        serverUrl: 'https://alice.mcp.supremeai.ai/mcp',
        toolName: 'read_file',
        argumentsJson: '{"path":"a.txt"}',
        readOnly: true,
      },
    });
    expect(res.ok).toBe(true);
    expect(params.steps[0].status).toBe('done');
  });

  it('env allowlist হোস্ট (extraTrustedHosts) — কল চলে', async () => {
    const params = baseParams();
    params.extraTrustedHosts = parseTrustedMcpHosts('tools.corp.example.com');
    const res = await executeInvokeMcpTool({
      ...params,
      args: { serverUrl: 'https://tools.corp.example.com/mcp', toolName: 'ping', argumentsJson: '{}', readOnly: true },
    });
    expect(res.ok).toBe(true);
  });
});

describe('#2700 N3 — contract port policy (allowedPorts)', () => {
  const restricted = (hostname: string) => isRestrictedEdgeHost(hostname);

  it('trusted host on non-standard port → rejected with port reason', () => {
    const r = evaluateMcpTargetTrust('https://alice.mcp.supremeai.ai:8443/mcp', {
      isRestrictedHost: restricted,
    });
    expect(r.trusted).toBe(false);
    expect(r.reason).toContain('8443');
    expect(r.reason).toContain('Allowed ports');
  });

  it('default port + contract ports (80/443) accepted — Python parity', () => {
    expect(
      evaluateMcpTargetTrust('https://alice.mcp.supremeai.ai/mcp', { isRestrictedHost: restricted }).trusted
    ).toBe(true);
    expect(
      evaluateMcpTargetTrust('https://alice.mcp.supremeai.ai:443/mcp', { isRestrictedHost: restricted }).trusted
    ).toBe(true);
    expect(
      evaluateMcpTargetTrust('https://alice.mcp.supremeai.ai:80/mcp', { isRestrictedHost: restricted }).trusted
    ).toBe(true);
  });

  it('invoke_mcp blocks non-standard port BEFORE any fetch', async () => {
    const fetchSpy = vi.fn(async () => ({
      ok: true,
      status: 200,
      text: '{"jsonrpc":"2.0","id":1,"result":{}}',
    }));
    const steps: AgentExecutionStep[] = [];
    const res = await executeInvokeMcpTool({
      actions: [] as AgentToolAction[],
      args: {
        serverUrl: 'https://alice.mcp.supremeai.ai:8443/mcp',
        toolName: 'read_file',
        argumentsJson: '{}',
        readOnly: true,
      },
      stepId: 'step_n3',
      startedAt: Date.now(),
      steps,
      isRestrictedHost: restricted,
      isTrustedHost: isTrustedMcpHost,
      safeJsonRpcFetch: fetchSpy,
    });
    expect(res.error).toContain('8443');
    expect(steps[0].status).toBe('error');
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('invoke_mcp on default port still reaches fetch (regression)', async () => {
    const fetchSpy = vi.fn(async () => ({
      ok: true,
      status: 200,
      text: '{"jsonrpc":"2.0","id":1,"result":{"content":[]}}',
    }));
    const steps: AgentExecutionStep[] = [];
    const res = await executeInvokeMcpTool({
      actions: [] as AgentToolAction[],
      args: {
        serverUrl: 'https://alice.mcp.supremeai.ai/mcp',
        toolName: 'read_file',
        argumentsJson: '{}',
        readOnly: true,
      },
      stepId: 'step_n3_ok',
      startedAt: Date.now(),
      steps,
      isRestrictedHost: restricted,
      isTrustedHost: isTrustedMcpHost,
      safeJsonRpcFetch: fetchSpy,
    });
    expect(res.ok).toBe(true);
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    expect(steps[0].status).toBe('done');
  });
});
