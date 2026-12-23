/** Bounded, on-demand GitHub Actions job-log pages. No log content is cached. */
import { getAccountConfig, githubHeaders } from "./index.js";
import { httpRequest } from "../../lib/http.js";

export const MAX_LOG_SCAN_BYTES = 16 * 1024 * 1024;
export const MAX_LOG_PAGE_BYTES = 16 * 1024;

/** The redirect is supplied by GitHub, but never send an API token to the CDN. */
export function allowedLogDownloadUrl(location: string): boolean {
  try {
    const url = new URL(location);
    const host = url.hostname.toLowerCase();
    return url.protocol === "https:" && !url.username && !url.password && !url.port &&
      (/^[a-z0-9-]+\.actions\.githubusercontent\.com$/.test(host) ||
       /^[a-z0-9-]+\.blob\.core\.windows\.net$/.test(host));
  } catch (err) {
    console.debug('[job-logs] log URL validation failed:', err);
    return false;
  }
}

/**
 * Fetch a bounded byte window by streaming from the start. Offsets returned by
 * this function are UTF-8 boundaries. Stable pagination requires a completed
 * job; each call re-downloads the preceding bytes. Logs beyond the explicit
 * scan cap are reported as incomplete, never falsely claimed complete.
 */
export async function getJobLogPage(
  repo: string, runId: string, jobId: string, offset: number, limit: number,
): Promise<{ runId: string; jobId: string; offset: number; text: string;
  nextOffset: number | null; hasMore: boolean; scanLimitReached: boolean }> {
  if (!/^[1-9][0-9]{0,15}$/.test(runId) || !/^[1-9][0-9]{0,15}$/.test(jobId)) {
    throw new Error("runId and jobId must be positive decimal identifiers");
  }
  if (!Number.isSafeInteger(offset) || offset < 0 || offset >= MAX_LOG_SCAN_BYTES ||
      !Number.isSafeInteger(limit) || limit < 4 || limit > MAX_LOG_PAGE_BYTES) {
    throw new Error("invalid log page offset or size");
  }
  const { apiKey: token, baseUrl } = await getAccountConfig(repo);
  // Never send credentials to an arbitrary account-registry host or route.
  if (!/^https:\/\/api\.github\.com\/repos\/Supremeai-bd\/[A-Za-z0-9_.-]+$/i.test(baseUrl)) {
    throw new Error("unsupported GitHub repository target");
  }
  const job = await httpRequest<Record<string, unknown>>(`${baseUrl}/actions/jobs/${jobId}`, {
    headers: githubHeaders(token), retries: 0,
  });
  if (!job.ok || !job.data || String(job.data.run_id) !== runId || job.data.status !== "completed") {
    throw new Error("job not found, does not belong to run, or is not completed");
  }
  const timeout = AbortSignal.timeout(20_000);
  const apiResponse = await fetch(`${baseUrl}/actions/jobs/${jobId}/logs`, {
    headers: githubHeaders(token), redirect: "manual", signal: timeout,
  });
  let response = apiResponse;
  if (apiResponse.status === 302 || apiResponse.status === 301 || apiResponse.status === 307 || apiResponse.status === 308) {
    const location = apiResponse.headers.get("location") ?? "";
    if (!allowedLogDownloadUrl(location)) throw new Error("untrusted GitHub log redirect");
    // Signed download URL is a bearer credential: do not log it or forward the API token.
    response = await fetch(location, { redirect: "manual", signal: timeout });
  }
  if (!response.ok || !response.body) throw new Error(`GitHub job log unavailable (HTTP ${response.status})`);

  const reader = response.body.getReader();
  const cap = Math.min(limit, MAX_LOG_SCAN_BYTES - offset);
  const pieces: Uint8Array[] = [];
  let seen = 0;
  let collected = 0;
  let ended = false;
  try {
    while (collected < cap + 4) {
      const next = await reader.read();
      if (next.done) { ended = true; break; }
      const part = next.value;
      const start = Math.max(0, offset - seen);
      if (start < part.length) {
        const take = Math.min(part.length - start, cap + 4 - collected);
        pieces.push(part.slice(start, start + take));
        collected += take;
      }
      seen += part.length;
    }
  } finally {
    await reader.cancel().catch(() => undefined);
  }
  if (seen < offset) throw new Error("log offset is beyond end of file");
  const bytes = new Uint8Array(collected);
  let pos = 0;
  for (const piece of pieces) { bytes.set(piece, pos); pos += piece.length; }
  let used = Math.min(cap, bytes.length);
  let text: string | undefined;
  // Never split a UTF-8 character across pages; reject arbitrary mid-character offsets.
  for (let trim = 0; trim <= 3 && used - trim >= 0; trim++) {
    try {
      text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes.subarray(0, used - trim));
      used -= trim;
      break;
    } catch {
      // only a potentially incomplete trailing character is retried
      console.debug('[job-logs] utf-8 boundary retry');
    }
  }
  if (text === undefined || (used === 0 && collected > 0 && cap >= 4)) throw new Error("invalid UTF-8 or offset not at a character boundary");
  const hasMore = collected > used || !ended;
  const scanLimitReached = hasMore && offset + used + (used === 0 ? cap : 0) >= MAX_LOG_SCAN_BYTES;
  return { runId, jobId, offset, text, nextOffset: hasMore && !scanLimitReached ? offset + used : null,
    hasMore, scanLimitReached };
}
