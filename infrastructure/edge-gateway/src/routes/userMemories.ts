import { Hono } from 'hono';
import {
  authorizeAdminRequest,
  resolveUpstreamOrigin,
  verifyUpstreamSession,
} from '../lib/edgeRuntime';
import { handleAdminAuditLogRoute } from '../lib/adminAudit';
import { handleUserMemoriesRequest } from '../lib/userMemories';
import type { ApiDeps, ApiEnv } from '../types';

/**
 * বাংলা মন্তব্য: Cross-AI User Memories (`/api/user/memories/*`) ও Admin Audit Log (`GET /api/admin/audit`) Hono রুট-গ্রুপ।
 */
export function createUserMemoriesRoutes(deps: ApiDeps = {}): Hono<ApiEnv> {
  const routes = new Hono<ApiEnv>();
  const fetchImpl = deps.fetch ?? fetch;

  const handleMemories = async (c: { req: { raw: Request }; env: Record<string, string | undefined> }) => {
    const upstreamOrigin = resolveUpstreamOrigin(c.env);
    return handleUserMemoriesRequest(c.req.raw, c.env, {
      fetchImpl,
      verify: (req) => verifyUpstreamSession(req, upstreamOrigin, 4500, fetchImpl),
    });
  };

  routes.all('/api/user/memories', handleMemories);
  routes.all('/api/user/memories/*', handleMemories);

  routes.get('/api/admin/audit', async (c) => {
    const upstreamOrigin = resolveUpstreamOrigin(c.env);
    const auth = await authorizeAdminRequest(c.req.raw, c.env, upstreamOrigin, fetchImpl);
    if (!auth.isAdmin) {
      return c.json(
        {
          auditRecords: [],
          linked: false,
          error: auth.hasToken
            ? 'Administrator elevation is required.'
            : 'Administrator authentication is required.',
        },
        auth.hasToken ? 403 : 401
      );
    }
    const res = await handleAdminAuditLogRoute('/api/admin/audit', c.req.raw, c.env, fetchImpl);
    return res ?? c.json({ error: 'Not found' }, 404);
  });

  return routes;
}
