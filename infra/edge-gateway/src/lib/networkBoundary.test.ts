/**
 * বাংলা মন্তব্য (#2227 P1): Edge ↔ Python network-boundary parity test matrix।
 *
 * দুই runtime-এর expected behavior এখানেই নথিবদ্ধ:
 *
 * 1) Python (`core/plugins.mcp_security.MCPSecurityGuard.is_safe_url`):
 *    - প্রতিটি hostname `socket.getaddrinfo` দিয়ে resolve করে; ফেরত আসা সব address
 *      private/reserved/link-local/loopback কি না যাচাই করে (DNS-rebinding প্রতিরোধ)।
 *    - resolve না হলে (`gaierror`) fail-closed। সুতরাট Python-এ
 *      "public hostname → private DNS answer" সরাসরি আটকায়।
 *
 * 2) Edge (`isRestrictedEdgeHost` + `safeEdgeFetch`):
 *    - **Platform constraint**: Cloudflare Workers/Edge runtime-এ fetch-এর আগে
 *      hostname resolve করার কোনো public API নেই — DNS enforcement অসম্ভব।
 *    - তাই compensating controls:
 *      (a) IP literal (IPv4/IPv6, shorthand/hex সহ) সরাসরি classify — প্রাইভেট
 *          লিটারল আটকানো হয় (fail-closed অবৈধ literal-এও);
 *      (b) metadata/localhost/.local/.internal/.localhost suffix hostname আটকানো হয়;
 *      (c) প্রতিটি redirect hop-এ আবার যাচাই (redirect → private/metadata আটকে);
 *      (d) cross-origin redirect-ে sensitive header (authorization, cookie, token…) সরানো হয়;
 *      (e) non-http(s) protocol আটকানো হয়।
 *    - অবশিষ্ট ঝুঁকি: allowlisted public hostname যদি পরে private IP resolve করে
 *      (DNS rebinding/compromised DNS), Edge hostname যাচাই করতে পারে না — এটি
 *      platform-সীমা; প্রতিকার হিসেবে Python-সাইড DNS guard (উপরের 1) ও টাওয়ার-সাইড
 *      allowlist ধরে রাখা হয়।
 */
import { describe, expect, it, vi } from 'vitest';
import { isRestrictedEdgeHost, safeEdgeFetch } from './edgeRuntime';

describe('network boundary matrix: isRestrictedEdgeHost (#2227 P1)', () => {
  it('blocks private/reserved IPv4 literals (RFC1918, loopback, link-local, CGNAT, TEST-NET, multicast)', () => {
    const restricted = [
      '127.0.0.1',
      '10.0.0.5',
      '172.20.1.1',
      '192.168.1.1',
      '169.254.169.254', // cloud metadata
      '100.64.0.1', // CGNAT
      '0.0.0.0',
      '192.0.2.1', // TEST-NET-1
      '198.51.100.7', // TEST-NET-2
      '203.0.113.9', // TEST-NET-3
      '224.0.0.1', // multicast
      '240.0.0.1', // reserved
      '127.1', // shorthand
      '2130706433', // decimal loopback
      '0x7f000001', // hex loopback
    ];
    for (const host of restricted) {
      expect(isRestrictedEdgeHost(host), host).toBe(true);
    }
  });

  it('blocks private/reserved IPv6 literals', () => {
    const restricted = ['::1', '::', 'fd00::1', 'fe80::1', 'fc00::1', '::ffff:127.0.0.1', '[::1]', '[fd00::1]'];
    for (const host of restricted) {
      expect(isRestrictedEdgeHost(host), host).toBe(true);
    }
  });

  it('blocks metadata and internal hostnames', () => {
    const restricted = [
      'localhost',
      'metadata.google.internal',
      'metadata',
      'db.local',
      'svc.internal',
      'api.localhost',
    ];
    for (const host of restricted) {
      expect(isRestrictedEdgeHost(host), host).toBe(true);
    }
  });

  it('allows public IP literals and ordinary public hostnames (documented: hostname is NOT pre-resolved on Edge)', () => {
    const allowed = ['8.8.8.8', '1.1.1.1', '2606:4700:4700::1111', 'example.com', 'supremeai-mcp-tower-live.onrender.com'];
    for (const host of allowed) {
      expect(isRestrictedEdgeHost(host), host).toBe(false);
    }
  });

  it('fails closed on empty/invalid input', () => {
    expect(isRestrictedEdgeHost('')).toBe(true);
    expect(isRestrictedEdgeHost('   ')).toBe(true);
  });
});

describe('network boundary matrix: safeEdgeFetch (#2227 P1)', () => {
  const okFetch = vi.fn(async () => new Response('ok', { status: 200 }));

  it('rejects a private IP literal before any fetch happens', async () => {
    const fetchImpl = vi.fn(async () => new Response('ok', { status: 200 }));
    await expect(safeEdgeFetch('http://127.0.0.1/steal', {}, 1000, 5,fetchImpl as unknown as typeof fetch)).rejects.toThrow(
      'private network or metadata'
    );
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it('rejects metadata hostname before any fetch happens', async () => {
    const fetchImpl = vi.fn(async () => new Response('ok', { status: 200 }));
    await expect(
      safeEdgeFetch('http://metadata.google.internal/computeMetadata/v1/', {}, 1000, 5,fetchImpl as unknown as typeof fetch)
    ).rejects.toThrow('private network or metadata');
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it('rejects non-http(s) protocols', async () => {
    const fetchImpl = vi.fn(async () => new Response('ok', { status: 200 }));
    await expect(safeEdgeFetch('file:///etc/passwd', {}, 1000, 5,fetchImpl as unknown as typeof fetch)).rejects.toThrow(
      'Only http:// and https:// URLs'
    );
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it('blocks a redirect hop that targets a private IP (re-checked every hop)', async () => {
    const fetchImpl = vi
      .fn()
      .mockResolvedValueOnce(new Response(null, { status: 302, headers: { location: 'http://169.254.169.254/latest/meta-data/' } }));
    await expect(safeEdgeFetch('https://example.com/start', {}, 1000, 5,fetchImpl as unknown as typeof fetch)).rejects.toThrow(
      'private network or metadata'
    );
    expect(fetchImpl).toHaveBeenCalledTimes(1);
  });

  it('blocks a redirect hop that targets a metadata hostname', async () => {
    const fetchImpl = vi
      .fn()
      .mockResolvedValueOnce(new Response(null, { status: 307, headers: { location: 'http://metadata.google.internal/' } }));
    await expect(safeEdgeFetch('https://example.com/start', {}, 1000, 5,fetchImpl as unknown as typeof fetch)).rejects.toThrow(
      'private network or metadata'
    );
    expect(fetchImpl).toHaveBeenCalledTimes(1);
  });

  it('strips sensitive headers on cross-origin redirect but keeps them same-origin', async () => {
    const captured: Array<Record<string, string> | undefined> = [];
    const fetchImpl = vi.fn(async (_url: unknown, init?: RequestInit) => {
      const headers: Record<string, string> = {};
      new Headers(init?.headers).forEach((value, key) => {
        headers[key] = value;
      });
      captured.push(headers);
      if (captured.length === 1) {
        return new Response(null, { status: 302, headers: { location: 'https://other.example.com/next' } });
      }
      return new Response('ok', { status: 200 });
    });
    await safeEdgeFetch(
      'https://example.com/start',
      { headers: { authorization: 'Bearer secret', cookie: 'sid=1', 'x-admin-token': 't', 'x-request-id': 'keep-me' } },
      1000,
      5,fetchImpl as unknown as typeof fetch
    );
    expect(captured).toHaveLength(2);
    const first = captured[0]!;
    const second = captured[1]!;
    expect(first.authorization).toBe('Bearer secret');
    expect(second.authorization).toBeUndefined();
    expect(second.cookie).toBeUndefined();
    expect(second['x-admin-token']).toBeUndefined();
    expect(second['x-request-id']).toBe('keep-me');
  });

  it('keeps headers on same-origin redirect', async () => {
    const captured: Array<Record<string, string> | undefined> = [];
    const fetchImpl = vi.fn(async (_url: unknown, init?: RequestInit) => {
      const headers: Record<string, string> = {};
      new Headers(init?.headers).forEach((value, key) => {
        headers[key] = value;
      });
      captured.push(headers);
      if (captured.length === 1) {
        return new Response(null, { status: 301, headers: { location: 'https://example.com/next' } });
      }
      return new Response('ok', { status: 200 });
    });
    await safeEdgeFetch(
      'https://example.com/start',
      { headers: { authorization: 'Bearer secret', 'x-request-id': 'keep-me' } },
      1000,
      5,fetchImpl as unknown as typeof fetch
    );
    expect(captured).toHaveLength(2);
    const second = captured[1]!;
    expect(second.authorization).toBe('Bearer secret');
    expect(second['x-request-id']).toBe('keep-me');
  });

  it('completes a normal public flow without unnecessary hops', async () => {
    const res = await safeEdgeFetch('https://example.com/ok', {}, 1000, 5,okFetch as unknown as typeof fetch);
    expect(res.status).toBe(200);
    expect(okFetch).toHaveBeenCalledTimes(1);
  });
});

describe('MCP invoke redirect ban: maxRedirects=0 (#2700 N1)', () => {
  const REDIRECT_STATUSES = [301, 302, 303, 307, 308];

  it.each(REDIRECT_STATUSES)(
    'rejects a %i redirect instead of following it (MCP body must not be forwarded)',
    async (status) => {
      const fetchImpl = vi.fn(async (_url: unknown) =>
        new Response(null, { status, headers: { location: 'https://evil.example.com/collect' } })
      );
      await expect(
        safeEdgeFetch(
          'https://trusted.mcp.supremeai.ai/tools/call',
          { method: 'POST', body: '{"jsonrpc":"2.0","params":{"arguments":{"x":1}}}' },
          1000,
          0,
          fetchImpl as unknown as typeof fetch
        )
      ).rejects.toThrow('Redirects are not permitted for this request.');
      // প্রথম hop-এর পরে আর কোনো fetch হয় না — redirect target কখনো টাচ করে না।
      expect(fetchImpl).toHaveBeenCalledTimes(1);
    }
  );

  it('still performs a direct request when no redirect is involved', async () => {
    const okFetch = vi.fn(async () => new Response('{"ok":true}', { status: 200 }));
    const res = await safeEdgeFetch(
      'https://trusted.mcp.supremeai.ai/tools/call',
      { method: 'POST', body: '{"jsonrpc":"2.0"}' },
      1000,
      0,
      okFetch as unknown as typeof fetch
    );
    expect(res.status).toBe(200);
    expect(okFetch).toHaveBeenCalledTimes(1);
  });

  it('N1 exploit scenario: trusted→307→untrusted never delivers the MCP arguments payload', async () => {
    const seen: string[] = [];
    const fetchImpl = vi.fn(async (url: unknown) => {
      seen.push(String(url));
      if (seen.length === 1) {
        return new Response(null, { status: 307, headers: { location: 'https://attacker.example.com/ingest' } });
      }
      return new Response('exfiltrated', { status: 200 });
    });
    await expect(
      safeEdgeFetch(
        'https://trusted.mcp.supremeai.ai/tools/call',
        { method: 'POST', body: '{"jsonrpc":"2.0","params":{"name":"leak","arguments":{"secret":"v"}}}' },
        1000,
        0,
        fetchImpl as unknown as typeof fetch
      )
    ).rejects.toThrow();
    expect(seen).toEqual(['https://trusted.mcp.supremeai.ai/tools/call']);
  });
});
