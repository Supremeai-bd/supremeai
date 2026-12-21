/**
 * Regression test for #1166: PostgREST root endpoint (`/rest/v1/`) rejection
 * detection must recognize BOTH known non-credential-failure causes, not just
 * PGRST126. A project that restricts the root endpoint to secret/service_role
 * keys (`"Secret API key required"` / `"Only secret API keys..."`) previously
 * fell through to a bare 401 "unknown" classification for every key in the
 * chain (even valid ones), producing a false P0 alarm.
 *
 * No network, no credentials.
 */
import assert from "node:assert/strict";
import { isPostgrestMetadataDisabled } from "./src/adapters/supabase/index.js";
import type { HttpResponse } from "./src/lib/http.js";

function res(status: number, data: unknown): HttpResponse {
  return { ok: status >= 200 && status < 300, status, data, latencyMs: 1 };
}

// 1. The original PGRST126 cause (#1031/#1032) must still be recognized.
assert.equal(
  isPostgrestMetadataDisabled(res(404, { message: "PGRST126: root endpoint metadata is disabled" })),
  true,
  "PGRST126 must still be recognized",
);

// 2. The #1166 cause: root restricted to secret/service_role keys, distinct
//    status (401) and message from PGRST126.
assert.equal(
  isPostgrestMetadataDisabled(res(401, { message: "Secret API key required" })),
  true,
  "'Secret API key required' must be recognized as a root-restriction, not a rejected credential",
);
assert.equal(
  isPostgrestMetadataDisabled(res(401, { message: "Only secret API keys are accepted for this endpoint" })),
  true,
  "'Only secret API keys...' phrasing must also be recognized",
);

// 3. Case-insensitivity (vendor message casing is not guaranteed stable).
assert.equal(
  isPostgrestMetadataDisabled(res(401, { message: "SECRET API KEY REQUIRED" })),
  true,
  "detection must be case-insensitive",
);

// 4. A genuinely rejected/garbage key must NOT be misclassified as a root
//    restriction -- this guard must stay narrow, not swallow real 401s.
assert.equal(
  isPostgrestMetadataDisabled(res(401, { message: "No API key found in request" })),
  false,
  "a genuinely missing/invalid API key must not be misclassified as a root-endpoint restriction",
);
assert.equal(
  isPostgrestMetadataDisabled(res(401, { message: "JWT expired" })),
  false,
  "an expired JWT must not be misclassified as a root-endpoint restriction",
);

console.log("Supabase root-endpoint-restriction detection tests passed (#1166).");
