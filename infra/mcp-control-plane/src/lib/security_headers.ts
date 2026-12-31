/**
 * Baseline security headers for every HTTP response from the MCP Tower.
 *
 * P0 (2026-12-27): the tower previously sent only X-Content-Type-Options and
 * Referrer-Policy — and only on responses that reached the mid-handler
 * setHeader calls, so early 4xx returns carried no security headers at all
 * (verified live against production). `applySecurityHeaders` is now called
 * as the first statement of the request handler, covering every response.
 *
 * CSP posture: the tower is a pure JSON-RPC API. The only text/html bodies
 * are static <h1> snippets (no scripts/styles/subresources), so
 * `default-src 'none'` is safe and blocks them from ever loading anything.
 * HSTS is safe unconditionally: production is HTTPS-only behind the
 * platform TLS terminator.
 */

export const HSTS_HEADER_VALUE = "max-age=31536000; includeSubDomains";

export const CSP_HEADER_VALUE =
  "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'";

export const SECURITY_HEADERS: Readonly<Record<string, string>> = {
  "Strict-Transport-Security": HSTS_HEADER_VALUE,
  "Content-Security-Policy": CSP_HEADER_VALUE,
  // বাংলা মন্তব্য (#3227): gateway parity — XFO DENY লিগ্যাসি ব্রাউজার/scanner-এর জন্য;
  // আধুনিক ব্রাউজারে CSP frame-ancestors 'none'-ই এমবেড ব্লক করে।
  "X-Frame-Options": "DENY",
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "no-referrer",
};

export interface HeaderSink {
  setHeader(name: string, value: string): void;
}

/** Stamp the baseline security headers onto a response (idempotent). */
export function applySecurityHeaders(res: HeaderSink): void {
  for (const [name, value] of Object.entries(SECURITY_HEADERS)) {
    res.setHeader(name, value);
  }
}
