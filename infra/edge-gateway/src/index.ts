/**
 * বাংলা মন্তব্য: Cloudflare Workers প্রোডাকশন এন্ট্রিপয়েন্ট (`infra/edge-gateway/src/index.ts`)।
 */

import { createEdgeGatewayApp } from './app';
import { pingActiveBlueGreenSlots, runBlueGreenCron, type BlueGreenCronEnv } from './blueGreenCron';
import type { ApiBindings } from './types';

export interface WorkerExecutionContext {
  waitUntil(promise: Promise<unknown>): void;
  passThroughOnException(): void;
}

export default {
  fetch(request: Request, env: ApiBindings, ctx?: WorkerExecutionContext): Response | Promise<Response> {
    const app = createEdgeGatewayApp({
      waitUntil: ctx ? (promise) => ctx.waitUntil(promise) : undefined,
    });
    return app.fetch(request, env);
  },
  scheduled(_event: unknown, env: BlueGreenCronEnv, ctx?: WorkerExecutionContext): void {
    const task = runBlueGreenCron(env).then(async (result) => {
      if (result.switched.length > 0 || result.waiting.length > 0) {
        console.info('[blue-green-cron]', JSON.stringify(result));
      }
      await pingActiveBlueGreenSlots(env);
      return result;
    });
    if (ctx) {
      ctx.waitUntil(task);
    }
  },
};
