/**
 * বাংলা মন্তব্য: Team roster + team chat রুট (`/api/user/team/*`)।
 */

import { Hono } from 'hono';
import { resolveUpstreamOrigin, verifyUpstreamSession } from '../lib/edgeRuntime';
import { handleUserTeamRequest } from '../lib/userTeam';
import type { ApiDeps, ApiEnv } from '../types';

export function createUserTeamRoutes(deps: ApiDeps = {}): Hono<ApiEnv> {
  const app = new Hono<ApiEnv>();
  const fetchImpl = deps.fetch ?? fetch;

  const handle = async (request: Request, env: Record<string, string | undefined> | undefined) => {
    const upstreamOrigin = resolveUpstreamOrigin(env);
    return handleUserTeamRequest(request, env, {
      fetchImpl,
      verify: (req) => verifyUpstreamSession(req, upstreamOrigin, 4500, fetchImpl),
    });
  };

  app.all('/api/user/team', (c) => handle(c.req.raw, c.env));
  app.all('/api/user/team/*', (c) => handle(c.req.raw, c.env));

  return app;
}
