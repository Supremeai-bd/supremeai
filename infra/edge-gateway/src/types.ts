/**
 * বাংলা মন্তব্য: SupremeAI প্রাইভেট এজ গেটওয়ের রানটাইম-নিরপেক্ষ Hono টাইপ ও এনভায়রনমেন্ট রিডার।
 */

import type { Context } from 'hono';

export type ApiBindings = Record<string, string | undefined>;

export interface ApiEnv {
  Bindings: ApiBindings;
}

export type ApiContext = Context<ApiEnv>;

export interface ApiDeps {
  fetch?: typeof fetch;
  now?: () => number;
  waitUntil?: (promise: Promise<unknown>) => void;
}

/** বাংলা মন্তব্য: Cloudflare env থেকে নিরাপদে ট্রিম করা স্ট্রিং পড়া। */
export function readEnv(c: ApiContext, key: string): string | undefined {
  const env = c.env as Record<string, unknown> | undefined;
  const value = env?.[key];
  return typeof value === 'string' && value.trim() ? value.trim() : undefined;
}
