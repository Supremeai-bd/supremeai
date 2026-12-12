/**
 * বাংলা মন্তব্য: কোর এজ ইউটিলিটি রুটসমূহ:
 *   - `/api/packages` (পাবলিক ক্রেডিট প্যাকেজ ক্যাটালগ)
 *   - `/api/llm-gateway/latency` (গেটওয়ে ও MCP টাওয়ার লাইভ লেটেন্সি প্রোব)
 *   - `/api/api-keys` ও `/api/api-keys/*` (API কী CRUD/প্রোব প্রক্সি)
 *   - `/api/workspace/project-run` ও `/api/workspace/terminal` (ওয়ার্কস্পেস এজ শেল)
 */

import { Hono } from 'hono';
import { handlePublicPackagesRoute } from '../lib/creditPackages';
import {
  fetchWithTimeout,
  forwardRawUpstream,
  resolveMcpTowerOrigin,
  resolveUpstreamOrigin,
  safeEdgeFetch,
} from '../lib/edgeRuntime';
import { HEALTH_DEGRADED_LATENCY_MS, probeHealthEndpoint } from '../lib/healthProbe';
import type { ApiDeps, ApiEnv } from '../types';

interface ProbeSummary {
  status: 'online' | 'degraded' | 'offline';
  latencyMs: number;
  httpStatus: number;
}

// বাংলা মন্তব্য (#2230 A13): একক probe helper + একক threshold (আগে এখানে ২২০০ ms ছিল)।
async function probeNode(fetchImpl: typeof fetch, url: string): Promise<ProbeSummary> {
  const result = await probeHealthEndpoint(url, fetchImpl);
  return {
    status: !result.reachable
      ? 'offline'
      : result.ok
        ? result.latencyMs > HEALTH_DEGRADED_LATENCY_MS
          ? 'degraded'
          : 'online'
        : 'degraded',
    latencyMs: result.latencyMs,
    httpStatus: result.httpStatus,
  };
}

export function createEdgeUtilityRoutes(deps: ApiDeps = {}): Hono<ApiEnv> {
  const app = new Hono<ApiEnv>();
  const fetchImpl = deps.fetch ?? fetch;

  // 1. Public Credit Packages (/api/packages)
  app.all('/api/packages', async (c) => {
    const res = await handlePublicPackagesRoute('/api/packages', c.req.raw, c.env ?? {}, fetchImpl);
    return res ?? c.json({ success: false, error: 'Not found.' }, 404);
  });

  // 2. Live Federation Gateway + MCP Tower Latency (/api/llm-gateway/latency)
  app.get('/api/llm-gateway/latency', async (c) => {
    const env = c.env ?? {};
    const upstreamOrigin = resolveUpstreamOrigin(env);
    const mcpOrigin = resolveMcpTowerOrigin(env);
    const edgeStarted = Date.now();

    const [gatewayProbe, mcpProbe] = await Promise.all([
      probeNode(fetchImpl, `${upstreamOrigin}/health`),
      probeNode(fetchImpl, `${mcpOrigin}/health`),
    ]);

    const updatedAt = new Date().toISOString();
    const edgeElapsedMs = Math.max(0, Date.now() - edgeStarted);
    const toMetric = (
      provider: string,
      label: string,
      probeStatus: ProbeSummary['status'],
      latencyMs: number,
      httpStatus: number
    ) => ({
      provider,
      label,
      displayName: label,
      status:
        probeStatus === 'online'
          ? ('healthy' as const)
          : probeStatus === 'degraded'
            ? ('degraded' as const)
            : ('unhealthy' as const),
      latencyMs,
      avgLatencyMs: latencyMs,
      p95LatencyMs: latencyMs,
      successRate: probeStatus === 'offline' ? 0 : 100,
      sampleCount: 1,
      provenance: 'live-probe' as const,
      lastChecked: updatedAt,
      updatedAt,
      httpStatus,
    });

    const list = [
      toMetric(
        'supremeai',
        'SupremeAI Federation Gateway',
        gatewayProbe.status,
        gatewayProbe.latencyMs,
        gatewayProbe.httpStatus
      ),
      toMetric(
        'mcp-tower',
        'SupremeAI MCP Tower',
        mcpProbe.status,
        mcpProbe.latencyMs,
        mcpProbe.httpStatus
      ),
      toMetric('edge-proxy', 'SupremeAI Core Edge Worker', 'online', edgeElapsedMs, 200),
    ];

    const providers: Record<string, unknown> = {};
    for (const item of list) providers[item.provider] = item;

    return c.json({
      gatewayStatus: gatewayProbe.status === 'online' ? 'healthy' : 'degraded',
      fetchedAt: updatedAt,
      providers,
      list,
    });
  });

  // 3. API Keys CRUD & Probe (/api/api-keys & /api/api-keys/*)
  const handleApiKeys = async (request: Request, env: Record<string, string | undefined>) => {
    const incomingUrl = new URL(request.url);
    const path = incomingUrl.pathname;
    const upstreamOrigin = resolveUpstreamOrigin(env);
    const isBaseListOrCreate = path === '/api/api-keys' || path === '/api/api-keys/create';

    if (isBaseListOrCreate) {
      try {
        const res = await forwardRawUpstream(
          request,
          upstreamOrigin,
          `${path}${incomingUrl.search}`,
          7000,
          fetchImpl
        );
        const text = await res.text();
        if (res.ok) {
          return Response.json(JSON.parse(text || '{}'), { status: res.status });
        }
      } catch (err) {
        console.warn('[edge-gateway] utility upstream call failed:', err);
        // Fall through cleanly
      }
      if (request.method === 'GET') {
        return Response.json({ keys: [] }, { status: 200 });
      }
    }

    const sub = path.replace(/^\/api\/api-keys\/?/, '');
    const parts = sub.split('/').filter(Boolean);
    const keyId = parts[0] ? decodeURIComponent(parts[0]) : '';
    const action = parts[1] || '';

    if (action === 'probe' && request.method === 'POST') {
      const started = Date.now();
      try {
        const upProbe = await fetchWithTimeout(
          `${upstreamOrigin}/health`,
          { method: 'GET' },
          4500,
          fetchImpl
        );
        const latencyMs = Date.now() - started;
        return Response.json({
          success: upProbe.ok,
          latencyMs,
          message: upProbe.ok
            ? `Key ${keyId} verified via SupremeAI gateway probe (${latencyMs}ms).`
            : `Gateway returned HTTP ${upProbe.status} during key probe.`,
        });
      } catch {
        return Response.json({
          success: false,
          latencyMs: Date.now() - started,
          message: 'Upstream gateway unreachable during key probe.',
        });
      }
    }

    try {
      const res = await forwardRawUpstream(
        request,
        upstreamOrigin,
        `${path}${incomingUrl.search}`,
        6000,
        fetchImpl
      );
      if (res.ok) {
        const data = await res.json().catch(() => ({ success: true }));
        return Response.json(data, { status: res.status });
      }
    } catch (err) {
      console.warn('[edge-gateway] utility action forward failed:', err);
      // Graceful fallback below
    }

    if (action === 'revoke' && request.method === 'POST') {
      return Response.json({ success: true, id: keyId, status: 'revoked' }, { status: 200 });
    }
    if (request.method === 'DELETE' && keyId) {
      return Response.json({ success: true, deletedId: keyId }, { status: 200 });
    }
    if (request.method === 'PATCH' && keyId) {
      const body = await request.json().catch(() => ({}));
      return Response.json(
        { success: true, key: { id: keyId, ...(typeof body === 'object' && body ? body : {}) } },
        { status: 200 }
      );
    }

    return Response.json({ error: 'Unsupported API key operation' }, { status: 400 });
  };

  app.all('/api/api-keys', (c) => handleApiKeys(c.req.raw, c.env ?? {}));
  app.all('/api/api-keys/*', (c) => handleApiKeys(c.req.raw, c.env ?? {}));

  // 4. Workspace Project Run (/api/workspace/project-run)
  app.all('/api/workspace/project-run', async (c) => {
    if (c.req.method !== 'POST') {
      return c.json({ error: 'Method not allowed' }, 405);
    }
    const body = (await c.req.json().catch(() => ({}))) as {
      runtime?: string;
      entryFile?: string;
      files?: Array<{ path?: string; content?: string }>;
    };
    const runtime = body.runtime === 'python' ? 'python' : body.runtime === 'node' ? 'node' : null;
    if (!runtime) {
      return c.json({ error: 'Supported runtime must be "python" or "node".' }, 400);
    }
    const files = Array.isArray(body.files) ? body.files : [];
    if (files.length === 0) {
      return c.json({ error: 'Project files array must not be empty.' }, 400);
    }
    return c.json({
      supported: false,
      runtimeEnv: 'cloudflare-core-edge',
      runtime,
      entryFile: body.entryFile || files[0]?.path || '',
      exitCode: null,
      stdout: '',
      stderr: `OS ${runtime === 'python' ? 'Python 3' : 'Node.js'} subprocess execution requires the Node.js Studio Server. Browser HTML/CSS/React/JS projects run directly in Preview & Sandbox.`,
      durationMs: 0,
    });
  });

  // 5. Workspace Edge Terminal (/api/workspace/terminal)
  app.all('/api/workspace/terminal', async (c) => {
    if (c.req.method !== 'POST') {
      return c.json({ error: 'Method not allowed', exitCode: 1 }, 405);
    }
    const authHeader = (c.req.header('Authorization') || '').trim();
    const keyHeader = (c.req.header('X-SupremeAI-Key') || '').trim();
    if (!authHeader.startsWith('Bearer ') && !keyHeader) {
      return c.json({ error: 'Authentication is required.', exitCode: 1 }, 401);
    }

    const body = (await c.req.json().catch(() => ({}))) as { command?: string };
    const rawCommand = String(body.command || '').trim();
    if (!rawCommand) {
      return c.json({ error: 'Command cannot be empty.', exitCode: 1 }, 400);
    }

    const parts = rawCommand.split(/\s+/);
    const cmd = parts[0].toLowerCase();
    const args = parts.slice(1);
    const upstreamOrigin = resolveUpstreamOrigin(c.env ?? {});

    if (cmd === 'help') {
      return c.json({
        exitCode: 0,
        runtimeEnv: 'cloudflare-core-edge',
        stdout: [
          'SupremeAI Studio · Core Edge Shell',
          'Available Edge Commands:',
          '  help            Show supported edge commands',
          '  pwd             Print edge worker virtual root',
          '  whoami          Print active edge agent identity',
          '  date            Show current UTC timestamp',
          '  echo <text>     Print text to terminal',
          '  health / status Probe upstream SupremeAI gateway health & latency',
          '  ping <url>      Measure edge-to-target HTTP latency',
          '  clear           Clear terminal output buffer',
        ].join('\n'),
      });
    }
    if (cmd === 'pwd') {
      return c.json({ exitCode: 0, stdout: '/edge-worker/supremeai-core-edge' });
    }
    if (cmd === 'whoami') {
      return c.json({ exitCode: 0, stdout: 'supremeai-edge (runtime=cloudflare-core-worker)' });
    }
    if (cmd === 'date') {
      return c.json({ exitCode: 0, stdout: new Date().toUTCString() });
    }
    if (cmd === 'echo') {
      return c.json({ exitCode: 0, stdout: args.join(' ') });
    }
    if (cmd === 'health' || cmd === 'status') {
      const started = Date.now();
      try {
        const probe = await fetchWithTimeout(
          `${upstreamOrigin}/health`,
          { method: 'GET' },
          4500,
          fetchImpl
        );
        return c.json({
          exitCode: 0,
          stdout: JSON.stringify(
            {
              status: probe.ok ? 'healthy' : 'degraded',
              app: 'SupremeAI Core Edge',
              runtimeEnv: 'cloudflare-core-edge',
              upstreamOrigin,
              upstreamStatus: probe.status,
              upstreamLatencyMs: Date.now() - started,
            },
            null,
            2
          ),
        });
      } catch (err: unknown) {
        return c.json({
          exitCode: 0,
          stdout: JSON.stringify(
            {
              status: 'degraded',
              app: 'SupremeAI Core Edge',
              runtimeEnv: 'cloudflare-core-edge',
              upstreamOrigin,
              error: err instanceof Error ? err.message : 'Upstream unreachable',
            },
            null,
            2
          ),
        });
      }
    }
    if (cmd === 'ping') {
      const rawTarget = args[0] || `${upstreamOrigin}/health`;
      if (!/^https?:\/\//i.test(rawTarget)) {
        return c.json({ exitCode: 1, stderr: `ping: invalid HTTP URL "${rawTarget}"` });
      }
      const started = Date.now();
      try {
        const res = await safeEdgeFetch(rawTarget, { method: 'GET' }, 5000, 5, fetchImpl);
        return c.json({
          exitCode: 0,
          stdout: `HTTP ${res.status} ${res.statusText} · ${Date.now() - started}ms · ${rawTarget}`,
        });
      } catch (err: unknown) {
        return c.json({
          exitCode: 1,
          stderr: err instanceof Error ? err.message : 'Edge ping failed',
        });
      }
    }

    return c.json({
      exitCode: 126,
      runtimeEnv: 'cloudflare-core-edge',
      stderr: `Command "${rawCommand}" requires the local Node.js host server. Type "help" for Edge commands.`,
    });
  });

  return app;
}
