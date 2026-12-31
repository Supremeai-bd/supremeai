import assert from "node:assert/strict";
import {
  applySecurityHeaders,
  CSP_HEADER_VALUE,
  HSTS_HEADER_VALUE,
  SECURITY_HEADERS,
} from "./src/lib/security_headers.js";

class MockResponse {
  headers = new Map<string, string>();
  setHeader(name: string, value: string): void {
    this.headers.set(name, value);
  }
}

const res = new MockResponse();
applySecurityHeaders(res);

assert.equal(res.headers.get("Strict-Transport-Security"), HSTS_HEADER_VALUE);
assert.match(HSTS_HEADER_VALUE, /max-age=31536000/);
assert.match(HSTS_HEADER_VALUE, /includeSubDomains/);

const csp = res.headers.get("Content-Security-Policy");
assert.equal(csp, CSP_HEADER_VALUE);
assert.match(csp!, /default-src 'none'/);
assert.match(csp!, /frame-ancestors 'none'/);
assert.match(csp!, /base-uri 'none'/);
assert.doesNotMatch(csp!, /unsafe-inline/);
assert.doesNotMatch(csp!, /unsafe-eval/);
assert.doesNotMatch(csp!, /\*/);

assert.equal(res.headers.get("X-Frame-Options"), "DENY");
assert.equal(res.headers.get("X-Content-Type-Options"), "nosniff");
assert.equal(res.headers.get("Referrer-Policy"), "no-referrer");
assert.equal(Object.keys(SECURITY_HEADERS).length, 5);

// Idempotent: a second application (e.g. stacked middleware) overwrites with
// the same values instead of duplicating or drifting.
applySecurityHeaders(res);
assert.equal(res.headers.get("Strict-Transport-Security"), HSTS_HEADER_VALUE);
assert.equal(res.headers.get("Content-Security-Policy"), CSP_HEADER_VALUE);

console.log("security headers contract tests passed");
