import http from 'node:http';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { WebSocket } from 'ws';
import {
  attachWebSocketBridges,
  buildPinnedSystemInstruction,
  isAllowedWsOrigin,
  isLiveVoiceAvailable,
  PERSONA_PIN_BUDGET_CHARS,
  resolveWsClientIp,
  trimHistoryWindow,
} from './wsBridge';

const liveConnect = vi.hoisted(() =>
  vi.fn(async () => ({ close: vi.fn(), sendRealtimeInput: vi.fn() }))
);
vi.mock('@google/genai', () => ({
  Modality: { AUDIO: 'AUDIO' },
  GoogleGenAI: class {
    live = { connect: liveConnect };
  },
}));

// বাংলা মন্তব্য: WebSocket প্রক্সি IP নির্ণয়, Origin যাচাই এবং প্রোডাকশন tok_guest_* বাইপাস প্রতিরোধের টেস্ট
async function withWsServer(
  ctx: Parameters<typeof attachWebSocketBridges>[1],
  fn: (port: number) => Promise<void>
): Promise<void> {
  const server = http.createServer((_req, res) => {
    res.writeHead(200);
    res.end('ok');
  });
  attachWebSocketBridges(server, ctx);
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  const address = server.address();
  const port = typeof address === 'object' && address ? address.port : 0;
  try {
    await fn(port);
  } finally {
    await new Promise<void>((resolve) => server.close(() => resolve()));
  }
}

function expectUpgradeRejected(url: string, headers: Record<string, string> = {}): Promise<number> {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(url, { headers });
    ws.once('unexpected-response', (_req, res) => {
      res.resume();
      ws.terminate();
      resolve(res.statusCode || 0);
    });
    ws.once('open', () => {
      ws.close();
      reject(new Error('Expected WebSocket upgrade to be rejected, but connection opened.'));
    });
    ws.once('error', () => {
      // Handled by unexpected-response
    });
  });
}

describe('WebSocket bridge security hardening (wsBridge)', () => {
  const originalEnv = { ...process.env };

  afterEach(() => {
    process.env = { ...originalEnv };
  });

  it('extracts proxy-aware client IP and validates WebSocket Origin headers', () => {
    const fakeReq = {
      headers: { 'x-forwarded-for': '203.0.113.42, 10.0.0.1' },
      socket: { remoteAddress: '::ffff:127.0.0.1' },
    } as unknown as http.IncomingMessage;

    expect(resolveWsClientIp(fakeReq)).toBe('203.0.113.42');
    expect(isAllowedWsOrigin('https://3000-sandbox.e2b.app', '3000-sandbox.e2b.app', true)).toBe(
      true
    );
    expect(isAllowedWsOrigin('https://tauri.localhost', '127.0.0.1:3000', true)).toBe(true);
    expect(isAllowedWsOrigin('https://evil-attacker.example', 'supremeai.studio', true)).toBe(
      false
    );
    // বাংলা (#1178 public finding 9): production-এ Origin ছাড়া handshake প্রত্যাখ্যান।
    expect(isAllowedWsOrigin(undefined, 'supremeai.studio', true)).toBe(false);
    expect(isAllowedWsOrigin('', 'supremeai.studio', true)).toBe(false);
    expect(isAllowedWsOrigin(undefined, 'supremeai.studio', false)).toBe(true);
  });

  it('blocks cross-site Origins, WAF-blocked X-Forwarded-For IPs, and production tok_guest_* tokens, while allowing authenticated /ws clients', async () => {
    delete process.env.ALLOW_PUBLIC_LIVE_VOICE;

    await withWsServer(
      {
        isProduction: true,
        blockedIps: [{ ip: '198.51.100.77' }],
        platformConfig: { maintenanceMode: false },
        verifyBearerIdentity: async (token) =>
          token === 'valid-prod-token' ? { email: 'admin@supremeai.bd', isAdmin: true } : null,
      },
      async (port) => {
        // 1. Cross-site Origin is rejected with 403
        const crossOriginStatus = await expectUpgradeRejected(`ws://127.0.0.1:${port}/api/live`, {
          Origin: 'https://evil-attacker.example',
          Authorization: 'Bearer valid-prod-token',
        });
        expect(crossOriginStatus).toBe(403);

        // 2. Blocked client IP behind proxy (X-Forwarded-For) is rejected with 403
        const blockedIpStatus = await expectUpgradeRejected(`ws://127.0.0.1:${port}/api/live`, {
          Origin: 'https://supremeai.studio',
          'X-Forwarded-For': '198.51.100.77',
          Authorization: 'Bearer valid-prod-token',
        });
        expect(blockedIpStatus).toBe(403);

        // 3. Synthetic tok_guest_* token (and query-string ?token= leak vector) is rejected with 401 in production
        const guestBypassStatus = await expectUpgradeRejected(`ws://127.0.0.1:${port}/api/live`, {
          Origin: 'https://supremeai.studio',
          Authorization: 'Bearer tok_guest_spoofed',
        });
        expect(guestBypassStatus).toBe(401);

        const queryTokenLeakStatus = await expectUpgradeRejected(
          `ws://127.0.0.1:${port}/api/live?token=valid-prod-token`,
          { Origin: 'https://supremeai.studio' }
        );
        expect(queryTokenLeakStatus).toBe(401);

        // 4. Valid authenticated token via Sec-WebSocket-Protocol connects to /ws broadcaster and receives pong
        const messages: Array<Record<string, unknown>> = [];
        await new Promise<void>((resolve, reject) => {
          const ws = new WebSocket(
            `ws://127.0.0.1:${port}/ws`,
            ['supremeai-v1', 'bearer.valid-prod-token'],
            { origin: 'https://supremeai.studio' }
          );
          ws.on('message', (raw) => {
            const parsed = JSON.parse(raw.toString()) as Record<string, unknown>;
            messages.push(parsed);
            if (parsed.type === 'connection_ack') {
              ws.send(JSON.stringify({ type: 'ping' }));
            } else if (parsed.type === 'pong') {
              ws.close();
              resolve();
            }
          });
          ws.on('error', reject);
        });
        expect(messages.some((m) => m.type === 'connection_ack')).toBe(true);
        expect(messages.some((m) => m.type === 'pong')).toBe(true);
      }
    );
  });
});

// বাংলা মন্তব্য: বাস্তব WS init → provider config, live model network call নয়।
describe('live avatar selected language', () => {
  it.each(['es-mx', 'ar', 'it', 'bn-ctg'])(
    'forwards %s into the provider instruction',
    async (language) => {
      const previousKey = process.env.GEMINI_API_KEY;
      process.env.GEMINI_API_KEY = 'fixture-only-not-a-real-key';
      liveConnect.mockClear();
      try {
        await withWsServer(
          {
            isProduction: false,
            blockedIps: [],
            platformConfig: { maintenanceMode: false },
            verifyBearerIdentity: async () => ({ email: 'fixture@example.test', isAdmin: false }),
          },
          async (port) => {
            const ws = new WebSocket(`ws://127.0.0.1:${port}/api/live`, {
              headers: { Authorization: 'Bearer fixture-token' },
            });
            try {
              await new Promise<void>((resolve, reject) => {
                ws.once('open', resolve);
                ws.once('error', reject);
              });
              ws.send(JSON.stringify({ type: 'init', language, voiceName: 'Kore' }));
              await vi.waitFor(() => expect(liveConnect).toHaveBeenCalledOnce());
              const [config] = liveConnect.mock.calls[0] as unknown as [
                { config: { systemInstruction: string } },
              ];
              expect(config.config.systemInstruction).toContain(language);
              expect(config.config.systemInstruction).toContain('explicitly');
              expect(config.config.systemInstruction).not.toContain('Default to English');
            } finally {
              ws.close();
            }
          }
        );
      } finally {
        if (previousKey === undefined) delete process.env.GEMINI_API_KEY;
        else process.env.GEMINI_API_KEY = previousKey;
      }
    }
  );
});

// বাংলা মন্তব্য: স্ক্রিন/ক্যামেরা শেয়ারের ফ্রেম আগে সাইলেন্টলি বাদ যেত — এখন Live API-তে
// realtime media হিসেবে যায়, আর মাত্রার বেশি payload কাটা হয়।
describe('live vision share (vision_frame)', () => {
  it('forwards vision frames as realtime media and drops oversized payloads', async () => {
    const previousKey = process.env.GEMINI_API_KEY;
    process.env.GEMINI_API_KEY = 'fixture-only-not-a-real-key';
    liveConnect.mockClear();
    try {
      await withWsServer(
        {
          isProduction: false,
          blockedIps: [],
          platformConfig: { maintenanceMode: false },
          verifyBearerIdentity: async () => ({ email: 'fixture@example.test', isAdmin: false }),
        },
        async (port) => {
          const ws = new WebSocket(`ws://127.0.0.1:${port}/api/live`, {
            headers: { Authorization: 'Bearer fixture-token' },
          });
          try {
            await new Promise<void>((resolve, reject) => {
              ws.once('open', resolve);
              ws.once('error', reject);
            });
            ws.send(JSON.stringify({ type: 'init', voiceName: 'Kore' }));
            await vi.waitFor(() => expect(liveConnect).toHaveBeenCalledOnce());
            const session = await (liveConnect.mock.results[0].value as Promise<{
              sendRealtimeInput: ReturnType<typeof vi.fn>;
            }>);

            ws.send(
              JSON.stringify({
                type: 'vision_frame',
                mimeType: 'image/jpeg',
                source: 'screen',
                data: 'AAAA',
              })
            );
            await vi.waitFor(() =>
              expect(session.sendRealtimeInput).toHaveBeenCalledWith({
                media: { data: 'AAAA', mimeType: 'image/jpeg' },
              })
            );

            ws.send(
              JSON.stringify({
                type: 'vision_frame',
                mimeType: 'image/jpeg',
                data: 'x'.repeat(1_500_000),
              })
            );
            await new Promise((resolve) => setTimeout(resolve, 60));
            expect(session.sendRealtimeInput).toHaveBeenCalledTimes(1);
          } finally {
            ws.close();
          }
        }
      );
    } finally {
      if (previousKey === undefined) delete process.env.GEMINI_API_KEY;
      else process.env.GEMINI_API_KEY = previousKey;
    }
  });
});

// বাংলা মন্তব্য (plan 1.4): persona pin বাজেট — বেস নির্দেশ কখনো কাটা নয়,
// persona বাজেটের ভেতরে head+tail; history sliding window নতুন দিক থেকে।
describe('persona pin budget + history window (plan 1.4)', () => {
  it('isLiveVoiceAvailable rejects missing and placeholder keys', () => {
    expect(isLiveVoiceAvailable(undefined)).toBe(false);
    expect(isLiveVoiceAvailable('')).toBe(false);
    expect(isLiveVoiceAvailable('MY_GEMINI_API_KEY')).toBe(false);
    expect(isLiveVoiceAvailable(' fixture-key ')).toBe(true);
  });

  it('never truncates the pinned base instruction and bounds total length', () => {
    const base = 'B'.repeat(1000);
    const persona = `${'P'.repeat(20000)}END-MARKER`;
    const out = buildPinnedSystemInstruction(base, persona, PERSONA_PIN_BUDGET_CHARS);
    expect(out.startsWith(base)).toBe(true);
    expect(out.length).toBeLessThanOrEqual(PERSONA_PIN_BUDGET_CHARS);
    expect(out).toContain('Active Persona Context:');
    expect(out).toContain('END-MARKER');
  });

  it('passes a short persona through intact and empty persona returns base', () => {
    const base = 'BASE';
    expect(buildPinnedSystemInstruction(base, 'short persona')).toBe(
      'BASE\n\nActive Persona Context:\nshort persona'
    );
    expect(buildPinnedSystemInstruction(base, undefined)).toBe(base);
    expect(buildPinnedSystemInstruction(base, '   ')).toBe(base);
  });

  it('history window keeps the newest messages within both budgets', () => {
    const items = Array.from({ length: 30 }, (_, i) => ({
      role: i % 2 === 0 ? ('user' as const) : ('assistant' as const),
      content: `msg-${i}`,
    }));
    const byCount = trimHistoryWindow(items, { maxMessages: 5, maxChars: 100000 });
    expect(byCount.map((m) => m.content)).toEqual(['msg-25', 'msg-26', 'msg-27', 'msg-28', 'msg-29']);

    const byChars = trimHistoryWindow(items, { maxMessages: 100, maxChars: 12 });
    expect(byChars[byChars.length - 1].content).toBe('msg-29');
    expect(byChars.reduce((n, m) => n + m.content.length, 0)).toBeLessThanOrEqual(12);
  });
});

// বাংলা মন্তব্য (plan 1.2/1.3): GEMINI_API_KEY ছাড়া সকেট বন্ধ নয় — text mode-এ
// transcript ফ্রেম → gateway completion → output_transcript; interrupt ack হয়।
describe('live voice text mode without Gemini key (plan 1.2)', () => {
  const ctx = {
    isProduction: false,
    blockedIps: [],
    platformConfig: { maintenanceMode: false },
    verifyBearerIdentity: async () => ({ email: 'fixture@example.test', isAdmin: false }),
  };

  it('connects in text mode, echoes transcript, completes via the text lane, acks interrupt', async () => {
    const previousKey = process.env.GEMINI_API_KEY;
    const previousGatewayKey = process.env.SUPREMEAI_API_KEY;
    delete process.env.GEMINI_API_KEY;
    delete process.env.SUPREMEAI_API_KEY;
    liveConnect.mockClear();
    const fetchCalls: Array<{ url: string; body: { messages?: Array<{ role: string; content: string }> } }> =
      [];
    const originalFetch = globalThis.fetch;
    globalThis.fetch = (async (input: unknown, init?: { body?: unknown }) => {
      fetchCalls.push({
        url: String(input),
        body: JSON.parse(String(init?.body ?? '{}')),
      });
      return {
        ok: true,
        status: 200,
        json: async () => ({ choices: [{ message: { content: 'মোট বিল ৳১,২৫০' } }] }),
      };
    }) as unknown as typeof fetch;
    try {
      await withWsServer(ctx, async (port) => {
        const ws = new WebSocket(`ws://127.0.0.1:${port}/api/live`, {
          headers: { Authorization: 'Bearer fixture-token' },
        });
        const messages: Array<Record<string, unknown>> = [];
        ws.on('message', (raw) => messages.push(JSON.parse(raw.toString())));
        try {
          await new Promise<void>((resolve, reject) => {
            ws.once('open', resolve);
            ws.once('error', reject);
          });
          ws.send(
            JSON.stringify({ type: 'init', language: 'bn', systemInstruction: 'persona-x' })
          );
          await vi.waitFor(() =>
            expect(messages.some((m) => m.type === 'connected' && m.mode === 'text')).toBe(true)
          );
          expect(liveConnect).not.toHaveBeenCalled();

          ws.send(JSON.stringify({ type: 'transcript', text: 'বিলে মোট কত?' }));
          await vi.waitFor(() =>
            expect(messages.some((m) => m.type === 'output_transcript')).toBe(true)
          );
          expect(
            messages.some((m) => m.type === 'input_transcript' && m.text === 'বিলে মোট কত?')
          ).toBe(true);
          expect(String(messages.find((m) => m.type === 'output_transcript')?.text)).toContain(
            '৳১,২৫০'
          );
          expect(messages.some((m) => m.type === 'turn_complete')).toBe(true);

          expect(fetchCalls).toHaveLength(1);
          expect(fetchCalls[0].url).toContain('/v1/chat/completions');
          const sent = fetchCalls[0].body.messages ?? [];
          expect(sent[0]?.role).toBe('system');
          expect(sent[0]?.content).toContain('persona-x');
          expect(sent[sent.length - 1]?.content).toContain('বিলে মোট কত');

          ws.send(JSON.stringify({ type: 'interrupt' }));
          await vi.waitFor(() =>
            expect(messages.some((m) => m.type === 'interrupted')).toBe(true)
          );
        } finally {
          ws.close();
        }
      });
    } finally {
      globalThis.fetch = originalFetch;
      if (previousKey === undefined) delete process.env.GEMINI_API_KEY;
      else process.env.GEMINI_API_KEY = previousKey;
      if (previousGatewayKey === undefined) delete process.env.SUPREMEAI_API_KEY;
      else process.env.SUPREMEAI_API_KEY = previousGatewayKey;
    }
  });

  it('text-lane failure sends text_error but the socket stays usable', async () => {
    const previousKey = process.env.GEMINI_API_KEY;
    delete process.env.GEMINI_API_KEY;
    const originalFetch = globalThis.fetch;
    let fail = true;
    globalThis.fetch = (async () =>
      fail
        ? { ok: false, status: 503, json: async () => ({}) }
        : {
            ok: true,
            status: 200,
            json: async () => ({ choices: [{ message: { content: 'recovered reply' } }] }),
          }) as unknown as typeof fetch;
    try {
      await withWsServer(ctx, async (port) => {
        const ws = new WebSocket(`ws://127.0.0.1:${port}/api/live`, {
          headers: { Authorization: 'Bearer fixture-token' },
        });
        const messages: Array<Record<string, unknown>> = [];
        ws.on('message', (raw) => messages.push(JSON.parse(raw.toString())));
        try {
          await new Promise<void>((resolve, reject) => {
            ws.once('open', resolve);
            ws.once('error', reject);
          });
          ws.send(JSON.stringify({ type: 'init', language: 'en' }));
          await vi.waitFor(() =>
            expect(messages.some((m) => m.type === 'connected' && m.mode === 'text')).toBe(true)
          );
          ws.send(JSON.stringify({ type: 'text', text: 'hello?' }));
          await vi.waitFor(() =>
            expect(messages.some((m) => m.type === 'text_error')).toBe(true)
          );
          fail = false;
          ws.send(JSON.stringify({ type: 'transcript', text: 'again?' }));
          await vi.waitFor(() =>
            expect(messages.some((m) => m.type === 'output_transcript')).toBe(true)
          );
          expect(String(messages.find((m) => m.type === 'output_transcript')?.text)).toContain(
            'recovered reply'
          );
        } finally {
          ws.close();
        }
      });
    } finally {
      globalThis.fetch = originalFetch;
      if (previousKey === undefined) delete process.env.GEMINI_API_KEY;
      else process.env.GEMINI_API_KEY = previousKey;
    }
  });
});
