import { createSign } from "node:crypto";

export interface GitHubAppEntry {
  slot: string;
  appId: string;
  installationId: string;
  privateKeyPem: string;
  cachedToken?: string;
  tokenExpiresAtMs?: number;
  rateLimitRemaining?: number;
  cooldownUntilMs?: number;
}

const PROACTIVE_ROTATE_THRESHOLD = 250; // 95% of 5,000 core hourly quota
const COOLDOWN_MS = 15 * 60 * 1000;

function base64Url(input: Buffer | string): string {
  return Buffer.from(input)
    .toString("base64")
    .replace(/=/g, "")
    .replace(/\+/g, "-")
    .replace(/\//g, "_");
}

function createAppJwt(appId: string, privateKeyPem: string): string {
  const nowSec = Math.floor(Date.now() / 1000);
  const header = base64Url(JSON.stringify({ alg: "RS256", typ: "JWT" }));
  const payload = base64Url(
    JSON.stringify({ iat: nowSec - 60, exp: nowSec + 9 * 60, iss: appId }),
  );
  const signingInput = `${header}.${payload}`;
  const signer = createSign("RSA-SHA256");
  signer.update(signingInput);
  const signature = base64Url(signer.sign(privateKeyPem.replace(/\\n/g, "\n")));
  return `${signingInput}.${signature}`;
}

export class GitHubAppPool {
  private readonly apps: GitHubAppEntry[] = [];
  private cursor = 0;

  constructor(env: NodeJS.ProcessEnv = process.env) {
    const prefixes = ["GITHUB_APP", "GITHUB_APP_2", "GITHUB_APP_3", "GITHUB_APP_4"];
    for (const prefix of prefixes) {
      const appId = (env[`${prefix}_ID`] || "").trim();
      const installationId = (env[`${prefix}_INSTALLATION_ID`] || "").trim();
      const privateKeyPem = (env[`${prefix}_PRIVATE_KEY`] || "").trim();
      if (appId && installationId && privateKeyPem) {
        this.apps.push({ slot: prefix, appId, installationId, privateKeyPem });
      }
    }
  }

  get size(): number {
    return this.apps.length;
  }

  /** বাংলা মন্তব্য: X-RateLimit-Remaining <= 250 (৯৫% ব্যবহার) হলেই শূন্য হওয়ার আগে পরের অ্যাপে রোটেট করে */
  reportResponse(slot: string, status: number, remainingHeader: string | null): void {
    const entry = this.apps.find((a) => a.slot === slot);
    if (!entry) return;
    if (remainingHeader !== null) {
      const rem = Number.parseInt(remainingHeader, 10);
      if (Number.isFinite(rem)) {
        entry.rateLimitRemaining = rem;
        if (rem <= PROACTIVE_ROTATE_THRESHOLD) {
          entry.cooldownUntilMs = Date.now() + COOLDOWN_MS;
          this.advanceCursor(slot);
        }
      }
    }
    if (status === 403 || status === 429) {
      entry.cooldownUntilMs = Date.now() + COOLDOWN_MS;
      this.advanceCursor(slot);
    }
  }

  private advanceCursor(exhaustedSlot: string): void {
    if (this.apps.length <= 1) return;
    const idx = this.apps.findIndex((a) => a.slot === exhaustedSlot);
    if (idx >= 0) {
      this.cursor = (idx + 1) % this.apps.length;
    }
  }

  /**
   * বাংলা (V.9 2027-01-02): configure করা প্রতিটি app slot-এর installation
   * GitHub থেকে live যাচাই — suspended/active সৎভাবে রিপোর্ট হয়, ব্যর্থ slot
   * error ফিল্ডে (অন্য slot-গুলো থামে না)। PEM কখনো output-এ যায় না।
   */
  async listInstallations(): Promise<InstallationInfo[]> {
    const out: InstallationInfo[] = [];
    for (const app of this.apps) {
      const info: InstallationInfo = {
        slot: app.slot,
        app_id: app.appId,
        installation_id: app.installationId,
        suspended: null,
        account_login: null,
        error: null,
      };
      try {
        const jwt = createAppJwt(app.appId, app.privateKeyPem);
        const res = await fetch(
          `https://api.github.com/app/installations/${app.installationId}`,
          {
            headers: {
              Authorization: `Bearer ${jwt}`,
              Accept: "application/vnd.github+json",
              "User-Agent": "supremeai-control-tower",
            },
          },
        );
        if (!res.ok) {
          info.error = `http_${res.status}`;
        } else {
          const data = (await res.json()) as {
            suspended_at?: string | null;
            account?: { login?: string };
          };
          info.suspended = Boolean(data.suspended_at);
          info.account_login = data.account?.login ?? null;
        }
      } catch (err) {
        info.error = err instanceof Error ? err.name : "error";
      }
      out.push(info);
    }
    return out;
  }

  async getToken(): Promise<{ token: string; slot: string } | null> {
    if (this.apps.length === 0) return null;
    const now = Date.now();
    for (let i = 0; i < this.apps.length; i++) {
      const idx = (this.cursor + i) % this.apps.length;
      const app = this.apps[idx];
      if (app.cooldownUntilMs && app.cooldownUntilMs > now) continue;
      if (app.cachedToken && app.tokenExpiresAtMs && app.tokenExpiresAtMs > now + 5 * 60_000) {
        return { token: app.cachedToken, slot: app.slot };
      }
      try {
        const jwt = createAppJwt(app.appId, app.privateKeyPem);
        const res = await fetch(
          `https://api.github.com/app/installations/${app.installationId}/access_tokens`,
          {
            method: "POST",
            headers: {
              Authorization: `Bearer ${jwt}`,
              Accept: "application/vnd.github+json",
              "User-Agent": "supremeai-control-tower",
            },
          },
        );
        if (!res.ok) continue;
        const data = (await res.json()) as { token?: string; expires_at?: string };
        if (!data.token) continue;
        app.cachedToken = data.token;
        app.tokenExpiresAtMs = data.expires_at ? Date.parse(data.expires_at) : now + 55 * 60_000;
        this.cursor = idx;
        return { token: data.token, slot: app.slot };
      } catch (err) {
        // বাংলা: পরের slot-এ যাই, কিন্তু নীরবে নয় — কেবল error-এর নাম (token/PEM কখনো লগ নয়)।
        console.warn(`[githubAppPool] installation token mint failed for slot ${app.slot}: ${err instanceof Error ? err.name : "error"}`);
        continue;
      }
    }
    return null;
  }
}

export interface InstallationInfo {
  slot: string;
  app_id: string;
  installation_id: string;
  /** GitHub-এর আসল অবস্থা; lookup ব্যর্থ হলে null (কখনো অনুমান নয়)। */
  suspended: boolean | null;
  account_login: string | null;
  /** ব্যর্থ হলে সৎ কারণ (http_404 / error name); PEM/token কখনো নয়। */
  error: string | null;
}

export const sharedGitHubAppPool = new GitHubAppPool();
