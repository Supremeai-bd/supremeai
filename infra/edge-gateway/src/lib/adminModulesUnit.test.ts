/**
 * বাংলা মন্তব্য: অডিট ফাইন্ডিং #5 কভারেজ গ্যাপ ক্লোজার — প্রাইভেট এজ গেটওয়েতে স্থানান্তরিত
 * `adminModelRouter`, `adminBackups` এবং `adminFinOps` মডিউলের হার্মেটিক ইউনিট টেস্ট স্যুট (#377)।
 */
import { describe, expect, it, vi } from 'vitest';
import {
  BACKUP_ARTIFACT,
  computeBackupHealth,
  handleAdminBackupsRoute,
  normalizeArtifacts,
  normalizeRuns,
} from './adminBackups';
import { buildFinOpsUpdate, handleAdminFinOpsRoute, normalizeFinOps } from './adminFinOps';
import { handleAdminModelRouterRoute, normalizeRouterState } from './adminModelRouter';

describe('Admin Edge Modules — ModelRouter, Backups & FinOps (#377)', () => {
  it('normalizes model router state and validates provider/model override payloads', async () => {
    const state = normalizeRouterState(
      {
        current_override: { provider: 'groq', model: 'groq/llama-3.3-70b', set_by: 'admin@supremeai.bd' },
        override_remaining_requests: 50,
        fallback_chain: ['groq', 'openrouter'],
      },
      [{ id: 'groq', status: 'healthy', latency_ms: 84, models: ['groq/llama-3.3-70b'] }]
    );
    expect(state.override).toMatchObject({ provider: 'groq', remainingRequests: 50 });
    expect(state.fallbackChain).toEqual(['groq', 'openrouter']);
    expect(state.providers[0].latencyMs).toBe(84);

    const audit: { details?: string } = {};
    const badModelRes = await handleAdminModelRouterRoute(
      '/api/admin/model-router/override',
      new Request('https://edge.supremeai.bd/api/admin/model-router/override', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ provider: 'groq', model: 'openai/gpt-4o', remainingRequests: 10 }),
      }),
      { SUPREMEAI_CORE_URL: 'https://core.supremeai.test', SUPREMEAI_API_TOKEN: 'core-svc-token' },
      audit
    );
    expect(badModelRes?.status).toBe(400);
  });

  it('computes database backup health across ok, stale, failing, and not-deployed states', async () => {
    const now = Date.parse('2026-12-02T12:00:00Z');
    const freshArtifacts = normalizeArtifacts({
      artifacts: [
        {
          id: 101,
          name: BACKUP_ARTIFACT,
          size_in_bytes: 524288,
          created_at: '2026-12-02T02:30:00Z',
          expired: false,
          workflow_run: { id: 901, head_sha: 'abcdef123456' },
        },
      ],
    });
    const okRuns = normalizeRuns({
      workflow_runs: [
        {
          id: 901,
          status: 'completed',
          conclusion: 'success',
          event: 'schedule',
          created_at: '2026-12-02T02:30:00Z',
          html_url: 'https://github.com/Supremeai-bd/supremeai/actions/runs/901',
        },
      ],
    });
    expect(computeBackupHealth(freshArtifacts, okRuns, now)).toBe('ok');
    expect(computeBackupHealth(freshArtifacts, okRuns, now + 48 * 3_600_000)).toBe('stale');

    const failClosedNoToken = await handleAdminBackupsRoute(
      '/api/admin/backups',
      new Request('https://edge.supremeai.bd/api/admin/backups'),
      {}
    );
    expect(failClosedNoToken?.status).toBe(503);

    const notDeployedRes = await handleAdminBackupsRoute(
      '/api/admin/backups',
      new Request('https://edge.supremeai.bd/api/admin/backups'),
      { GITHUB_TOKEN: 'ghs_test_token' },
      vi.fn(async () => new Response('Not Found', { status: 404 })) as unknown as typeof fetch
    );
    expect(notDeployedRes?.status).toBe(200);
    await expect(notDeployedRes?.json()).resolves.toMatchObject({ health: 'not-deployed' });
  });

  it('validates FinOps token limits and normalizes snake_case core payloads', async () => {
    expect(buildFinOpsUpdate({})).toEqual({ ok: false, error: 'Nothing to update.' });
    expect(buildFinOpsUpdate({ userRpm: -5 }).ok).toBe(false);
    const valid = buildFinOpsUpdate({ enforce: true, userRpm: 120, userDailyTokens: 500_000 });
    expect(valid).toEqual({
      ok: true,
      update: { enforce: true, user_rpm: 120, user_daily_tokens: 500_000 },
      summary: 'enforce=true, userDailyTokens=500000, userRpm=120',
    });

    const normalized = normalizeFinOps({
      settings: { enforce: true, user_daily_tokens: 250000, user_rpm: 60, global_daily_tokens: 10000000 },
      usage: { available: true, date: '2026-12-02', globalTokens: 42000, topUsers: [{ userId: 'u1', tokens: 9000 }] },
    });
    expect(normalized.settings.userDailyTokens).toBe(250000);
    expect(normalized.usage.topUsers).toEqual([{ userId: 'u1', tokens: 9000 }]);

    const audit: { details?: string; actor?: string } = { actor: 'operator@supremeai.bd' };
    const putRes = await handleAdminFinOpsRoute(
      '/api/admin/finops',
      new Request('https://edge.supremeai.bd/api/admin/finops', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ userRpm: 90 }),
      }),
      { SUPREMEAI_CORE_URL: 'https://core.supremeai.test', SUPREMEAI_API_TOKEN: 'core-svc-token' },
      audit,
      vi.fn(async () =>
        Response.json({
          settings: { enforce: true, user_rpm: 90, user_daily_tokens: 100000, global_daily_tokens: 5000000 },
        })
      ) as unknown as typeof fetch
    );
    expect(putRes?.status).toBe(200);
    expect(audit.details).toContain('userRpm=90');
  });
});
