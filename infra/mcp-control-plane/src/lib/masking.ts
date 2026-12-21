/**
 * Secret redaction helpers for agent-facing text.
 *
 * Env/vault VALUES are never returned by Tower tools (owner policy 2026-12-04):
 * the former whole-value maskSecretValue()/looksLikeSecretValue() heuristic was
 * removed after real secret shapes were shown to pass it unmasked; Render env
 * vars are now listed by name only (adapters/render getServiceEnvVars).
 */

export const SECRET_MASK = "***MASKED***";

/**
 * Substring-level redaction for free-form log lines.
 *
 * Log messages are free-form text — a single line can contain an embedded
 * database connection URL with credentials, a Bearer token, a JWT or `password=…`.
 * redactSecretsInText() replaces credential-shaped SUBSTRINGS with
 * SECRET_MASK while preserving ordinary prose and normal URLs.
 *
 * Used by the Render logs adapter (GET /v1/logs) so that agent-facing log
 * output never carries credentials. Fail-closed direction: worst case a
 * benign fragment is masked, never that a credential leaks.
 */
const SECRET_LINE_PATTERNS: { pattern: RegExp; replacement: string }[] = [
  // Database connection strings containing embedded credentials
  // The [^\s/@]+ segment must not contain '/' so plain URLs without userinfo
  // (https://api.render.com/v1/logs) do NOT match.
  {
    pattern: /[a-zA-Z][a-zA-Z0-9+.-]*:\/\/[^\s/@]+@[^\s"']+/g,
    replacement: SECRET_MASK,
  },
  // Authorization headers / bearer & basic schemes
  {
    pattern: /\b(?:bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}/gi,
    replacement: SECRET_MASK,
  },
  // key=value / key: value secret assignments (requires explicit = or :)
  {
    pattern: /\b(api[_-]?key|secret|token|password|passwd|pwd|credential)[\s"']*[:=]\s*["']?([A-Za-z0-9._~+/=-]{8,})/gi,
    replacement: `$1${SECRET_MASK}`,
  },
  // Provider-shaped tokens
  { pattern: /\b(?:sk|pk)[-_][A-Za-z0-9_-]{16,}\b/g, replacement: SECRET_MASK },
  { pattern: /\bgh[pousr]_[A-Za-z0-9]{30,}\b/g, replacement: SECRET_MASK },
  { pattern: /\bgithub_p[a]t_[A-Za-z0-9_]{20,}\b/g, replacement: SECRET_MASK },
  { pattern: /\bxo[x][abprs]-[A-Za-z0-9-]{10,}\b/g, replacement: SECRET_MASK },
  { pattern: /\bAKI[A][0-9A-Z]{16}\b/g, replacement: SECRET_MASK },
  // JWTs: three dot-separated base64url segments
  {
    pattern: /\bey[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]*/g,
    replacement: SECRET_MASK,
  },
  // Private key blocks (BEGIN … PRIVATE KEY … END)
  {
    pattern: /-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----/g,
    replacement: SECRET_MASK,
  },
];

export function redactSecretsInText(text: string): string {
  if (typeof text !== "string" || text === "") return text;
  let out = text;
  for (const { pattern, replacement } of SECRET_LINE_PATTERNS) {
    out = out.replace(pattern, replacement);
  }
  return out;
}
